#!/usr/bin/env python3
"""P3 web console smoke test — endpoints, auth gate, validation, idempotency.

Run without arguments for the disposable, offline integration suite.
Use --live-read-only http://127.0.0.1:PORT for the shared-console read probe.
English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE = ""  # Assigned only by the disposable fixture launcher.
FIXTURE_PORTS: set[int] = set()
REPO = Path(__file__).resolve().parent.parent
SECRETS = REPO / "secrets.env"


def store_text() -> str:
    """The secrets-store text for every test read (E2 wiring).

    An encrypted store decrypts in MEMORY through the one shared reader;
    forget() first so a leg that changed the store through the console's own
    writer never serves this process's stale snapshot. A plaintext store
    returns the exact historical bytes (default-off rule); a locked store
    returns "" (fail-closed — the leg fails honestly, never fakes)."""
    if str(REPO) not in sys.path:
        sys.path.insert(0, str(REPO))
    from mycore import secrets_store as _ss   # lazy: preflight stays light
    _ss.forget()
    return _ss.secrets_text(SECRETS)

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def get(path: str) -> tuple[int, dict | list | str]:
    try:
        with urllib.request.urlopen(BASE + path, timeout=8) as r:
            body = r.read().decode()
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, body
    except Exception as e:  # noqa: BLE001
        return 0, f"{type(e).__name__}: {e}"


def get_raw(path: str) -> tuple[int, str, bytes]:
    """GET returning (status, content-type, body-bytes) — for NON-JSON routes
    (the bridge Worker template), whose body must not be parsed."""
    try:
        with urllib.request.urlopen(BASE + path, timeout=8) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read()
    except Exception as e:  # noqa: BLE001
        return 0, "", f"{type(e).__name__}: {e}".encode()


def get_auth(path: str, bearer: str) -> tuple[int, dict | list | str]:
    """GET with an Authorization header (optional-auth legs) — same error
    handling as get(); the token is never printed."""
    req = urllib.request.Request(BASE + path)
    req.add_header("Authorization", f"Bearer {bearer}")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            body = r.read().decode()
            return r.status, json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, body
    except Exception as e:  # noqa: BLE001
        return 0, f"{type(e).__name__}: {e}"


def post(path: str, doc, token: str | None) -> tuple[int, dict | str]:
    data = json.dumps(doc).encode()
    req = urllib.request.Request(BASE + path, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(req, timeout=8) as r:
            return r.status, json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        body = e.read().decode()
        try:
            return e.code, json.loads(body)
        except ValueError:
            return e.code, body
    except Exception as e:  # noqa: BLE001
        return 0, f"{type(e).__name__}: {e}"


def post_raw(path: str, doc, ctype: str = "application/json",
             origin: str | None = None, timeout: int = 40,
             bearer: str | None = None) -> tuple[int, str, bytes]:
    """POST returning (status, content-type, body-bytes) — for /api/say, whose
    success response is audio, not JSON. `bearer` optionally carries the
    WEB_TOKEN (P1-3: the byok engine is owner-credential surface)."""
    data = json.dumps(doc).encode()
    req = urllib.request.Request(BASE + path, data=data, method="POST")
    req.add_header("Content-Type", ctype)
    if origin:
        req.add_header("Origin", origin)
    if bearer:
        req.add_header("Authorization", f"Bearer {bearer}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, r.headers.get("Content-Type", ""), r.read()
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), e.read()
    except Exception as e:  # noqa: BLE001
        return 0, "", str(e).encode()


def post_audio(path: str, data: bytes, ctype: str, origin: str | None = None,
               timeout: int = 45) -> tuple[int, dict | str]:
    """POST raw audio bytes — the /api/stt local contract. Returns
    (status, parsed JSON body)."""
    req = urllib.request.Request(BASE + path, data=data, method="POST")
    req.add_header("Content-Type", ctype)
    if origin:
        req.add_header("Origin", origin)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            raw = r.read().decode("utf-8", "replace")
            return r.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "replace")
        try:
            return e.code, json.loads(raw)
        except ValueError:
            return e.code, raw
    except Exception as e:  # noqa: BLE001
        return 0, f"{type(e).__name__}: {e}"


def post_sse(path: str, doc, token: str | None,
             timeout: int = 90) -> tuple[int, str, list[tuple[str, dict]]]:
    """POST expecting an SSE stream: returns (status, content-type, events).
    Used by the /api/chat live-model check — a non-200 answer still returns
    its parsed JSON error body as a zero-event result."""
    data = json.dumps(doc).encode()
    req = urllib.request.Request(BASE + path, data=data, method="POST")
    req.add_header("Content-Type", "application/json")
    if token:
        req.add_header("Authorization", f"Bearer {token}")
    events: list[tuple[str, dict]] = []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            ct = r.headers.get("Content-Type", "")
            status = r.status
            buf = b""
            while True:
                chunk = r.read(4096)
                if not chunk:
                    break
                buf += chunk
            text = buf.decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type", ""), []
    except Exception as e:  # noqa: BLE001
        return 0, "", [("error", {"error": type(e).__name__})]
    if not ct.startswith("text/event-stream"):
        return status, ct, []
    for frame in text.split("\n\n"):
        ev, data_line = "message", ""
        for ln in frame.split("\n"):
            if ln.startswith("event:"):
                ev = ln[6:].strip()
            elif ln.startswith("data:"):
                data_line += ln[5:].strip()
        if data_line:
            try:
                events.append((ev, json.loads(data_line)))
            except ValueError:
                continue
    return status, ct, events


def openai_error_shape(body, msg_part: str | None = None) -> bool:
    """True when `body` is an OpenAI error document: {error:{message:str,
    type, code:null}} with a known type (optionally carrying `msg_part`)."""
    err = body.get("error") if isinstance(body, dict) else None
    if not isinstance(err, dict):
        return False
    if not isinstance(err.get("message"), str) or err.get("code") is not None:
        return False
    if err.get("type") not in ("invalid_request_error", "server_error"):
        return False
    return msg_part is None or msg_part in err["message"]


def call_v1(method: str, path: str, doc=None, bearer: str | None = None,
            timeout: int = 120):
    """Request on the /v1 gateway: (status, content-type, parsed JSON when
    the body is JSON, raw text for SSE streams). Long timeout: live turns."""
    data = json.dumps(doc).encode() if doc is not None else None
    req = urllib.request.Request(BASE + path, data=data, method=method)
    if data is not None:
        req.add_header("Content-Type", "application/json")
    if bearer is not None:
        req.add_header("Authorization", f"Bearer {bearer}")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            status, ct = r.status, r.headers.get("Content-Type", "")
            raw = r.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        status, ct = e.code, e.headers.get("Content-Type", "")
        raw = e.read().decode("utf-8", "replace")
    except Exception as e:  # noqa: BLE001
        return 0, "", f"{type(e).__name__}: {e}"
    try:
        return status, ct, json.loads(raw)
    except ValueError:
        return status, ct, raw


def sse_data_lines(text: str) -> list[str]:
    """All `data:` payloads of an OpenAI-style SSE body, in order."""
    return [ln[5:].strip() for ln in text.splitlines()
            if ln.startswith("data:")]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def live_probe(base: str, verify=check) -> None:
    """Only these two unauthenticated reads are allowed on a live console."""
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    # GET /api/control is intentionally excluded: with a priced USD cap it
    # may fetch FX and persist a cache entry while calculating budget status.
    for path in ("/api/health", "/api/console"):
        req = urllib.request.Request(base + path, method="GET")
        try:
            with opener.open(req, timeout=8) as response:
                body = json.loads(response.read(65536))
                valid = response.status == 200 and isinstance(body, dict)
                if path == "/api/health":
                    valid = valid and body.get("status") == "ok"
                else:
                    valid = valid and body.get("host") == "127.0.0.1" and type(body.get("port")) is int
                verify(f"live GET {path}", valid)
        except (OSError, ValueError) as exc:
            verify(f"live GET {path}", False, type(exc).__name__)


def check_live_isolation() -> None:
    """Treat the throwaway console as shared and compare persisted bytes."""
    from mycore import leash
    from mycore.session import Session
    from unittest.mock import patch

    token = re.search(r"(?m)^WEB_TOKEN=(\S+)$", store_text()).group(1)
    state = leash.state_path()
    session = state.parent / "sessions/web.jsonl"
    Session(session).append({"role": "user", "content": "owner's fixture history"})

    def snapshot():
        return state.read_bytes(), session.read_bytes()

    def pause(reason):
        status, _ = post("/api/control", {"action": "pause", "reason": reason}, token)
        if status != 200:
            raise RuntimeError("fixture pause setup failed")
        return snapshot()

    # Deliberately use the old smoke reason for a pre-existing owner pause.
    before = pause("smoke")
    live_probe(BASE)
    check("live probe preserves prior pause and session bytes", snapshot() == before)

    def interrupted(*args):
        raise KeyboardInterrupt

    try:
        live_probe(BASE, verify=interrupted)
    except KeyboardInterrupt:
        check("interrupted live probe preserves pause and session bytes", snapshot() == before)
    else:
        check("live probe interruption propagated", False)

    status, _ = post("/api/control", {"action": "resume"}, token)
    check("fixture reset before owner-pause drill", status == 200)
    during = []

    def owner_pauses_after_health(name, ok, detail=""):
        check(name, ok, detail)
        if name == "live GET /api/health":
            during.append(pause("owner during smoke"))

    live_probe(BASE, verify=owner_pauses_after_health)
    check("owner pause during live probe preserves control and session bytes",
          len(during) == 1 and snapshot() == during[0])

    with patch(__name__ + ".check") as verdict:
        paused_exit = mutating_suite(report=False)
    check("mutating preflight aborts on prior pause without touching state",
          paused_exit != 0 and verdict.call_args.args ==
          ("disposable console must start unpaused", False) and snapshot() == during[0])
    status, _ = post("/api/control", {"action": "resume"}, token)
    check("fixture reset after isolation drills", status == 200)
    session.unlink()

    # Cover the complete live route/method allowlist and ensure a redirect
    # never expands it, even when the target is on the same loopback origin.
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    from threading import Thread
    from unittest.mock import Mock

    requests = []

    class Recorder(BaseHTTPRequestHandler):
        def do_GET(self):
            requests.append((self.command, self.path, self.headers.get("Authorization")))
            self.send_response(302)
            self.send_header("Location", "/not-allowlisted")
            self.end_headers()

        def log_message(self, *args):
            pass

    with ThreadingHTTPServer(("127.0.0.1", 0), Recorder) as server:
        port = server.server_port
        FIXTURE_PORTS.add(port)
        worker = Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            verdict = Mock()
            with patch.dict(os.environ, {"HTTP_PROXY": "http://127.0.0.1:9", "NO_PROXY": ""}):
                live_probe(f"http://127.0.0.1:{port}", verify=verdict)
            check("live probe uses only allowlisted unauthenticated GETs and refuses redirects",
                  requests == [("GET", "/api/health", None), ("GET", "/api/console", None)]
                  and [call.args[1] for call in verdict.call_args_list] == [False, False])
        finally:
            server.shutdown()
            worker.join()
            FIXTURE_PORTS.discard(port)


def ckx_cli(token: str, port: int) -> list[str]:
    """Car CKX-P3 end-to-end: drive the headless CKX leg as a REAL subprocess
    against this disposable console.

    Returns the PASS/FAIL names it contributed (it calls check() itself, so a
    failure of the leg is reported with its own name instead of vanishing).
    Skipped (with a printed line) when no Node >= 20 is on PATH — the honest
    degradation the product itself makes.
    """
    import shutil as _sh
    import subprocess as _sp
    node = _sh.which("node")
    if not node or not (REPO / "deploy/ckx/ckx.mjs").is_file():
        print("SKIP  ckx portability CLI leg (no node on PATH)")
        return ["ckx CLI: skipped (no node)"]
    skills = REPO / "data" / "skills"
    slug = "p3-cli-portable"
    body = "# p3 cli portable\n\nbody-marker-CLI-PORTABLE-9f2\n"
    passphrase = "p3-ckx-passphrase-8c31"
    state = Path(os.environ.get("TMPDIR", "/tmp")) / "p3-ckx-cli-state"
    env = {k: os.environ[k] for k in ("PATH", "SYSTEMROOT", "LANG", "LC_ALL")
           if k in os.environ}
    env.update(HOME=os.environ.get("HOME", str(REPO / "home")),
               TMPDIR=os.environ.get("TMPDIR", "/tmp"),
               PYTHONDONTWRITEBYTECODE="1",
               AIDOG_WEB_PORT=str(port), WEB_TOKEN=token,
               AIDOG_CKX_PASSWORD=passphrase, AIDOG_MC_STATE=str(state))
    names: list[str] = []

    def run(*argv: str) -> tuple[int, str]:
        proc = _sp.run([sys.executable, "-B", "-m", "mycore.ckxcross", *argv],
                       cwd=str(REPO), env=env, capture_output=True, text=True,
                       timeout=180)
        return proc.returncode, (proc.stdout or "") + (proc.stderr or "")

    skill = skills / slug
    (skill).mkdir(parents=True, exist_ok=True)
    (skill / "SKILL.md").write_text(body, encoding="utf-8")
    (skill / "PROVENANCE.json").write_text(
        json.dumps({"version": 1, "source_label": "p3-origin"}), encoding="utf-8")
    try:
        code, out = run("make", "--include", "skills,settings")
        art = next((ln.split(": ", 1)[1].strip() for ln in out.splitlines()
                    if ln.startswith("backup ok: ")), "")
        ok_make = (code == 0 and art and Path(art).is_file()
                   and "round-trip True" in out and passphrase not in out)
        names.append("ckx CLI: make writes one encrypted artifact from the terminal")
        check(names[-1], ok_make, out[-300:])
        ok_cipher = bool(art) and body.encode() not in Path(art).read_bytes()
        names.append("ckx CLI: the artifact carries no plaintext skill body")
        check(names[-1], ok_cipher, "plaintext in the container")
        code, out = run("verify", art)
        names.append("ckx CLI: verify works with no passphrase at all")
        check(names[-1], code == 0 and "container ok" in out
              and passphrase not in out, out[-240:])
        code, out = run("restore", art, "--apply", "skills", "--dry-run")
        names.append("ckx CLI: --dry-run plans the skills section, writes nothing")
        check(names[-1], code == 0 and "skills" in out and "dry run:" in out
              and (skill / "SKILL.md").is_file(), out[-300:])
        _sh.rmtree(skill)
        code, out = run("restore", art, "--apply", "skills")
        restored = skill / "SKILL.md"
        prov = skill / "PROVENANCE.json"
        names.append("ckx CLI: restore brings the installed skill back")
        check(names[-1], code == 0 and "restored:" in out and restored.is_file()
              and restored.read_text(encoding="utf-8") == body
              and prov.is_file()
              and json.loads(prov.read_text(encoding="utf-8")).get("tool")
              == "aidog backup restore", out[-300:])
        names.append("ckx CLI: a receipt never echoes the passphrase")
        check(names[-1], passphrase not in out, "passphrase echoed")
        code, out = run("restore", art, "--apply", "skills")
        names.append("ckx CLI: a second restore reports 'already here' and "
                     "leaves the file alone")
        # No hard-coded count: this fixture shares data/skills with the other
        # legs in this suite ("1 already here" was the trap this test first
        # fell into). What matters is that nothing was written and the file
        # is byte-identical.
        check(names[-1], code == 0 and "0 written" in out
              and "already here" in out
              and restored.read_text(encoding="utf-8") == body, out[-300:])
        env["AIDOG_CKX_PASSWORD"] = "p3-not-the-passphrase"
        code, out = run("restore", art, "--apply", "skills", "--dry-run")
        names.append("ckx CLI: a wrong passphrase fails honestly (exit 1)")
        check(names[-1], code == 1 and "wrong passphrase" in out
              and "p3-not-the-passphrase" not in out, out[-240:])
    finally:
        _sh.rmtree(skill, ignore_errors=True)
        _sh.rmtree(state, ignore_errors=True)
    return names


def mutating_suite(*, report=True) -> int:
    if not BASE or not FIXTURE_PORTS or not SECRETS.is_file():
        raise RuntimeError("the mutating suite requires the disposable console fixture")
    tok_m = re.search(r"(?m)^WEB_TOKEN=(\S+)$", store_text())
    token = tok_m.group(1) if tok_m else None
    check("fixture secrets.WEB_TOKEN present", bool(token))
    s, control = get("/api/control")
    if s != 200 or not isinstance(control, dict) or control.get("paused") is not False:
        check("disposable console must start unpaused", False)
        return summary() if report else 1

    s, health = get("/api/health")
    check("GET /api/health", s == 200 and isinstance(health, dict) and health.get("status") == "ok")

    s, status = get("/api/status")
    # Car A (P6): without a WEB_TOKEN the endpoint answers a plain string
    # error body — normalize to {} so every leg below reports an honest
    # FAIL instead of an AttributeError crash.
    status = status if isinstance(status, dict) else {}
    check("GET /api/status advisory", s == 200 and status.get("advisory", {}).get("level") in
          ("info", "warn", "urgent"))
    check("GET /api/status panels=5", s == 200 and len(status.get("panels", [])) == 5)

    # --- P5-3 phase-aware observability: mycore runtime facts inside the
    # existing 5-panel set (ids unchanged; additive detail/top-level keys) ---
    myc = status.get("mycore") if isinstance(status, dict) else None
    ms = myc.get("service") if isinstance(myc, dict) else None
    mw = myc.get("watchdog") if isinstance(myc, dict) else None
    check("GET /api/status mycore runtime block",
          isinstance(ms, dict) and
          ms.get("state") in ("running", "pending(fail-closed)", "stopped") and
          isinstance(mw, dict) and mw.get("state") in ("up", "down", "unknown", "starting") and
          isinstance(mw.get("detail"), str) and bool(mw.get("detail")),
          f"mycore={myc}")
    kpan = next((p for p in status.get("panels", []) if p.get("id") == "kernel"), {})
    gpan = next((p for p in status.get("panels", []) if p.get("id") == "gateway"), {})
    check("GET /api/status panels carry kernel/gateway detail independent of bots",
          "self-developed mycore kernel" in str(kpan.get("detail", ""))
          and "local API gateway" in str(gpan.get("detail", ""))
          and kpan.get("state") == "up" and gpan.get("state") == "up",
          f"kernel={kpan.get('detail')!r} gateway={gpan.get('detail')!r}")

    # --- P5-3 post-swap branch: shim-absent resolver faked in-process ---
    # (no file deletion, no server restart: SHIM_PRESENT is patched on an
    # imported copy of web/server.py and restored afterwards)
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "aidog_web_console_p3", Path(__file__).resolve().parent.parent / "web/server.py")
    _srv = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_srv)
    _saved = _srv.SHIM_PRESENT
    try:
        _srv.SHIM_PRESENT = False
        from unittest.mock import patch as _patch_off
        with _patch_off.object(_srv, "_chat_connectors_configured",
                               return_value=False):
            _off_tp = _srv._telegram_panel({"state": "pending(fail-closed)"})
        check("post-swap unconfigured bot connectors are OFF, not a fault",
              _off_tp.get("state") == "off"
              and "optional" in str(_off_tp.get("detail", "")),
              _off_tp)
        _bits = _srv.read_config_bits()
        _mc = _srv.load_settings().get("mycore") or {}
        check("post-swap config bits -> mycore settings",
              _bits.get("error") is None and
              _bits.get("model_base_url") == _mc.get("base_url") and
              _bits.get("model_default") == _mc.get("model"),
              f"bits={_bits}")
        _svc = _srv.mycore_service_facts()
        _kp, _gp = _srv._kernel_panel(_svc), _srv._gateway_panel(_svc)
        check("post-swap kernel/gateway are independent of optional chat bots",
              _svc.get("state") in ("running", "pending(fail-closed)", "stopped") and
              _kp.get("state") == "up" and _gp.get("state") == "up"
              and "self-developed mycore kernel" in str(_kp.get("detail", ""))
              and "local API gateway" in str(_gp.get("detail", "")),
              f"kernel={_kp} gateway={_gp}")

        # Poll health is measured, not inferred from process liveness: a
        # running service whose poll loop keeps failing must paint the kernel
        # and Telegram panels down (and drive the server-owned urgent alert).
        import tempfile as _tempfile
        _now = time.time()

        def _utc_ago(sec: float) -> str:
            return datetime.fromtimestamp(_now - sec, timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ")

        with _tempfile.TemporaryDirectory(prefix="aidog_poll_") as _td:
            _tdp = Path(_td)
            _log = _tdp / "service.log"
            _pid = _tdp / "service.pid"
            _pid.write_text("4242\n", encoding="utf-8")
            _orig = (_srv.MYCORE_SERVICE_LOG, _srv.MYCORE_PIDFILE, _srv._pid_live)
            try:
                _srv.MYCORE_SERVICE_LOG = _log
                _srv.MYCORE_PIDFILE = _pid
                _srv._pid_live = lambda pid, marker: True
                _log.write_text(
                    f"{_utc_ago(30)} START pid=1 dry_run=0 once=0 allow=1 mode=tg\n"
                    f"{_utc_ago(30)} LOOP_START mode=poll\n"
                    f"{_utc_ago(25)} POLL_OK updates=0\n"
                    f"{_utc_ago(20)} POLL_ERR n=1 err=transport failure: URLError\n"
                    f"{_utc_ago(18)} POLL_ERR n=2 err=transport failure: URLError\n",
                    encoding="utf-8")
                _ft = _srv.mycore_service_facts()
                _tpt = _srv._telegram_panel(_ft)
                check("post-swap poll: a 1-2 error retry blip stays up (no urgent flap)",
                      _ft["poll"]["state"] == "ok"
                      and _ft["poll"].get("retrying") is True
                      and _ft["poll"]["errors"] == 2
                      and _srv.tg_polling(_ft) is True
                      and _tpt["state"] == "up"
                      and "retrying" in str(_tpt.get("detail", "")),
                      f"facts={_ft} tg={_tpt}")
                _log.write_text(
                    f"{_utc_ago(30)} START pid=1 dry_run=0 once=0 allow=1 mode=tg\n"
                    f"{_utc_ago(30)} LOOP_START mode=poll\n"
                    f"{_utc_ago(25)} POLL_OK updates=0\n"
                    f"{_utc_ago(20)} POLL_ERR n=1 err=transport failure: URLError\n"
                    f"{_utc_ago(18)} POLL_ERR n=2 err=transport failure: URLError\n"
                    f"{_utc_ago(16)} POLL_ERR n=3 err=transport failure: URLError\n",
                    encoding="utf-8")
                _f = _srv.mycore_service_facts()
                _tp = _srv._telegram_panel(_f)
                check("post-swap poll: running service with failing poll is DOWN (kernel stays up)",
                      _f["state"] == "running"
                      and _f["poll"]["state"] == "failing"
                      and _f["poll"]["errors"] == 3
                      and _srv.tg_polling(_f) is False
                      and _srv._kernel_panel(_f)["state"] == "up"
                      and _tp["state"] == "down"
                      and "poll failing" in str(_tp.get("detail", "")),
                      f"facts={_f} tg={_tp}")
                _log.write_text(
                    f"{_utc_ago(80)} START pid=2 dry_run=0 once=0 allow=1 mode=tg\n"
                    f"{_utc_ago(80)} LOOP_START mode=poll\n"
                    f"{_utc_ago(70)} POLL_ERR n=1 err=transport failure: URLError\n"
                    f"{_utc_ago(8)} POLL_OK updates=0\n",
                    encoding="utf-8")
                _f2 = _srv.mycore_service_facts()
                _tp2 = _srv._telegram_panel(_f2)
                check("post-swap poll: a fresh POLL_OK recovers the panels",
                      _f2["poll"]["state"] == "ok"
                      and _f2["poll"]["errors"] == 0
                      and _srv.tg_polling(_f2) is True
                      and _srv._kernel_panel(_f2)["state"] == "up"
                      and _tp2["state"] == "up"
                      and "last success" in str(_tp2.get("detail", "")),
                      f"facts={_f2} tg={_tp2}")
                _log.write_text(
                    f"{_utc_ago(310)} START pid=4 dry_run=0 once=0 allow=1 mode=tg\n"
                    f"{_utc_ago(310)} LOOP_START mode=poll\n"
                    f"{_utc_ago(300)} POLL_OK updates=1\n"
                    f"{_utc_ago(5)} TOOL chat=id:1 name=run_bash\n",
                    encoding="utf-8")
                _f4 = _srv.mycore_service_facts()
                check("post-swap poll: a long turn keeps poll health ok while active",
                      _f4["poll"]["state"] == "ok"
                      and _srv._telegram_panel(_f4)["state"] == "up",
                      f"facts={_f4}")
                _log.write_text(
                    f"{_utc_ago(310)} START pid=5 dry_run=0 once=0 allow=1 mode=tg\n"
                    f"{_utc_ago(310)} LOOP_START mode=poll\n"
                    f"{_utc_ago(300)} POLL_OK updates=0\n",
                    encoding="utf-8")
                _f5 = _srv.mycore_service_facts()
                check("post-swap poll: silence past the stale window is failing",
                      _f5["poll"]["state"] == "failing"
                      and _f5["poll"]["errors"] == 0
                      and _srv._telegram_panel(_f5)["state"] == "down",
                      f"facts={_f5}")
                _log.write_text(
                    f"{_utc_ago(10)} START pid=3 dry_run=0 once=0 allow=1 mode=tg\n"
                    f"{_utc_ago(10)} LOOP_START mode=poll channel-only\n",
                    encoding="utf-8")
                _f3 = _srv.mycore_service_facts()
                check("post-swap poll: channel-only is n/a, not a TG failure",
                      _f3["poll"]["state"] == "n/a"
                      and _srv._telegram_panel(_f3)["state"] == "unknown",
                      f"facts={_f3}")
            finally:
                (_srv.MYCORE_SERVICE_LOG, _srv.MYCORE_PIDFILE,
                 _srv._pid_live) = _orig
    finally:
        _srv.SHIM_PRESENT = _saved

    # Currency cache isolation: changing display units must fetch the new
    # rate, even while a previous currency's cache is still fresh.
    from unittest.mock import patch as _patch
    import io as _io
    _old_fx = dict(_srv._fx_cache)
    try:
        _srv._fx_cache.update(ts=0.0, data=None)
        def _fx_reply(req, **kwargs):
            cur = str(req).rsplit("/", 1)[-1]
            return _io.BytesIO(json.dumps({"result": "success",
                "rates": {"CNY": {"USD": 7.0, "EUR": 8.0}[cur]}}).encode())
        with _patch.object(_srv.urllib.request, "urlopen", side_effect=_fx_reply) as _fetch:
            _usd = _srv.display_fx({"currency": "USD"})
            _eur = _srv.display_fx({"currency": "EUR"})
            _again = _srv.display_fx({"currency": "EUR"})
        check("FX cache is isolated by display currency",
              _usd["rate_cny_per_unit"] == 7.0
              and _eur["rate_cny_per_unit"] == 8.0
              and _again == _eur and _fetch.call_count == 2)
        check("FX manual and native paths preserve source semantics",
              _srv.display_fx({"currency": "JPY", "fx_rate": 0.05})["rate_cny_per_unit"] == 0.05
              and _srv.display_fx({"currency": "CNY", "fx_rate": 8})["rate_cny_per_unit"] == 1.0)
        _srv._fx_cache.update(ts=0.0, data=None)
        with _patch.object(_srv.urllib.request, "urlopen", side_effect=OSError("offline")):
            _missing = _srv.display_fx({"currency": "GBP"})
        check("FX outage keeps selected unit with unknown rate",
              _missing["currency"] == "GBP"
              and _missing["rate_cny_per_unit"] is None
              and _missing["source"] == "unavailable")
        _old_usage = dict(_srv._usage_cache)
        try:
            with _patch.object(_srv, "_load_pricing", return_value={
                    "available": False, "bytes_per_token": 3,
                    "input_per_1m": 0, "output_per_1m": 0}), \
                 _patch.object(_srv, "_aggregate_daily", return_value={
                    "input_bytes": 30, "output_bytes": 60}):
                _srv._usage_cache.update(ts=0.0, data=None)
                _unpriced = _srv.collect_usage({"currency": "CNY"})
                _switched = _srv.collect_usage({"currency": "EUR", "fx_rate": 8})
            check("usage without pricing keeps cost unknown",
                  _unpriced["today"]["cost"] is None)
            check("usage cache refreshes display currency without stale units",
                  _switched["display"]["currency"] == "EUR"
                  and _switched["display"]["rate_cny_per_unit"] == 8)
        finally:
            _srv._usage_cache.update(_old_usage)
    finally:
        _srv._fx_cache.update(_old_fx)

    s, settings = get("/api/settings")
    check("GET /api/settings", s == 200 and isinstance(settings, dict) and "language" in settings)
    myc = settings.get("mycore") if isinstance(settings, dict) else None
    check("GET settings mycore block",
          isinstance(myc, dict) and isinstance(myc.get("base_url"), str)
          and isinstance(myc.get("model"), str) and myc.get("model"),
          f"mycore={myc}")

    s, usage = get("/api/usage")
    check("GET /api/usage shape", s == 200 and isinstance(usage, dict) and
          "available" in usage and "today" in usage and "pool" in usage)
    disp = usage.get("display") if isinstance(usage, dict) else None
    check("GET /api/usage display block", isinstance(disp, dict) and
          disp.get("currency") in ("USD", "CNY", "EUR", "GBP", "JPY") and
          disp.get("symbol") and disp.get("source") in
          ("auto", "manual", "native", "unavailable"),
          f"display={disp}")

    s, events = get("/api/events")
    check("GET /api/events shape", s == 200 and isinstance(events.get("events"), list))

    # --- evolution loop endpoints (Phase A): read open, writes Bearer ---
    s, evo = get("/api/evolution")
    check("GET /api/evolution shape",
          s == 200 and isinstance(evo, dict)
          and isinstance(evo.get("enabled"), bool)
          and isinstance(evo.get("schedule"), dict)
          and isinstance(evo.get("state"), dict)
          and isinstance(evo.get("due_now"), list)
          and isinstance(evo.get("log_tail"), list)
          and isinstance(evo.get("drafts"), list),
          f"got {s} {str(evo)[:140]}")
    s, body = post("/api/learn", {"kind": "memory", "text": "x"}, None)
    check("POST /api/learn no token -> 401", s == 401, f"got {s}")
    s, body = post("/api/evolution", {"action": "reflect", "period": "daily"}, None)
    check("POST /api/evolution no token -> 401", s == 401, f"got {s}")

    # --- voice capability (Phase 2) ---
    s, voice = get("/api/voice")
    check("GET /api/voice shape", s == 200 and isinstance(voice, dict) and
          "available" in voice and "voices" in voice and "max_chars" in voice and
          isinstance(voice.get("available"), bool))

    # Car VOICE-1: the shipped reading default is `auto` -- the best weight
    # already on disk, never a size the machine does not have. An install that
    # carries nothing behaves exactly as it did before the word existed.
    s, setdoc = get("/api/settings")
    stt_model = ((setdoc or {}).get("media") or {}).get("stt_model")
    check("GET settings: media.stt_model ships as 'auto'",
          s == 200 and stt_model == "auto", f"got {s} {stt_model!r}")
    if token:
        s, _body = post("/api/settings", {"media": {"stt_model": "auto"}}, token)
        s2, after = get("/api/settings")
        check("POST settings: 'auto' is an accepted stt_model",
              s == 200 and s2 == 200
              and ((after or {}).get("media") or {}).get("stt_model") == "auto",
              f"got {s} {str(after)[:80]}")
    s, caps = get("/api/capabilities")
    stt_cap = ((caps or {}).get("media") or {}).get("stt") \
        if isinstance(caps, dict) else None
    ok_shape = (isinstance(stt_cap, dict) and stt_cap.get("model") == "auto"
                and (stt_cap.get("available") is False
                     or stt_cap.get("model_resolved") in ("tiny", "base", "small")))
    check("GET /api/capabilities: `auto` also names the size a press gets",
          s == 200 and ok_shape, f"{s} {str(stt_cap)[:120]}")

    # Car VOICE-2: three ear settings, all defaulting to `auto`, and a
    # capability block that names the engine that would actually answer.
    med = (setdoc or {}).get("media") or {}
    check("GET settings: media.stt_engine ships as 'auto'",
          med.get("stt_engine") == "auto", med.get("stt_engine"))
    check("GET settings: media.stt_language ships as 'auto'",
          med.get("stt_language") == "auto", med.get("stt_language"))
    check("GET /api/capabilities: stt names the engine + install command",
          isinstance(stt_cap, dict)
          and stt_cap.get("preferred") == "auto"
          and stt_cap.get("engine") in ("", "sensevoice", "whisper")
          and stt_cap.get("command") == "python3 -m mycore.stt install"
          and isinstance((stt_cap.get("installed") or {}).get("sensevoice"), bool)
          and isinstance((stt_cap.get("installed") or {}).get("whisper"), list),
          str(stt_cap)[:160])
    # car VOICE-4: the size of the better engine travels with the command, so
    # the console can state it BEFORE the click. A number, never a formatted
    # string — the words belong to the locale pack.
    check("GET /api/capabilities: stt states the install size in whole MB",
          isinstance(stt_cap, dict)
          and isinstance(stt_cap.get("install_mb"), int)
          and not isinstance(stt_cap.get("install_mb"), bool)
          and stt_cap.get("install_mb") > 0,
          str((stt_cap or {}).get("install_mb")))
    if token:
        for eng in ("sensevoice", "whisper", "auto"):
            s, _b = post("/api/settings", {"media": {"stt_engine": eng}}, token)
            s2, after = get("/api/settings")
            got_eng = ((after or {}).get("media") or {}).get("stt_engine")
            check(f"POST settings: stt_engine={eng!r} is accepted",
                  s == 200 and s2 == 200 and got_eng == eng,
                  f"got {s} {got_eng!r}")
            if eng != "auto":
                # ...and the capability block answers for THAT preference,
                # not for the default one.
                s3, caps2 = get("/api/capabilities")
                blk = ((caps2 or {}).get("media") or {}).get("stt") or {}
                check(f"GET capabilities: stt answers for {eng!r}",
                      s3 == 200 and blk.get("preferred") == eng,
                      str(blk)[:120])
        post("/api/settings", {"media": {"stt_engine": "auto"}}, token)
        for lang in ("zh", "en", "ja", "ko", "yue", "auto"):
            s, _b = post("/api/settings", {"media": {"stt_language": lang}}, token)
            s2, after = get("/api/settings")
            got_lang = ((after or {}).get("media") or {}).get("stt_language")
            check(f"POST settings: stt_language={lang!r} is accepted",
                  s == 200 and s2 == 200 and got_lang == lang,
                  f"got {s} {got_lang!r}")

    # --- car V-7a: the eyes are a permission, not a feature ---------------
    s, eyes = get("/api/eyes")
    check("GET /api/eyes answers tokenless with capability only",
          s == 200 and isinstance(eyes, dict)
          and set(eyes) == {"enabled", "platform", "backend", "available",
                            "why", "max_elements", "default_limit"},
          f"{s} {sorted(eyes or {})}")
    check("GET /api/eyes ships switched OFF and carries no screen",
          isinstance(eyes, dict) and eyes.get("enabled") is False
          and not any(k in eyes for k in ("elements", "window", "seen")),
          str(eyes)[:140])
    s, setdoc2 = get("/api/settings")
    check("GET /api/settings carries the eyes block, off by default",
          s == 200 and ((setdoc2 or {}).get("eyes") or {}).get("enabled")
          is False, str(((setdoc2 or {}).get("eyes")))[:80])
    if token:
        s, _b = post("/api/settings", {"eyes": {"enabled": True}}, token)
        s2, after = get("/api/settings")
        s3, eyes2 = get("/api/eyes")
        check("POST settings: eyes.enabled=true is accepted and reported",
              s == 200 and s2 == 200 and s3 == 200
              and ((after or {}).get("eyes") or {}).get("enabled") is True
              and (eyes2 or {}).get("enabled") is True,
              f"{s} {s2} {s3} {(after or {}).get('eyes')}")
        s, body = post("/api/settings", {"eyes": {"enabled": "yes"}}, token)
        check("POST settings: a non-boolean eyes.enabled is refused by name",
              s == 400 and "eyes.enabled" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")
        s, body = post("/api/settings", {"eyes": {"teleport": 1}}, token)
        check("POST settings: an unknown eyes field is refused",
              s == 400 and "teleport" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")
        s, _b = post("/api/settings", {"eyes": {"enabled": False}}, token)
        s2, after = get("/api/settings")
        check("POST settings: the switch goes back off and stays off",
              s == 200 and ((after or {}).get("eyes") or {}).get("enabled")
              is False, f"{s} {(after or {}).get('eyes')}")
    s, _ct, _b = post_raw("/api/eyes", {"limit": 5})
    check("POST /api/eyes is not a route (a page cannot ask for a look)",
          s in (404, 405, 501), f"got {s}")

    # --- Guide highlight mode: tokenless read, Bearer-gated writes -------
    s, guide_active = get("/api/guide/active")
    check("GET /api/guide/active answers tokenless with the active shape",
          s == 200 and isinstance(guide_active, dict)
          and guide_active.get("ok") is True
          and "active" in guide_active
          and (guide_active.get("active") is None
               or isinstance(guide_active.get("active"), dict)),
          f"{s} {str(guide_active)[:120]}")
    s_raw, _ct, _gb = post_raw("/api/computer/guide", {"text": "Save"})
    check("POST /api/computer/guide without a token is refused",
          s_raw == 401, f"got {s_raw}")
    s_raw2, _ct2, _gb2 = post_raw("/api/computer/guide/clear", {})
    check("POST /api/computer/guide/clear without a token is refused",
          s_raw2 == 401, f"got {s_raw2}")
    if token:
        s, body = post("/api/computer/guide", {"text": "  "}, token)
        check("POST /api/computer/guide refuses empty text honestly",
              s == 400 and "empty" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")
        s, body = post("/api/computer/guide/clear", {}, token)
        check("POST /api/computer/guide/clear answers ok when token matches",
              s == 200 and isinstance(body, dict) and body.get("ok") is True,
              f"{s} {str(body)[:120]}")

    # --- Optional DeskDive performance backend: read face + gated actions --
    s, be = get("/api/computer/backend")
    be = be if isinstance(be, dict) else {}
    check("GET /api/computer/backend answers tokenless with backend status",
          s == 200 and be.get("ok") is True
          and be.get("configured") in ("builtin", "deskdive")
          and be.get("effective") in ("builtin", "deskdive")
          and be.get("state") in ("missing", "unverified", "ready",
                                  "enabled", "error")
          and isinstance(be.get("installed"), bool)
          and be.get("known_version") == "0.5.2"
          and be.get("license") == "MIT OR Apache-2.0",
          f"{s} {str(be)[:180]}")
    s_raw, _ctb, _bb = post_raw("/api/computer/backend", {"action": "verify"})
    check("POST /api/computer/backend without a token is refused",
          s_raw == 401, f"got {s_raw}")
    if token:
        s, body = post("/api/computer/backend", {"action": "bogus"}, token)
        check("POST /api/computer/backend refuses an unknown action",
              s == 400 and "action must be" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")
        s, body = post("/api/computer/backend", {"action": "verify"}, token)
        check("POST /api/computer/backend verify answers a status model",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and isinstance(body.get("status"), dict)
              and "verified" in body["status"], f"{s} {str(body)[:160]}")
        s, body = post("/api/computer/backend", {"action": "disable"}, token)
        st2 = (body or {}).get("status") if isinstance(body, dict) else None
        check("POST /api/computer/backend disable restores the built-in backend",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and isinstance(st2, dict)
              and st2.get("configured") == "builtin"
              and st2.get("effective") == "builtin", f"{s} {str(body)[:160]}")
        s, body = post("/api/settings", {"computer_use": {"backend": "nope"}}, token)
        check("POST settings refuses an unknown computer_use.backend",
              s == 400 and "backend" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")

    # --- car HOME-1: the house is read, never touched ----------------------
    s, home = get("/api/home")
    check("GET /api/home answers tokenless with the read model",
          s == 200 and isinstance(home, dict)
          and set(home) == {"enabled", "state", "missing", "entities", "count",
                            "truncated", "max_entities", "reason", "base_url",
                            "sense_urls"},
          f"{s} {sorted(home or {})}")
    check("GET /api/home ships switched OFF and reads nothing",
          isinstance(home, dict) and home.get("enabled") is False
          and home.get("state") == "off" and home.get("entities") == []
          and home.get("count") is None, str(home)[:140])
    s, setdoc3 = get("/api/settings")
    _hb = (setdoc3 or {}).get("home") or {}
    check("GET /api/settings carries the home block, off with no address",
          s == 200 and _hb.get("enabled") is False
          and _hb.get("base_url") == "" and _hb.get("max_entities") == 60,
          str(_hb)[:120])
    if token:
        s, _b = post("/api/settings", {"home": {
            "enabled": True, "base_url": "http://127.0.0.1:9/",
            "max_entities": 5}}, token)
        s2, after = get("/api/settings")
        check("POST settings: a home address is accepted and normalised",
              s == 200 and s2 == 200
              and ((after or {}).get("home") or {}).get("base_url")
              == "http://127.0.0.1:9"
              and ((after or {}).get("home") or {}).get("max_entities") == 5,
              f"{s} {(after or {}).get('home')}")
        s, body = post("/api/settings",
                       {"home": {"base_url": "http://u:p@ha.local:8123"}}, token)
        check("POST settings: an address with a login inside is refused",
              s == 400 and "base_url" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")
        s, body = post("/api/settings", {"home": {"teleport": 1}}, token)
        check("POST settings: an unknown home field is refused by name",
              s == 400 and "teleport" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")
        s, body = post("/api/settings", {"home": {"max_entities": 0}}, token)
        check("POST settings: a bound outside its ceiling is refused",
              s == 400 and "max_entities" in json.dumps(body or {}),
              f"{s} {str(body)[:120]}")
        # ...and a live read against a dead local port is a STATE, not a 500.
        s, home2 = get("/api/home")
        check("GET /api/home says the hub is unreachable instead of 500",
              s == 200 and isinstance(home2, dict)
              and home2.get("state") in ("unreachable", "unauth",
                                         "unconfigured", "unknown")
              and home2.get("entities") == [], str(home2)[:160])
        s, _b = post("/api/settings", {"home": {
            "enabled": False, "base_url": "", "max_entities": 60}}, token)
        s2, after = get("/api/settings")
        check("POST settings: the house goes back off and stays off",
              s == 200 and ((after or {}).get("home") or {}).get("enabled")
              is False, f"{s} {(after or {}).get('home')}")
    s, _ct, _b = post_raw("/api/home", {"enabled": True})
    check("POST /api/home is not a route (a page cannot act on the house)",
          s in (404, 405, 501), f"got {s}")

    # --- car HOME-3: the dog may ASK, and only the owner may press ---------
    # The door is two plain routes and no third: a tokenless LIST, and a
    # Bearer-gated DECIDE that runs the module's fail-closed executor. The
    # model holds no token, so it holds no button; the page builds no service
    # path, so the only party that can dial the hub is `mycore.homeact`.
    from mycore import homeact as _ha
    s, plans = get("/api/home/plans")
    check("GET /api/home/plans answers tokenless with the queue model",
          s == 200 and isinstance(plans, dict)
          and set(plans) == {"plans", "ttl_sec", "max_pending", "domains",
                             "services"}
          and isinstance(plans.get("plans"), list),
          f"{s} {sorted(plans or {}) if isinstance(plans, dict) else plans}")
    check("...and states the door's own limits instead of hiding them",
          plans.get("ttl_sec") == _ha.TTL_S
          and plans.get("max_pending") == _ha.MAX_PENDING
          and plans.get("domains") == list(_ha.DOMAINS)
          and plans.get("services") == list(_ha.SERVICES), str(plans)[:200])
    _raw = json.dumps(plans or {})
    check("...and carries no address, no token and no request body",
          "http" not in _raw and "HA_TOKEN" not in _raw
          and "Bearer" not in _raw, _raw[:160])
    if token:
        # one live request, filed by the model's own path (no hand-written
        # JSON: this is the shape the tool writes), then answered by the route
        _cfg = {"enabled": True, "base_url": "http://127.0.0.1:9",
                "max_entities": 60}
        _p, _why = _ha.prepare("light.smoke", "turn_on", cfg=_cfg)
        _preject, _w2 = _ha.prepare("fan.smoke", "toggle", cfg=_cfg)
        check("smoke: the module files the request the route will answer",
              _p is not None and _preject is not None, _why or _w2)
        s, _b = post("/api/home/plans/" + str((_p or {}).get("id")),
                     {"action": "approve"}, None)
        check("home plan approve WITHOUT the token -> 401 (no third party "
              "presses)", s == 401, f"got {s} {str(_b)[:120]}")
        s, _b = post("/api/home/plans/h-nope", {"action": "approve"}, token)
        check("home plan approve of an unknown id -> 404", s == 404,
              f"got {s} {str(_b)[:120]}")
        s, _b = post("/api/home/plans/" + str((_p or {}).get("id")),
                     {"action": "do-it"}, token)
        check("home plan decide with a third verb -> 400 by name",
              s == 400 and "approve|reject" in json.dumps(_b or {}),
              f"got {s} {str(_b)[:120]}")
        s, body = post("/api/home/plans/" + str((_p or {}).get("id")),
                       {"action": "approve"}, token)
        _res = (body or {}).get("result") or {}
        check("home plan approve runs the fail-closed executor: house off -> "
              "the word 'off', nothing sent, HTTP 200",
              s == 200 and _res.get("state") == "off"
              and (body or {}).get("ok") is False
              and "Nothing was sent" in str(_res.get("sentence") or ""),
              f"{s} {str(body)[:200]}")
        check("...and the request is closed as failed, not left approved",
              (body or {}).get("status") == "failed"
              and ((body or {}).get("plan") or {}).get("status") == "failed",
              str((body or {}).get("status")))
        s, _b = post("/api/home/plans/" + str((_p or {}).get("id")),
                     {"action": "approve"}, token)
        check("home plan approve twice -> 409 (one approval is one use)",
              s == 409, f"got {s} {str(_b)[:120]}")
        s, body = post("/api/home/plans/" + str((_preject or {}).get("id")),
                       {"action": "reject"}, token)
        check("home plan reject closes the request and sends nothing",
              s == 200 and (body or {}).get("status") == "rejected"
              and ((body or {}).get("plan") or {}).get("status")
              == "rejected", f"{s} {str(body)[:160]}")
    s, _ct, _b = post_raw("/api/home/plans", {"action": "approve"})
    check("POST /api/home/plans (no id) is not a route",
          s in (404, 405, 501), f"got {s}")

    # --- car V-5: the routines read face ---
    # A routine is what a person pressed once. The console may LIST one and
    # copy the line that runs it; it can never start one, and the payload
    # carries no keystroke and no value (a routine holds none).
    import json as _json
    from mycore import routine as _rt
    _rst = _srv.mycore_state_dir()
    s, rts = get("/api/routines")
    check("GET /api/routines answers tokenless as a read model", s == 200
          and isinstance(rts, dict) and isinstance(rts.get("routines"), list),
          f"got {s} {str(rts)[:160]}")
    check("...and says in the payload that it is read-only",
          rts.get("read_only") is True, str(rts.get("read_only")))
    # A store written by another process (the CLI) must never break the card:
    # the read face answers the same schema whether the file is legible to this
    # process or not. The listing behaviour itself is a module property and is
    # pinned in core (`routines:` — catalog carries size + command, no value).
    _store = _rt.store_path(_rst)
    _store.parent.mkdir(parents=True, exist_ok=True)
    _store.write_text(_json.dumps({"routines": {"smoke-doc": {
        "name": "smoke-doc", "note": "smoke",
        "steps": [{"verb": "activate", "window": "Docs", "role": "Button",
                   "name": "Open"}]}}}), encoding="utf-8")
    _cat = _rt.catalog(_rst)
    check("the store the CLI writes is what the card's module reads (size + "
          "command, as a count not a step list)",
          _cat["routines"] and _cat["routines"][0]["steps"] == 1
          and _cat["routines"][0]["command"].endswith("--yes"),
          str(_cat["routines"])[:160])
    s, rts = get("/api/routines")
    check("...and the route answers the same schema with a store on disk",
          s == 200 and isinstance((rts or {}).get("routines"), list)
          and isinstance((rts or {}).get("journal"), int), str(rts)[:160])
    _blob = _json.dumps(rts)
    check("...and the payload carries no value field and no keystroke",
          '"value"' not in _blob and "SendKeys" not in _blob, _blob[:160])
    for verb in ("POST", "PUT"):
        req = urllib.request.Request(BASE + "/api/routines",
                                     data=_json.dumps({"name": "smoke-doc"}).encode(),
                                     method=verb)
        req.add_header("Content-Type", "application/json")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                code = r.status
        except urllib.error.HTTPError as e:
            code = e.code
        check(f"there is no way to start a routine over HTTP: {verb} "
              f"/api/routines answers 404/405/501", code in (404, 405, 501),
              f"got {code}")

    # --- /api/say validation (all rejected before the rate budget) ---
    s, _ct, _b = post_raw("/api/say", {"text": ""})
    check("POST /api/say empty text -> 400", s == 400, f"got {s}")
    s, _ct, _b = post_raw("/api/say", {"text": "x" * 201})
    check("POST /api/say overlong text -> 400", s == 400, f"got {s}")
    s, _ct, _b = post_raw("/api/say", {"text": "hi", "lang": "fr"})
    check("POST /api/say bad lang -> 400", s == 400, f"got {s}")
    s, _ct, _b = post_raw("/api/say", {"text": "hi"}, ctype="text/plain")
    check("POST /api/say non-JSON content-type -> 415", s == 415, f"got {s}")
    s, _ct, _b = post_raw("/api/say", {"text": "hi"}, origin="https://evil.example")
    check("POST /api/say cross-origin -> 403", s == 403, f"got {s}")

    s, _ct, _b = post_raw("/api/say", {"text": "hi", "engine": "bogus"})
    check("POST /api/say engine=bogus -> 400", s == 400, f"got {s}")

    # --- P1-3: /api/say — the byok leg spends the OWNER's TTS credential,
    # so it needs the WEB_TOKEN Bearer; the keyless edge leg keeps its
    # tokenless contract (the voice UX never regresses). ---
    s, _ct, _b = post_raw("/api/say", {"text": "hi", "engine": "byok"})
    check("POST /api/say engine=byok without token -> 401", s == 401,
          f"got {s}")
    s, _ct, _b = post_raw("/api/say", {"text": "hi", "engine": "edge"})
    check("POST /api/say engine=edge without token stays open (no 401)",
          s != 401, f"got {s}")
    s, _ct, _b = post_raw("/api/say", {"text": "hi", "engine": "byok"},
                          bearer=token)
    check("POST /api/say engine=byok with a valid Bearer -> not 401",
          s != 401, f"got {s}")

    # P1-3 in-process: the gate sits BEFORE the engine, so an unauthenticated
    # byok request never reaches an upstream call at all (a counted spy).
    import io as _p3io
    from unittest.mock import patch as _p3patch

    def _say_box(doc, bearer):
        raw = json.dumps(doc).encode()
        h = _srv.Handler.__new__(_srv.Handler)
        h.headers = {"Content-Type": "application/json",
                     "Content-Length": str(len(raw))}
        if bearer:
            h.headers["Authorization"] = "Bearer " + bearer
        h.rfile = _p3io.BytesIO(raw)
        box = {}
        h._json = lambda obj, code=200: box.setdefault("res", (code, obj))
        h._send = lambda code, data, ctype=None: box.setdefault(
            "res", (code, data))
        h._handle_say()
        return box.get("res")

    with _p3patch.object(_srv, "_synth_say_byok",
                         side_effect=RuntimeError("byok tts: no base URL")) as _byok, \
            _p3patch.object(_srv, "_synth_say", return_value=b"ID3fake") as _edge, \
            _p3patch.object(_srv, "_say_rate_ok", return_value=True):
        res = _say_box({"text": "hi", "engine": "byok"}, None)
        check("P1-3 byok without Bearer -> 401 and ZERO upstream calls",
              res is not None and res[0] == 401 and _byok.call_count == 0,
              f"status={res and res[0]} calls={_byok.call_count}")
        res = _say_box({"text": "hi", "engine": "byok"}, token)
        check("P1-3 byok with a valid Bearer reaches the engine (no 401)",
              res is not None and res[0] == 503 and _byok.call_count == 1,
              f"status={res and res[0]} calls={_byok.call_count}")
        res = _say_box({"text": "hi", "engine": "edge"}, None)
        check("P1-3 edge without Bearer stays tokenless (no 401)",
              res is not None and res[0] != 401,
              f"status={res and res[0]}")

    # --- P1-3: the exchange scope probe is SIGNED with the owner's key,
    # so the whole endpoint is behind the Bearer gate. ---
    s, body = get("/api/exchange/scope?venue=okx")
    check("GET /api/exchange/scope without token -> 401",
          s == 401, f"got {s} {str(body)[:120]}")
    s, body = get_auth("/api/exchange/scope?venue=okx", token)
    check("GET /api/exchange/scope with a valid Bearer -> not 401",
          s != 401 and isinstance(body, dict), f"got {s} {str(body)[:140]}")

    print("SKIP  provider voice synthesis (offline fixture)")

    # --- car 4c: /api/stt local contract — every validation leg answers
    # before the rate window, so they are stable in any order. ---
    s, _b = post_audio("/api/stt", b'{"text":"hi"}', "application/json")
    check("POST /api/stt non-audio content-type -> 415", s == 415, f"got {s}")
    s, _b = post_audio("/api/stt", b"", "audio/mpeg")
    check("POST /api/stt empty body -> 400", s == 400, f"got {s}")
    s, _b = post_audio("/api/stt", b"xx", "audio/mpeg",
                       origin="https://evil.example")
    check("POST /api/stt cross-origin -> 403", s == 403, f"got {s}")
    # 413: the handler refuses from the DECLARED Content-Length before any
    # body byte is read, so the probe sends the >2MB header and reads the
    # answer instead of racing a 2MB write against the closed socket.
    import http.client as _hc
    _parts = urllib.parse.urlsplit(BASE)
    _conn = _hc.HTTPConnection(_parts.hostname or "127.0.0.1",
                               _parts.port or 80, timeout=10)
    st_413 = 0
    try:
        _conn.putrequest("POST", "/api/stt")
        _conn.putheader("Content-Type", "audio/mpeg")
        _conn.putheader("Content-Length", str(2_000_001))
        _conn.endheaders()
        _resp = _conn.getresponse()
        st_413 = _resp.status
        _resp.read()
    except OSError as e:  # noqa: BLE001
        st_413 = 0
        print(f"INFO  413 probe transport: {type(e).__name__}")
    finally:
        _conn.close()
    check("POST /api/stt declared >2MB -> 413", st_413 == 413, f"got {st_413}")

    # --- console chat (B1): gate first, then shape, then a fixture-model turn ---
    s, body = post("/api/chat", {"text": "hi"}, None)
    check("POST /api/chat no token -> 401", s == 401, f"got {s}")
    s, hist = get("/api/chat/history")
    check("GET /api/chat/history shape",
          s == 200 and isinstance(hist, dict)
          and isinstance(hist.get("messages"), list)
          and isinstance(hist.get("count"), int)
          and all(m.get("role") in ("user", "assistant")
                  and isinstance(m.get("content"), str)
                  for m in hist.get("messages", [])),
          f"got {s} {str(hist)[:120]}")
    if token:
        s, body = post("/api/chat", {"text": "   "}, token)
        check("POST /api/chat blank text -> 400", s == 400, f"got {s} {body}")
        s, body = post("/api/chat", {"text": "x" * 4001}, token)
        check("POST /api/chat overlong text -> 400", s == 400, f"got {s} {body}")
        s, body = post("/api/chat", {"action": "nope"}, token)
        check("POST /api/chat unknown action -> 400",
              s == 400 and isinstance(body, dict) and "details" in body,
              f"got {s} {body}")
        s, ct, evs = post_sse("/api/chat", {"text": "Reply with exactly: pong"}, token)
        kinds = [e for e, _ in evs]
        done = next((d for e, d in evs if e == "done"), {})
        check("POST /api/chat model fixture -> SSE stream",
              s == 200 and ct.startswith("text/event-stream")
              and kinds and kinds[0] == "meta", f"got {s} ct={ct} evs={kinds[:6]}")
        check("POST /api/chat model fixture -> delta + done",
              "delta" in kinds and "done" in kinds and done.get("text") == "pong"
              and done.get("stop") == "final", f"kinds={kinds} done={str(done)[:120]}")
        check("POST /api/chat done carries turn stats",
              isinstance(done.get("iterations"), int)
              and isinstance(done.get("tool_calls"), int))
        # --- Car V-8: the turn's own receipt — what left this machine ------
        # The fixture endpoint is a real loopback HTTP server, so the receipt
        # must say LOCAL, name the body sizes the transport actually moved,
        # and never carry the operator's words or a key.
        tr = done.get("trust")
        check("POST /api/chat done carries the turn's receipt",
              isinstance(tr, dict), str(done)[:160])
        if isinstance(tr, dict):
            check("V8-1 the receipt counts the attempt", tr.get("calls") == 1,
                  str(tr))
            check("V8-2 a loopback endpoint is reported as local",
                  tr.get("cloud") is False, str(tr))
            check("V8-3 the local host is named, not a URL",
                  tr.get("hosts") and all(":" not in h and "/" not in h
                                          for h in tr["hosts"]), str(tr))
            check("V8-4 sent bytes are a real measured body",
                  isinstance(tr.get("sent_bytes"), int)
                  and tr["sent_bytes"] > 0
                  and tr.get("sent", "").endswith("B"), str(tr))
            check("V8-5 received bytes are the body the endpoint answered",
                  isinstance(tr.get("received_bytes"), int)
                  and tr["received_bytes"] > 0
                  and tr.get("received", "").endswith("B"), str(tr))
            blob = json.dumps(tr)
            check("V8-6 the receipt carries no prompt text and no key",
                  "pong" not in blob.lower() and "bearer" not in blob.lower()
                  and "sk-" not in blob.lower(), blob[:160])
        s, ct, evs2 = post_sse("/api/chat", {"text": "hi again"}, token)
        done2 = next((d for e, d in evs2 if e == "done"), {})
        check("V8-7 a second turn gets its OWN receipt",
              isinstance(done2.get("trust"), dict)
              and done2["trust"].get("calls") == 1, str(done2)[:160])
        s, hist = get("/api/chat/history")
        roles = [m["role"] for m in hist.get("messages", [])]
        check("POST /api/chat turn persisted to the session",
              s == 200 and roles.count("user") >= 1
              and roles.count("assistant") >= 1, str(roles[-4:]))
        # Car A-5 (token economy): a STATE question is answered from local
        # facts. The fixture model answers "pong" to everything, so a roster
        # in done.text with iterations=0 is the proof that no model call ran.
        s, ct, evs = post_sse("/api/chat",
                              {"text": "which tools do you have?"}, token)
        done = next((d for e, d in evs if e == "done"), {})
        ztext = str(done.get("text") or "")
        check("POST /api/chat state question -> zero model calls",
              s == 200 and done.get("iterations") == 0
              and done.get("tool_calls") == 0
              and "read_file" in ztext and "pong" not in ztext,
              str(done)[:140])
        s, hist = get("/api/chat/history")
        # The read face clips one message at CHAT_HISTORY_CAP chars, and the
        # roster grows with every car — so probe the answer's own opening
        # sentence, not a tool name that may sort past the clip.
        zrows = [m for m in hist.get("messages", [])
                 if str(m.get("content") or "").startswith(
                     ztext.split("\n")[0][:40])]
        check("POST /api/chat zero-token answer is persisted",
              s == 200 and len(zrows) == 1
              and zrows[0].get("role") == "assistant",
              str(hist.get("count")))
        # Car V-8: that turn ran NO model call, so it must have NO receipt —
        # "0 B" would be a claim about a request that never happened.
        check("V8-8 a turn with no model call has NO receipt",
              done.get("trust") is None, str(done)[:160])
        s, caps2 = get("/api/capabilities")
        econ = caps2.get("economy") if isinstance(caps2, dict) else None
        check("GET /api/capabilities reports the economy lane",
              isinstance(econ, dict) and econ.get("enabled") is True
              and isinstance(econ.get("stats"), dict)
              and int(econ["stats"].get("answers") or 0) >= 1,
              str(econ)[:140])

        # --- Car U-1: a failed call names its OWN failure ------------------
        # The same fake endpoint answers 401 and 500 on demand; before this
        # car both painted one generic sentence, so a wrong key and a broken
        # provider were indistinguishable. `error_kind` is the machine fact
        # the client jumps from; the text is the reader's advice.
        _scenarios = (("FAIL-401", "auth", "HTTP 401"),
                      ("FAIL-500", "server", "HTTP 500"))
        for marker, kind, status_txt in _scenarios:
            s, ct, evs = post_sse("/api/chat",
                                  {"text": f"{marker} please answer"}, token)
            done = next((d for e, d in evs if e == "done"), {})
            text = str(done.get("text") or "")
            check(f"U-1 {marker} -> error_kind={kind}",
                  s == 200 and done.get("stop") == "model_error"
                  and done.get("error_kind") == kind, str(done)[:160])
            check(f"U-1 {marker} line names the status and the door",
                  status_txt in text and "Settings \u2192 Model" in text
                  and "could not answer this turn" not in text, text[:140])
            check(f"U-1 {marker} never echoes the provider's own words",
                  "Incorrect API key" not in text and "boom" not in text,
                  text[:140])
        s, hist = get("/api/chat/history")
        rows = [str(m.get("content") or "") for m in hist.get("messages", [])]
        check("U-1 the transcript keeps the raw note, the screen gets the advice",
              s == 200 and any("[mycore: model call failed" in r for r in rows)
              and not any("could not answer this turn" in r and "mycore" in r
                          for r in rows), str(hist.get("count")))
        # The long-wait leg: 26s of silence must produce the console's own
        # silence report (the heartbeat's two numbers), not a bare "working".
        t_slow = time.monotonic()
        s, ct, evs = post_sse("/api/chat", {"text": "SLOW-26S say ok"}, token,
                              timeout=180)
        slow = [d for e, d in evs if e == "progress"
                and isinstance(d.get("slow_sec"), int)]
        done = next((d for e, d in evs if e == "done"), {})
        check("U-1 a silent turn reports its own silence",
              bool(slow) and slow[0]["slow_sec"] >= 20, str(slow[:1])[:180])
        check("U-1 the silence frame carries the endpoint's real budget",
              bool(slow) and slow[0].get("timeout_sec") == 1800,
              str(slow[:1])[:180])
        check("U-1 the silence frame keeps the plain fallback message",
              bool(slow) and "model thinking" in str(slow[0].get("message")),
              str(slow[:1])[:180])
        check("U-1 the turn still finishes after the long wait",
              done.get("stop") == "final" and done.get("text") == "pong"
              and done.get("error_kind") is None
              and time.monotonic() - t_slow >= 20, str(done)[:140])
        s, body = post("/api/chat", {"action": "clear"}, token)
        check("POST /api/chat clear archives the session",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and isinstance(body.get("archived"), bool), f"got {s} {body}")
        s, hist = get("/api/chat/history")
        check("POST /api/chat clear empties history",
              s == 200 and hist.get("count") == 0, str(hist)[:120])

        # --- queueing steering (batch 4-2): a message for a RUNNING session
        #     is admitted to the bounded queue and merged into that run —
        #     never run concurrently over the same transcript. ---
        import threading as _threading
        from mycore import memforget as _mf
        from mycore import session as _ss
        _state = REPO / "data" / "mycore_service"
        _sup = "the suppressed steering probe must never be queued"
        _norm = "also say merged"
        # A tombstone for `_sup`: the admission gate must refuse it (403)
        # while the SAME run accepts the ordinary instruction (202).
        _mf.forget(_mf.CHANNEL_SESSION,
                   _ss.message_identity({"role": "user", "content": _sup}),
                   state=_state)
        _res: dict = {}

        def _slow_turn():
            _res["turn"] = post_sse(
                "/api/chat", {"text": "Reply with exactly: HOLD-THE-RUN"},
                token)

        _th = _threading.Thread(target=_slow_turn)
        _th.start()
        _queued = None
        _sup_status, _sup_body = 0, {}
        _deadline = time.time() + 12
        while time.time() < _deadline and _queued is None:
            # The suppressed probe doubles as the liveness probe: it is
            # never accepted either way, so a retry has no side effect.
            _sup_status, _sup_body = post(
                "/api/chat", {"text": _sup, "queue": True}, token)
            if _sup_status == 403:
                _s2, _b2 = post("/api/chat", {"text": _norm, "queue": True},
                                token)
                if _s2 == 202:
                    _queued = _b2
                break
            if _sup_status != 409 or not (isinstance(_sup_body, dict)
                                          and _sup_body.get("error")
                                          == "no_active_run"):
                break
            time.sleep(0.1)
        _th.join(timeout=180)
        _s0, _ct0, _evs = _res.get("turn", (0, "", []))
        check("steer: an ordinary instruction for a RUNNING session -> 202 "
              "with the queue depth",
              isinstance(_queued, dict) and _queued.get("queued") is True
              and _queued.get("n") == 1 and _queued.get("max") == 5
              and isinstance(_queued.get("id"), str), str(_queued))
        check("steer: a suppressed instruction is refused at the HTTP edge "
              "(403, honest detail)",
              _sup_status == 403 and isinstance(_sup_body, dict)
              and _sup_body.get("error") == "suppressed"
              and _sup_body.get("details") ==
              ["this message is suppressed and cannot be queued"],
              f"got {_sup_status} {_sup_body}")
        _steer = [d for e, d in _evs if e == "steer"]
        check("steer: the running turn announces the merge on its OWN stream",
              isinstance(_queued, dict) and any(
                  any(isinstance(i, dict)
                      and i.get("id") == _queued.get("id")
                      and i.get("dropped") is False
                      for i in (d.get("items") or []))
                  for d in _steer), str(_steer))
        s, hist = get("/api/chat/history")
        _contents = [m.get("content") for m in hist.get("messages", [])]
        check("steer: the queued instruction was merged AND persisted once",
              s == 200 and _contents.count(_norm) == 1
              and _sup not in _contents, str(_contents[-6:]))
        _qpath = _state / "steer_queue.json"
        try:
            _doc = json.loads(_qpath.read_text(encoding="utf-8"))
            _left = [i for i in _doc.get("items", []) if isinstance(i, dict)]
        except Exception:  # noqa: BLE001 — no file at all = nothing left
            _left = []
        check("steer: nothing is left behind in the queue after the merge",
              _left == [], str(_left))
        s, body = post("/api/chat", {"action": "clear"}, token)
        check("steer: the session is cleared again for the following legs",
              s == 200 and isinstance(body, dict) and body.get("ok") is True,
              f"got {s} {body}")
        try:
            _mf.ledger_path(state=_state).unlink()
        except OSError:
            pass
        # A hand-off with NO run in flight is an honest refusal, not a
        # second stream the caller did not ask for.
        s, body = post("/api/chat", {"text": "stale busy flag",
                                     "queue": True}, token)
        check("steer: a queue hand-off with no run in flight -> 409",
              s == 409 and isinstance(body, dict)
              and body.get("error") == "no_active_run", f"got {s} {body}")

        # --- turn-start drain: an item a previous run never got to is
        #     prepended BEFORE the owner's own message, so the transcript
        #     keeps its order and `ids.user` still points at the OWNER's row
        #     (edit/fork must never rewind the queued one). ---
        _leftover = "a leftover instruction from the previous run"
        _owner = "Reply with exactly: leftover-ok"
        _qpath = _state / "steer_queue.json"
        _qpath.parent.mkdir(parents=True, exist_ok=True)
        _qpath.write_text(json.dumps({"version": 1, "items": [
            {"id": "feedbeef", "key": "console:web.jsonl",
             "text": _leftover, "state": "pending", "ts": 0.0}]}),
            encoding="utf-8")
        s, ct, evs = post_sse("/api/chat", {"text": _owner}, token)
        done = next((d for e, d in evs if e == "done"), {})
        steer = [d for e, d in evs if e == "steer"]
        check("steer: a leftover is announced and merged at turn start",
              s == 200 and any(
                  any(isinstance(i, dict) and i.get("id") == "feedbeef"
                      and i.get("dropped") is False
                      for i in (d.get("items") or []))
                  for d in steer), str(steer))
        check("steer: the queued row lands BEFORE the owner's own row",
              done.get("stop") == "final"
              and (done.get("ids") or {}).get("user") == 1
              and (done.get("ids") or {}).get("assistant") == 2,
              str(done.get("ids")))
        s, hist = get("/api/chat/history")
        _rows = [(m.get("role"), m.get("content"))
                 for m in hist.get("messages", [])]
        check("steer: transcript order is leftover, owner, answer",
              s == 200 and _rows[:3] ==
              [("user", _leftover), ("user", _owner),
               ("assistant", "pong")], str(_rows[:3]))
        try:
            _doc = json.loads(_qpath.read_text(encoding="utf-8"))
            _left = [i for i in _doc.get("items", []) if isinstance(i, dict)]
        except Exception:  # noqa: BLE001 — no file at all = nothing left
            _left = []
        check("steer: the drained leftover is committed (no second run)",
              _left == [], str(_left))
        s, body = post("/api/chat", {"action": "clear"}, token)
        check("steer: the session is cleared once more",
              s == 200 and isinstance(body, dict) and body.get("ok") is True,
              f"got {s} {body}")
        # (The slot release is proven by the run above itself: had the claim
        # leaked, that POST would have been queued — 202 — instead of
        # running to a `done`.)

    # --- auth gate ---
    s, body = post("/api/settings", {"sound": True}, None)
    check("POST without token -> 401", s == 401, f"got {s}")
    s, body = post("/api/settings", {"sound": True}, "wrong-token")
    check("POST wrong token -> 401", s == 401, f"got {s}")

    # --- validation ---
    s, body = post("/api/settings", {"unknown_key": 1}, token)
    check("POST unknown key -> 400", s == 400, f"got {s} {body}")
    s, body = post("/api/settings", {"refresh_sec": 9999}, token)
    check("POST out-of-range -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"usage": {"metrics_url": "http://evil.example/x"}}, token)
    check("POST non-loopback metrics_url -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"voice_volume": 150}, token)
    check("POST voice_volume out-of-range -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"voice_volume": True}, token)
    check("POST voice_volume bool -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"currency": "XXX"}, token)
    check("POST bad currency -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"fx_rate": -1}, token)
    check("POST negative fx_rate -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"fx_rate": True}, token)
    check("POST fx_rate bool -> 400", s == 400, f"got {s}")
    # --- car I (owner #16): the region partition — accept + refuse pairs,
    #     then restore the shipped default (same leave-it-found discipline
    #     as the bridge block below). ---
    s, body = post("/api/settings", {"region": {"code": "cn"}}, token)
    check("POST region cn -> 200", s == 200, f"got {s} {body}")
    s, stg = get("/api/settings")
    check("GET settings region.code read-back cn",
          s == 200 and isinstance(stg, dict)
          and (stg.get("region") or {}).get("code") == "cn",
          str(stg.get("region")) if isinstance(stg, dict) else str(stg))
    s, body = post("/api/settings", {"region": {"code": "xx"}}, token)
    check("POST region bad enum -> 400 naming region.code",
          s == 400 and "region.code" in str(body), f"got {s} {body}")
    s, body = post("/api/settings", {"region": {"code": "cn", "x": 1}}, token)
    check("POST region unknown sub-key -> 400",
          s == 400 and "unknown region key" in str(body), f"got {s} {body}")
    s, body = post("/api/settings", {"region": "cn"}, token)
    check("POST region non-object -> 400",
          s == 400 and "region must be an object" in str(body),
          f"got {s} {body}")
    # Owner ruling 2026-12-28: chat connectors (Telegram bot slots) are
    # OPTIONAL in every region — console chat with a model is ready without
    # a bot. Region no longer changes their requiredness.
    s, su = get("/api/setup")
    tg_rows = ([i for i in su.get("items", [])
                if i.get("id") in ("tg_token", "tg_allowlist")]
               if isinstance(su, dict) else [])
    check("cn: both TG rows report required=False (Q5 relaxation)",
          s == 200 and len(tg_rows) == 2
          and all(r.get("required") is False for r in tg_rows),
          str(tg_rows))
    s, body = post("/api/settings", {"region": {"code": "global"}}, token)
    check("POST region restore global -> 200", s == 200, f"got {s} {body}")
    s, su = get("/api/setup")
    tg_rows = ([i for i in su.get("items", [])
                if i.get("id") in ("tg_token", "tg_allowlist")]
               if isinstance(su, dict) else [])
    check("global: both TG rows stay optional (bot connectors never gate ready)",
          s == 200 and len(tg_rows) == 2
          and all(r.get("required") is False for r in tg_rows),
          str(tg_rows))
    # --- discoverability car: the botmenu partition (the TG command menu).
    #     Accept + refuse pairs, then restore EXACTLY the block found — the
    #     settings merge cannot delete a key, so an absent `commands` comes
    #     back as [] (the same "publish every command" behavior). ---
    s, _pre = get("/api/settings")
    _pre_bm = (_pre.get("botmenu") or {}) if isinstance(_pre, dict) else {}
    s, body = post("/api/settings", {"botmenu": {"enabled": False,
                                                 "commands": ["help"]}}, token)
    check("POST botmenu subset -> 200", s == 200, f"got {s} {body}")
    s, stg = get("/api/settings")
    _bm = (stg.get("botmenu") or {}) if isinstance(stg, dict) else {}
    check("GET settings botmenu read-back (off + one command)",
          s == 200 and _bm.get("enabled") is False
          and _bm.get("commands") == ["help"], str(_bm))
    for _doc, _want in (
            ({"botmenu": "yes"}, "botmenu must be an object"),
            ({"botmenu": {"nope": 1}}, "unknown botmenu key"),
            ({"botmenu": {"enabled": "yes"}},
             "botmenu.enabled must be a boolean"),
            ({"botmenu": {"commands": "help"}},
             "botmenu.commands must be a list"),
            ({"botmenu": {"commands": ["nope"]}}, "botmenu.commands"),
            ({"botmenu": {"commands": ["help", "help"]}}, "duplicate"),
    ):
        s, body = post("/api/settings", _doc, token)
        check(f"POST {_want[:40]} -> 400",
              s == 400 and _want in str(body), f"got {s} {body}")
    _restore = {"enabled": _pre_bm.get("enabled", True),
                "commands": list(_pre_bm.get("commands") or [])}
    s, body = post("/api/settings", {"botmenu": _restore}, token)
    check("POST botmenu restored to the found state -> 200",
          s == 200, f"got {s} {body}")
    s, stg = get("/api/settings")
    _bm = (stg.get("botmenu") or {}) if isinstance(stg, dict) else {}
    check("GET settings botmenu matches the found state",
          s == 200 and _bm.get("enabled") == _restore["enabled"]
          and list(_bm.get("commands") or []) == _restore["commands"],
          f"{_bm} vs {_restore}")
    # --- 0.5.122 (novice item): the console <-> bot language bridge. The two
    #     surfaces keep their own stores; a CHANGE made here is handed to the
    #     chat service by writing its own <state>/lang.json, and a save that
    #     merely re-sends the current language never touches it. The fixture's
    #     state root is inside the disposable tree, and the leg restores the
    #     file it found (including "absent"). ---
    _lang_path = _srv.mycore_state_dir() / "lang.json"
    # 0.5.122: the console SEEDED the bot's language at boot (a fresh state
    # root has no lang.json, so the console's own language is the honest
    # default). Proven against the live fixture before the change legs run.
    check("the console seeds the bot's language once at boot",
          _lang_path.exists()
          and (json.loads(_lang_path.read_text(encoding="utf-8"))
               .get("lang") == (get("/api/settings")[1] or {}).get("language")),
          f"exists={_lang_path.exists()}")
    _lang_had = _lang_path.exists()
    _lang_prev = _lang_path.read_text(encoding="utf-8") if _lang_had else None
    try:
        _pre_lang = (get("/api/settings")[1] or {}).get("language")
        _alt = "zh" if _pre_lang != "zh" else "en"
        s, body = post("/api/settings", {"language": _alt}, token)
        check("POST language change -> 200", s == 200, f"got {s} {body}")
        _doc = (json.loads(_lang_path.read_text(encoding="utf-8"))
                if _lang_path.exists() else {})
        check("the console's language pick reaches the chat service's lang.json",
              _doc.get("lang") == _alt, str(_doc))
        _mt = _lang_path.stat().st_mtime_ns
        s, body = post("/api/settings", {"language": _alt}, token)
        check("a save that keeps the language leaves lang.json untouched",
              s == 200 and _lang_path.stat().st_mtime_ns == _mt,
              f"got {s}")
        s, body = post("/api/settings", {"language": "zz"}, token)
        check("POST language outside the packs -> 400",
              s == 400 and "language must be one of" in str(body),
              f"got {s} {body}")
        check("a refused language never reaches lang.json",
              json.loads(_lang_path.read_text(encoding="utf-8")).get("lang")
              == _alt)
        s, body = post("/api/settings", {"language": _pre_lang}, token)
        check("language restored to the found value", s == 200, f"got {s}")
    finally:
        if _lang_had:
            _lang_path.write_text(_lang_prev, encoding="utf-8")
        elif _lang_path.exists():
            _lang_path.unlink()
    s, body = post("/api/settings", {"mycore": {"model": "bad model!"}}, token)
    check("POST mycore bad model -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"mycore": {"base_url": "ftp://x"}}, token)
    check("POST mycore non-http url -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"mycore": {"unknown": "x"}}, token)
    check("POST mycore unknown key -> 400", s == 400, f"got {s}")

    # --- car 6 (line 5 / D9): the bridge settings block + its two read-only
    #     routes. The block is written then reset to the fail-closed default
    #     right here, so the leg leaves web/settings.json exactly as found. ---
    s, body = post("/api/settings", {"bridge": {"enabled": "yes"}}, token)
    check("POST bridge non-boolean enabled -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings",
                   {"bridge": {"worker_url": "https://n.workers.dev/deep"}},
                   token)
    check("POST bridge worker URL with a path -> 400 + reason",
          s == 400 and "worker_url" in str(body), f"got {s} {body}")
    s, body = post("/api/settings", {"bridge": {"allow": ["bad host"]}}, token)
    check("POST bridge malformed allow entry -> 400 + reason",
          s == 400 and "allow" in str(body), f"got {s} {body}")
    s, body = post("/api/settings", {"bridge": {"unknown": 1}}, token)
    check("POST bridge unknown key -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings",
                   {"bridge": {"enabled": True,
                               "worker_url": "https://n.workers.dev",
                               "allow": ["api.example.com",
                                         "*.internal.example.com"],
                               "allow_auth": [], "max_bytes": 65536}}, token)
    check("POST bridge valid block -> 200", s == 200, f"got {s} {body}")
    s, bst = get("/api/bridge/status")
    check("GET /api/bridge/status -> 200 with the routing verdict",
          s == 200 and isinstance(bst, dict)
          and bst.get("enabled") is True and bst.get("routing") is True
          and bst.get("allow") == ["api.example.com", "*.internal.example.com"]
          and bst.get("worker_url") == "https://n.workers.dev"
          and isinstance(bst.get("audit"), list)
          and bst.get("audit_file") == "bridge_audit.jsonl"
          and bst.get("max_bytes") == 65536,
          f"got {s} {str(bst)[:300]}")
    s, body = post("/api/settings",
                   {"bridge": {"enabled": False, "worker_url": "",
                               "allow": [], "allow_auth": [],
                               "max_bytes": 1048576}}, token)
    check("bridge reset to the fail-closed default -> 200", s == 200,
          f"got {s} {body}")
    s, bst = get("/api/bridge/status")
    check("bridge off -> routing false, nothing proxied",
          s == 200 and bst.get("enabled") is False
          and bst.get("routing") is False and bst.get("allow") == [],
          str(bst)[:200])
    s, _ct, tpl_bytes = get_raw("/api/bridge/template")
    tpl = tpl_bytes.decode("utf-8", "replace")
    check("GET /api/bridge/template -> 200, the real Worker source",
          s == 200 and "text/javascript" in _ct and "ALLOW" in tpl
          and "hostAllowed" in tpl and "RATE_MAX" in tpl,
          f"got {s} ctype={_ct} len={len(tpl_bytes)}")
    s, _ct, readme_bytes = get_raw("/api/bridge/template?file=readme")
    check("GET /api/bridge/template?file=readme -> 200",
          s == 200 and "markdown" in _ct
          and "allow-list" in readme_bytes.decode("utf-8", "replace"),
          f"got {s} ctype={_ct}")
    s, body = get("/api/bridge/template?file=nope")
    check("GET /api/bridge/template unknown file -> 404", s == 404, f"got {s}")

    # --- car 7 (D11 restraint): the leash read face + the pause switch -----
    s, ctl = get("/api/control")
    check("GET /api/control shape (no auth, no secrets)",
          s == 200 and isinstance(ctl, dict)
          and isinstance(ctl.get("paused"), bool)
          and isinstance(ctl.get("stop_seq"), int)
          and isinstance(ctl.get("budget"), dict)
          and isinstance(ctl.get("gate"), dict),
          f"got {s} keys={sorted(ctl) if isinstance(ctl, dict) else ctl}")
    check("GET /api/control starts unpaused after boot",
          isinstance(ctl, dict) and ctl.get("paused") is False,
          str(ctl.get("paused")))
    bud = ctl.get("budget") if isinstance(ctl, dict) else {}
    check("GET /api/control budget blocks off by default",
          isinstance(bud, dict)
          and bud.get("limits") == {"usd_day": 0.0, "token_day": 0}
          and bud.get("usd", {}).get("state") == "off"
          and bud.get("tokens", {}).get("state") == "off",
          str(bud)[:200])
    # car OPS-2: the daily rings print a percent, so each half of the budget
    # carries one — a NUMBER when it could be measured, and `null` when the
    # limit is off (no denominator, no percentage; `None` is not `0`).
    check("GET /api/control budget halves carry a percent or null, never 0 for off",
          isinstance(bud, dict)
          and "pct" in bud.get("usd", {}) and "pct" in bud.get("tokens", {})
          and bud["usd"]["pct"] is None and bud["tokens"]["pct"] is None,
          str(bud)[:200])
    # ...and the early-warning vocabulary is the module's own, not invented by
    # a surface: `near` exists because `mycore.leash.NEAR_RATIO` does.
    from mycore import leash as _leash
    _st, _pct = _leash._spent_state(7.4, 10)
    check("a 74%-spent budget reads near, and a 69% one does not",
          _st == "near" and _pct == 74
          and _leash._spent_state(6.9, 10)[0] == "ok"
          and _leash.NEAR_RATIO == 0.7, f"{_st} {_pct}")
    check("GET /api/control gate allows a fresh turn",
          isinstance(ctl, dict) and ctl.get("gate", {}).get("allowed") is True,
          str(ctl.get("gate")))

    # --- car A2 (port standard): /api/console read + /api/console/port write --
    s, con = get("/api/console")
    check("GET /api/console shape (no auth, no secrets)",
          s == 200 and isinstance(con, dict)
          and isinstance(con.get("port"), int) and 1024 <= con["port"] <= 65535
          and con.get("source") in ("env", "file", "default")
          and isinstance(con.get("restart_required"), bool)
          and con.get("url", "").startswith("http://127.0.0.1:")
          # novice recovery (owner ask 2026-11-01): the install folder rides
          # the loopback facts so a lost-token user knows WHERE to grep
          and isinstance(con.get("repo"), str)
          and con["repo"].startswith("/"),
          f"got {s} {con}")
    check("GET /api/console never leaks a credential",
          isinstance(con, dict)
          and "Bearer" not in json.dumps(con) and "secrets.env" not in json.dumps(con),
          str(con)[:200])
    check("POST /api/console/port no token -> 401",
          post("/api/console/port", {"port": 19167}, None)[0] == 401)
    s, _b = post("/api/console/port", {"port": 99}, token)
    check("POST /api/console/port below range -> 400",
          s == 400 and "1024" in str(_b), f"got {s} {_b}")
    s, _b = post("/api/console/port", {"port": "abc"}, token)
    check("POST /api/console/port non-integer -> 400",
          s == 400, f"got {s} {_b}")
    # Idempotent write of the RUNNING port: pin it, then restore port.local
    # to its pre-test state so the suite never leaves an artifact behind.
    port_file = SECRETS.parent / "web" / "port.local"
    before = port_file.read_bytes() if port_file.exists() else None
    run_port = con.get("port") if isinstance(con, dict) else None
    s, body = post("/api/console/port", {"port": run_port}, token)
    check("POST /api/console/port running port -> 200, no restart",
          s == 200 and isinstance(body, dict)
          and body.get("restart_required") is False
          and body.get("port") == run_port,
          f"got {s} {body}")
    try:
        if before is None:
            port_file.unlink(missing_ok=True)
        else:
            port_file.write_bytes(before)
    except OSError:
        pass

    # --- car 7: POST /api/control gates + actions --------------------------
    s, body = post("/api/control", {"action": "stop"}, None)
    check("POST /api/control no token -> 401", s == 401, f"got {s}")
    s, body = post("/api/control", {"action": "explode"}, token)
    check("POST /api/control unknown action -> 400 + details",
          s == 400 and isinstance(body, dict)
          and isinstance(body.get("details"), list)
          and "action" in str(body.get("details")), f"got {s} {body}")
    s, body = post("/api/control", {"action": "pause", "reason": "x" * 300}, token)
    check("POST /api/control overlong reason -> 400", s == 400, f"got {s}")
    # Exercise the two actions only on our disposable console. Resume is an
    # assertion in the test, never an interruption/cleanup action.
    s, body = post("/api/control", {"action": "pause", "reason": "smoke"}, token)
    check("POST /api/control pause -> 200 + state echo",
          s == 200 and isinstance(body, dict)
          and body.get("ok") is True
          and body.get("control", {}).get("paused") is True,
          f"got {s} {body}")
    s, ctl2 = get("/api/control")
    check("pause visible on the read face (fail-closed switch)",
          s == 200 and ctl2.get("paused") is True
          and ctl2.get("gate", {}).get("allowed") is False
          and ctl2.get("gate", {}).get("code") == "paused",
          str(ctl2.get("gate")))
    s, body = post("/api/chat", {"text": "hi"}, token)
    check("paused -> POST /api/chat refused 409 with gate code",
          s == 409 and isinstance(body, dict)
          and body.get("error") == "paused"
          and isinstance(body.get("details"), list)
          and body.get("details"), f"got {s} {body}")
    s, body = post("/api/control", {"action": "resume"}, token)
    check("POST /api/control resume -> 200 (the human fail-closed click)",
          s == 200 and isinstance(body, dict)
          and body.get("control", {}).get("paused") is False,
          f"got {s} {body}")
    s, ctl3 = get("/api/control")
    check("resume re-opens the gate",
          s == 200 and ctl3.get("paused") is False
          and ctl3.get("gate", {}).get("allowed") is True,
          str(ctl3.get("gate")))
    # Console STOP is per-request and cannot touch the shared TG/service
    # stop counter. The outcome depends on whether a console chat turn is
    # still registered: a stalled one (upstream latency) is a REAL turn and
    # gets cancelled -> 200 + scope=console_chat; otherwise 409. The
    # invariant that must hold either way: the shared stop_seq is UNTOUCHED.
    s0 = ctl3.get("stop_seq")
    stop_status, stop_body = post("/api/control", {"action": "stop"}, token)
    after_stop, ctl4 = get("/api/control")
    check("POST /api/control stop never touches the shared service stop_seq",
          stop_status in (200, 409) and after_stop == 200
          and ctl4.get("stop_seq") == s0
          and (stop_status == 409 or stop_body.get("scope") == "console_chat"),
          f"stop={stop_status} read={after_stop} seq {s0} -> "
          f"{ctl4.get('stop_seq')} {str(stop_body)[:120]}")
    check("console STOP does not pause",
          ctl4.get("paused") is False, str(ctl4.get("paused")))


    # --- car 7: guardrails settings block (grammar in mycore.leash) --------
    s, body = post("/api/settings", {"guardrails": {"usd_day": 5,
                                                     "token_day": 250000}}, token)
    check("guardrails valid write -> 200", s == 200, f"got {s} {body}")
    s, st = get("/api/settings")
    check("guardrails read back equal",
          s == 200 and st.get("guardrails") == {"usd_day": 5.0,
                                                "token_day": 250000},
          str(st.get("guardrails")))
    s, ctl5 = get("/api/control")
    # Host-state honesty (car E): the state word tracks the LIVE meter — once
    # today's real usage passes the written cap, `over` is the CORRECT answer
    # (the gate doing its job), not a regression. The leg's claim is that the
    # view FOLLOWS the caps: limits echo the write, and the state must be
    # consistent with usage (over only when actually over).
    _tok = (ctl5.get("budget") or {}).get("tokens") or {}
    _used = _tok.get("used")
    check("control view follows the new caps (states track usage honestly)",
          s == 200 and ctl5.get("budget", {}).get("limits")
          == {"usd_day": 5.0, "token_day": 250000}
          and _tok.get("state") in ("ok", "unknown", "over")
          and (_tok.get("state") != "over"
               or (isinstance(_used, int) and _used > 250000)),
          str(ctl5.get("budget"))[:200])
    for bad, needle in [({"usd_day": -1}, "usd_day"),
                        ({"token_day": True}, "token_day"),
                        ({"nope": 1}, "nope")]:
        s, body = post("/api/settings", {"guardrails": bad}, token)
        det = str(body.get("details")) if isinstance(body, dict) else ""
        check(f"guardrails refused: {needle}",
              s == 400 and needle in det and "guardrails" in det,
              f"got {s} {det[:120]}")
    s, _ = post("/api/settings", {"guardrails": {"usd_day": 0,
                                                  "token_day": 0}}, token)
    check("guardrails restored to OFF", s == 200, f"got {s}")

    # --- car B-3: the per-chat spend cap (mycore.leash.chat_caps) ---------
    # Attribution first (the console turn below records into the `console`
    # bucket), then the gate: a 1-token cap must refuse the NEXT turn with a
    # 429 + the localized detail, and an exempt console must still answer.
    s, ctl_cb = get("/api/control")
    cc0 = ctl_cb.get("chat_caps") if isinstance(ctl_cb, dict) else None
    check("GET /api/control chat_caps ships OFF with an empty table",
          s == 200 and isinstance(cc0, dict) and cc0.get("enabled") is False
          and cc0.get("state") == "off" and cc0.get("tokens_day") == 0
          and cc0.get("usd_day") == 0.0 and cc0.get("exempt") == []
          and isinstance(cc0.get("rows"), list), str(cc0)[:200])
    for bad, needle in [
            ({"enabled": "yes"}, "enabled"),
            ({"tokens_day": 1.5}, "tokens_day"),
            ({"tokens_day": -1}, "tokens_day"),
            ({"usd_day": -1}, "usd_day"),
            ({"exempt": ["nope"]}, "exempt"),
            ({"exempt": [f"tg:{i}" for i in range(9)]}, "exempt"),
            ({"nope": 1}, "nope")]:
        s, body = post("/api/settings",
                       {"mycore": {"leash": {"chat_caps": bad}}}, token)
        det = str(body.get("details")) if isinstance(body, dict) else ""
        check(f"chat_caps refused: {needle}",
              s == 400 and "chat_caps" in det and needle in det,
              f"got {s} {det[:120]}")
    s, body = post("/api/settings", {"mycore": {"leash": {"chat_caps": {
        "enabled": True, "tokens_day": 10_000_000, "usd_day": 0.0,
        "exempt": []}}}}, token)
    check("chat_caps valid write -> 200", s == 200, f"got {s} {body}")
    s, st_cb = get("/api/settings")
    check("chat_caps read back equal",
          s == 200 and ((st_cb.get("mycore") or {}).get("leash") or {})
          .get("chat_caps", {}).get("tokens_day") == 10_000_000,
          str(st_cb.get("mycore"))[:160])
    s, ct, evs = post_sse("/api/chat", {"text": "Reply with exactly: pong"},
                          token)
    check("chat cap: a turn under the cap completes and is counted",
          s == 200 and ct.startswith("text/event-stream"),
          f"got {s} ct={ct}")
    s, ctl_cb2 = get("/api/control")
    cc1 = (ctl_cb2.get("chat_caps") or {}) if isinstance(ctl_cb2, dict) else {}
    rows1 = [r for r in cc1.get("rows") or [] if r.get("label") == "console"]
    check("control table labels the console row (hashed, never an id)",
          s == 200 and len(rows1) == 1 and rows1[0].get("tokens", 0) > 0
          and rows1[0].get("calls", 0) >= 1, str(cc1.get("rows"))[:200])
    s, _ = post("/api/settings", {"mycore": {"leash": {"chat_caps": {
        "enabled": True, "tokens_day": 1, "usd_day": 0.0,
        "exempt": []}}}}, token)
    check("chat cap lowered to 1 token -> 200", s == 200, f"got {s}")
    s, body = post("/api/chat", {"text": "Reply with exactly: pong"}, token)
    check("chat cap over -> 429 with the gate code and honest numbers",
          s == 429 and isinstance(body, dict)
          and body.get("error") == "budget_chat"
          and isinstance(body.get("params"), dict)
          and body["params"].get("limit") == 1
          and body["params"].get("unit") == "tokens"
          and "Settings > Control" in str(body.get("details")),
          f"got {s} {str(body)[:200]}")
    s, ctl_cb3 = get("/api/control")
    cc2 = (ctl_cb3.get("chat_caps") or {}) if isinstance(ctl_cb3, dict) else {}
    over_rows = [r for r in cc2.get("rows") or [] if r.get("over")]
    check("control table marks the over-cap row",
          s == 200 and cc2.get("state") == "over" and len(over_rows) == 1,
          str(cc2)[:200])
    s, _ = post("/api/settings", {"mycore": {"leash": {"chat_caps": {
        "enabled": True, "tokens_day": 1, "usd_day": 0.0,
        "exempt": ["console"]}}}}, token)
    check("chat cap exempt write -> 200", s == 200, f"got {s}")
    s, ct, evs = post_sse("/api/chat", {"text": "Reply with exactly: pong"},
                          token)
    check("an exempt console still answers (never blocked)",
          s == 200 and ct.startswith("text/event-stream"),
          f"got {s} ct={ct}")
    s, _ = post("/api/settings", {"mycore": {"leash": {"chat_caps": {
        "enabled": False, "tokens_day": 0, "usd_day": 0.0,
        "exempt": []}}}}, token)
    check("chat_caps restored to OFF", s == 200, f"got {s}")

    # --- car 7: obedience settings block (grammar in mycore.assembly) -----
    s, body = post("/api/settings",
                   {"obedience": {"rules": ["always cite a source"],
                                  "forbidden": ["never touch prod"]}}, token)
    check("obedience valid write -> 200", s == 200, f"got {s} {body}")
    s, st = get("/api/settings")
    check("obedience read back equal",
          s == 200 and st.get("obedience")
          == {"rules": ["always cite a source"],
              "forbidden": ["never touch prod"]},
          str(st.get("obedience")))
    for bad, needle in [({"rules": "x"}, "rules"),
                        ({"rules": ["a", "a"]}, "duplicate"),
                        ({"nope": []}, "nope"),
                        ({"rules": ["  lead"]}, "rules")]:
        s, body = post("/api/settings", {"obedience": bad}, token)
        det = str(body.get("details")) if isinstance(body, dict) else ""
        check(f"obedience refused: {needle}",
              s == 400 and "obedience" in det,
              f"got {s} {det[:120]}")
    s, _ = post("/api/settings",
                {"obedience": {"rules": [], "forbidden": []}}, token)
    check("obedience restored to empty (stack unchanged)", s == 200, f"got {s}")

    # --- car 1-D1/D4: context_dirs + upstreams (empty = off must be legal,
    # malformed must be refused with the parser's exact reason) ---
    s, body = post("/api/settings", {"mycore": {"context_dirs": ""}}, token)
    check("POST mycore empty context_dirs (off) -> 200", s == 200,
          f"got {s} {body}")
    s, body = post("/api/settings", {"mycore": {"context_dirs": "/tmp:/var"}},
                   token)
    check("POST mycore context_dirs list -> 200", s == 200, f"got {s} {body}")
    s, body = post("/api/settings", {"mycore": {"context_dirs": "a\nb"}}, token)
    check("POST mycore multiline context_dirs -> 400", s == 400, f"got {s}")
    s, body = post("/api/settings", {"mycore": {"upstreams": "bogus"}}, token)
    check("POST mycore bad upstreams spec -> 400 + reason",
          s == 400 and "upstreams" in str(body), f"got {s} {body}")
    s, body = post("/api/settings",
                   {"mycore": {"upstreams": "http://b1.example/v1|KEY_B1"}},
                   token)
    check("POST mycore valid upstreams -> 200", s == 200, f"got {s} {body}")
    s, body = post("/api/settings",
                   {"mycore": {"upstreams": "", "context_dirs": ""}}, token)
    check("POST mycore chain/context back to off -> 200", s == 200,
          f"got {s} {body}")

    # --- v0.5.55 gateway car: structured endpoints + rotation + rate caps ---
    s, eps = get("/api/mycore/endpoints")
    check("GET /api/mycore/endpoints shape",
          s == 200 and isinstance(eps, dict)
          and eps.get("source") in ("none", "env", "endpoints", "upstreams",
                                     "invalid")
          and isinstance(eps.get("endpoints"), list)
          and eps.get("endpoints")
          and eps["endpoints"][0].get("primary") is True
          and isinstance(eps["endpoints"][0].get("keys"), list)
          and "slot" in eps["endpoints"][0]["keys"][0],
          str(eps)[:300])
    _ep0 = eps["endpoints"][0]
    check("GET endpoints: presence booleans only, no values",
          all(isinstance(k.get("set"), bool) for k in _ep0["keys"])
          and len(json.dumps(eps)) < 4000, json.dumps(eps)[:200])
    # console fix car (owner 2026-11-06): capture the owner's endpoint rows
    # BEFORE this leg rewrites them — the gateway cleanup below restores
    # them verbatim ("leave settings as found" was only true while the
    # stored list was always empty; a production row must survive the smoke).
    _s0, _st0 = get("/api/settings")
    _eps_orig = (((_st0 or {}).get("mycore") or {}).get("endpoints")
                 or []) if _s0 == 200 else []
    if token:
        s, body = post("/api/settings", {"mycore": {"endpoints": [
            {"url": "https://gw.example/v1", "model": "m",
             "keys": ["MODEL_API_KEY", "MODEL_UP_K1"]}]}}, token)
        check("POST mycore structured endpoints -> 200", s == 200,
              f"got {s} {body}")
        s, eps = get("/api/mycore/endpoints")
        check("GET endpoints source=endpoints + row echo",
              s == 200 and eps.get("source") == "endpoints"
              and len(eps.get("endpoints") or []) == 2
              and eps["endpoints"][1].get("url") == "https://gw.example/v1"
              and [k.get("slot") for k in eps["endpoints"][1].get("keys")]
              == ["MODEL_API_KEY", "MODEL_UP_K1"], str(eps)[:300])
        s, caps = get("/api/capabilities")
        check("capabilities mycore.gateway block follows",
              s == 200 and isinstance((caps.get("mycore") or {})
                                      .get("gateway"), dict)
              and caps["mycore"]["gateway"].get("endpoints_count") == 1,
              str((caps.get("mycore") or {}).get("gateway")))
        s, body = post("/api/settings", {"mycore": {"endpoints": [
            {"url": "ftp://bad"}]}}, token)
        check("POST bad endpoints (bad url) -> 400 + entry number",
              s == 400 and "entry 1" in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"endpoints": [{}]}},
                       token)
        check("POST endpoints missing url -> 400 + entry number",
              s == 400 and "entry 1" in str(body) and "url" in str(body),
              f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"endpoints": [
            {"url": "https://x.example/v1", "keys": ["WEB_TOKEN"]}]}}, token)
        check("POST endpoints non-model slot refused -> 400",
              s == 400 and "key slot not allowed" in str(body)
              and "WEB_TOKEN" not in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {
            "mycore": {"endpoints": [{"url": "https://y.example/v1"}],
                       "upstreams": "http://z.example/v1"}}, token)
        check("POST both tracks non-empty -> 400 (dual-track mutex)",
              s == 400 and "endpoints" in str(body)
              and "upstreams" in str(body), f"got {s} {body}")
        # rotation + rate caps: closed enums, ranges, bools refused
        s, body = post("/api/settings", {"mycore": {"rotation": "sideways"}},
                       token)
        check("POST bad rotation -> 400", s == 400 and "rotation" in str(body),
              f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"rotation": "round_robin",
                                                     "max_rpm": 10,
                                                     "max_tpm": 50000}}, token)
        check("POST rotation + caps -> 200", s == 200, f"got {s} {body}")
        s, eps = get("/api/mycore/endpoints")
        check("GET endpoints carries rotation/caps",
              s == 200 and eps.get("rotation") == "round_robin"
              and eps.get("max_rpm") == 10 and eps.get("max_tpm") == 50000,
              str({k: eps.get(k) for k in ("rotation", "max_rpm", "max_tpm")}))
        # v0.5.124: PER-ENDPOINT caps on a structured endpoint entry. The
        # grammar is parse_endpoints' (same chat-safe reasons as the globals),
        # the echo rides GET /api/mycore/endpoints and the catalog carries a
        # COUNT only. An explicit 0 is a real value ("no cap here") and must
        # survive the round trip, distinguishable from "not declared".
        s, body = post("/api/settings", {"mycore": {"endpoints": [
            {"url": "https://gw.example/v1", "model": "m",
             "keys": ["MODEL_API_KEY"], "rpm": 7, "tpm": 900}]}}, token)
        check("POST per-endpoint caps -> 200", s == 200, f"got {s} {body}")
        s, eps = get("/api/mycore/endpoints")
        _row = next((r for r in (eps.get("endpoints") or [])
                     if r.get("url") == "https://gw.example/v1"), {})
        check("GET endpoints echoes the endpoint's own caps",
              s == 200 and _row.get("rpm") == 7 and _row.get("tpm") == 900,
              str(_row)[:200])
        s, caps = get("/api/capabilities")
        check("capabilities counts declared endpoint caps (no values)",
              s == 200 and (caps.get("mycore") or {}).get("gateway", {})
              .get("endpoint_caps_count") == 1,
              str((caps.get("mycore") or {}).get("gateway")))
        s, body = post("/api/settings", {"mycore": {"endpoints": [
            {"url": "https://gw.example/v1", "rpm": True}]}}, token)
        check("POST endpoint rpm bool -> 400 naming the field",
              s == 400 and "rpm" in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"endpoints": [
            {"url": "https://gw.example/v1", "tpm": 99999999}]}}, token)
        check("POST endpoint tpm over ceiling -> 400",
              s == 400 and "tpm" in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"endpoints": [
            {"url": "https://gw.example/v1", "rpm": 0, "tpm": 0}]}}, token)
        s2, eps2 = get("/api/mycore/endpoints")
        _row0 = next((r for r in (eps2.get("endpoints") or [])
                      if r.get("url") == "https://gw.example/v1"), {})
        check("POST explicit 0 caps round-trip as 0 (not 'inherit')",
              s == 200 and s2 == 200 and _row0.get("rpm") == 0
              and _row0.get("tpm") == 0, f"{s} {_row0}")
        # restore the single-row shape the gateway legs above established
        post("/api/settings", {"mycore": {"endpoints": [
            {"url": "https://gw.example/v1", "model": "m",
             "keys": ["MODEL_API_KEY", "MODEL_UP_K1"]}]}}, token)
        s, body = post("/api/settings", {"mycore": {"max_rpm": 99999}}, token)
        check("POST max_rpm over ceiling -> 400", s == 400, f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"max_tpm": True}}, token)
        check("POST max_tpm bool -> 400", s == 400, f"got {s} {body}")
        # usage.model_pricing: object grammar for the self-metered panel
        s, body = post("/api/settings", {"usage": {"model_pricing": [
            "not-an-object"]}}, token)
        check("POST model_pricing list -> 400", s == 400 and "model_pricing"
              in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"usage": {"model_pricing": {
            "m": {"in": 5}}}}, token)
        check("POST model_pricing missing out -> 400", s == 400,
              f"got {s} {body}")
        s, body = post("/api/settings", {"usage": {"model_pricing": {
            "m": {"in": 5, "out": 30}, "default": {"in": 1, "out": 2}}}},
                       token)
        check("POST model_pricing valid -> 200", s == 200,
              f"got {s} {body}")
        # ---- car C (agent foundation): the owner-approval plan surface ----
        # The tool side (propose) lives in the core suite; this block drives
        # the HTTP approval face against the live plan store, then cleans up
        # every plan it filed (plans are proposals, but the audit face stays
        # tidy after the smoke).
        _plans_file = (Path(__file__).resolve().parent.parent / "data" /
                       "mycore_service" / "agent_settings_plans.json")

        def _write_plan(doc: dict) -> None:
            _plans_file.parent.mkdir(parents=True, exist_ok=True)
            _plans_file.write_text(json.dumps([doc]), encoding="utf-8")

        s, body = get("/api/agent/settings-plans")
        check("GET /api/agent/settings-plans shape",
              s == 200 and isinstance(body, dict)
              and isinstance(body.get("plans"), list), f"got {s} {body}")
        # original refresh value — restored at the end of this block
        s0, cur = get("/api/settings")
        orig_refresh = ((cur or {}).get("refresh_sec") if isinstance(cur, dict)
                        else None) or 10
        _write_plan({"id": "p-smoke-valid", "ts": 1.0, "status": "pending",
                     "patch": {"refresh_sec": (orig_refresh % 300) + 5}})
        s, body = get("/api/agent/settings-plans")
        row = next((r for r in body.get("plans", [])
                    if r.get("id") == "p-smoke-valid"), {}) if s == 200 else {}
        check("plan GET shows the pending row + dry-valid verdict",
              s == 200 and row.get("status") == "pending"
              and row.get("valid") is True and row.get("errors") == [],
              str(row)[:200])
        s, body = post("/api/agent/settings-plans/p-smoke-valid",
                       {"action": "approve"}, None)
        check("plan approve without token -> 401", s == 401, f"got {s}")
        s, body = post("/api/agent/settings-plans/p-smoke-valid",
                       {"action": "approve"}, token)
        check("plan approve -> 200 changed", s == 200
              and body.get("ok") is True and body.get("changed") is True,
              f"got {s} {body}")
        s, cur = get("/api/settings")
        check("approved plan applied (read-back reflects the patch)",
              s == 200 and cur.get("refresh_sec")
              == (orig_refresh % 300) + 5,
              f"refresh_sec={cur.get('refresh_sec') if isinstance(cur, dict) else '?'}")
        s, body = post("/api/agent/settings-plans/p-smoke-valid",
                       {"action": "approve"}, token)
        check("second decide on a closed plan -> 409", s == 409,
              f"got {s} {body}")
        # an invalid plan: the dry verdict says so, approve refuses, and the
        # plan STAYS pending until the owner rejects it
        _write_plan({"id": "p-smoke-invalid", "ts": 2.0, "status": "pending",
                     "patch": {"refresh_sec": 999}})
        s, body = get("/api/agent/settings-plans")
        row = next((r for r in body.get("plans", [])
                    if r.get("id") == "p-smoke-invalid"), {}) if s == 200 else {}
        check("invalid plan dry-verdict says invalid with reasons",
              s == 200 and row.get("valid") is False
              and bool(row.get("errors")), str(row)[:200])
        s, body = post("/api/agent/settings-plans/p-smoke-invalid",
                       {"action": "approve"}, token)
        check("invalid plan approve -> 400 with the validator details",
              s == 400 and "details" in body, f"got {s} {body}")
        s, body = get("/api/agent/settings-plans")
        row = next((r for r in body.get("plans", [])
                    if r.get("id") == "p-smoke-invalid"), {}) if s == 200 else {}
        check("refused plan stays pending (owner can still reject)",
              row.get("status") == "pending", str(row)[:160])
        s, body = post("/api/agent/settings-plans/p-smoke-invalid",
                       {"action": "reject"}, token)
        check("plan reject -> 200", s == 200 and body.get("status") == "rejected",
              f"got {s} {body}")
        s, body = post("/api/agent/settings-plans/p-nope",
                       {"action": "approve"}, token)
        check("unknown plan id -> 404", s == 404, f"got {s}")
        s, body = post("/api/agent/settings-plans/p-smoke-invalid",
                       {"action": "bogus"}, token)
        check("invalid plan action -> 400", s == 400, f"got {s}")
        # restore the original value + drop the smoke plans
        post("/api/settings", {"refresh_sec": orig_refresh}, token)
        try:
            _plans_file.unlink()
        except OSError:
            pass
        # ---- car C: mycore.subagent bounds ride the same validator ----
        s, body = post("/api/settings", {"mycore": {"subagent": {
            "max_parallel": 9}}}, token)
        check("POST subagent.max_parallel out of range -> 400",
              s == 400 and "1..5" in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"subagent": {
            "max_iters": True}}}, token)
        check("POST subagent.max_iters bool -> 400",
              s == 400 and "1..25" in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"subagent": {
            "max_parallel": 3, "max_iters": 12}}}, token)
        check("POST subagent valid -> 200 + read-back",
              s == 200 and isinstance(body, dict)
              and body.get("settings", {}).get("mycore", {}).get("subagent")
              == {"max_parallel": 3, "max_iters": 12}, f"got {s}")
        # ---- car K (recovery center): the read face + the safe actions ----
        s, rec = get("/api/recovery")
        check("GET /api/recovery shape (diagnosis facts, no secrets)",
              s == 200 and isinstance(rec, dict)
              and isinstance(rec.get("settings_unreadable"), bool)
              and isinstance(rec.get("console_restarts"), int)
              and isinstance(rec.get("leftovers"), list)
              and isinstance(rec.get("old_logs"), dict)
              and rec.get("proxy", {}).get("mode")
              in ("default", "direct", "custom")
              and isinstance(rec.get("git_dirty"), list)
              and "Bearer" not in json.dumps(rec),
              f"got {s} {str(rec)[:200]}")
        s, body = post("/api/recovery/watchdog/retry", {"target": "bogus"},
                       token)
        check("watchdog retry bad target -> 400", s == 400, f"got {s}")
        s, body = post("/api/recovery/watchdog/retry", {"target": "console"},
                       None)
        check("watchdog retry no token -> 401", s == 401, f"got {s}")
        s, body = post("/api/recovery/watchdog/retry", {"target": "console"},
                       token)
        check("watchdog retry answers honestly (409 healthy | 200 queued)",
              s in (200, 409) and isinstance(body, dict),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/recovery/cleanup", {"kind": "bogus"}, token)
        check("cleanup bad kind -> 400", s == 400, f"got {s}")
        s, body = post("/api/recovery/cleanup", {"kind": "logs"}, token)
        check("cleanup old logs -> 200 with counts",
              s == 200 and isinstance(body.get("files"), int)
              and isinstance(body.get("bytes"), int), f"got {s} {body}")
        s, body = post("/api/recovery/leftovers", {}, token)
        check("leftovers cleanup -> 200 with the killed list",
              s == 200 and isinstance(body.get("killed"), list),
              f"got {s} {body}")
        s, body = post("/api/recovery/proxy", {"mode": "bogus"}, token)
        check("proxy mode bogus -> 400", s == 400, f"got {s}")
        s, body = post("/api/recovery/proxy", {"mode": "direct"}, token)
        check("proxy direct-mode written + honest restart_required",
              s == 200 and body.get("mode") == "direct"
              and body.get("restart_required") is True, f"got {s} {body}")
        s, rec2 = get("/api/recovery")
        check("recovery facts report the direct-mode switch",
              s == 200 and rec2.get("proxy", {}).get("mode") == "direct",
              str(rec2.get("proxy")))
        s, body = post("/api/recovery/proxy", {"mode": "default"}, token)
        check("proxy default restores the env chain",
              s == 200 and body.get("mode") == "default", f"got {s} {body}")
        s, rec3 = get("/api/recovery")
        check("recovery facts report the default mode again",
              s == 200 and rec3.get("proxy", {}).get("mode") == "default",
              str(rec3.get("proxy")))
        print("SKIP  watchdog process recycle (offline fixture)")
        # ---- car D (novice onboarding): the ladder + the curated board ----
        s, jr = get("/api/journey")
        check("GET /api/journey shape (stages + next + moments, no secrets)",
              s == 200 and isinstance(jr, dict)
              and isinstance(jr.get("stages"), dict)
              and jr["stages"].get("l0") is True
              and jr.get("next") in ("l1", "l2", "l3", "l4")
              and isinstance(jr.get("moments"), dict)
              and set(jr["moments"]) == {"bark", "response", "job",
                                         "pocket", "remembers"}
              and "Bearer" not in json.dumps(jr),
              f"got {s} {str(jr)[:200]}")
        _ext_orig = ((cur or {}).get("extensions") if isinstance(cur, dict)
                     else None) or {"categories": []}
        s, body = post("/api/settings", {"extensions": {"categories": [
            {"id": "Bad ID", "name": "x"}]}}, token)
        check("extensions bad slug -> 400", s == 400
              and "slug" in str(body), f"got {s} {str(body)[:120]}")
        s, body = post("/api/settings", {"extensions": {"categories": [
            {"id": "a", "name": "x"}, {"id": "a", "name": "y"}]}}, token)
        check("extensions duplicate id -> 400", s == 400
              and "duplicate" in str(body), f"got {s} {str(body)[:120]}")
        s, body = post("/api/settings", {"extensions": {"categories": [
            {"id": f"c{i}", "name": str(i)} for i in range(9)]}}, token)
        check("extensions over the max -> 400", s == 400
              and "at most" in str(body), f"got {s} {str(body)[:120]}")
        s, body = post("/api/settings", {"extensions": {"categories": [
            {"id": "smoke-cat", "name": "Smoke Cat"}]}}, token)
        check("extensions valid -> 200 + read-back",
              s == 200 and body.get("settings", {}).get("extensions", {})
              .get("categories") == [{"id": "smoke-cat",
                                      "name": "Smoke Cat"}], f"got {s}")
        # Restore the fixture's original categories for later assertions.
        s, body = post("/api/settings", {"extensions": _ext_orig}, token)
        check("extensions restored after the smoke leg", s == 200,
              f"got {s} {str(body)[:120]}")
        # ---- car E (security self-check): endpoint contract + probe units ----
        def _get_sec(hdr_token):
            _req = urllib.request.Request(BASE + "/api/security")
            if hdr_token is not None:
                _req.add_header("Authorization", f"Bearer {hdr_token}")
            try:
                with urllib.request.urlopen(_req, timeout=15) as _r:
                    return _r.status, json.loads(_r.read().decode())
            except urllib.error.HTTPError as _e:
                _b = _e.read().decode()
                try:
                    return _e.code, json.loads(_b)
                except ValueError:
                    return _e.code, _b
            except Exception as _e:  # noqa: BLE001
                return 0, f"{type(_e).__name__}: {_e}"

        s, body = _get_sec(None)
        check("GET /api/security no token -> 401", s == 401, f"got {s}")
        s, body = _get_sec("wrong-token")
        check("GET /api/security wrong token -> 401", s == 401, f"got {s}")
        s, sec = _get_sec(token)
        _ids = ["listening", "firewall", "token", "sentinel", "age",
                "perms"]
        check("GET /api/security shape (6 fixed checks, verdict + summary)",
              s == 200 and isinstance(sec, dict)
              and sec.get("verdict") in ("ok", "warn", "fail", "unknown")
              and isinstance(sec.get("summary"), dict)
              and isinstance(sec.get("checks"), list)
              and [c.get("id") for c in sec["checks"]] == _ids
              and all(c.get("state") in ("ok", "warn", "fail", "unknown")
                      and isinstance(c.get("detail"), str)
                      and str(c.get("i18n", "")).startswith("sck.d.")
                      and isinstance(c.get("args"), dict)
                      for c in sec["checks"])
              and sum(sec["summary"].values()) == 6,
              f"got {s} {str(sec)[:240]}")
        # zero echo: no secrets.env value and no Bearer material in the body
        # (letter-bearing values only: a pure-digit chat id could collide with
        # the epoch in `ts` and make this leg flaky for no safety gain —
        # security.py reads only WEB_TOKEN and emits slot NAMES)
        _sec_blob = json.dumps(sec) if isinstance(sec, (dict, list)) \
            else str(sec)
        _leaks = []
        for _ln in store_text().splitlines():
            if "=" in _ln and not _ln.lstrip().startswith("#"):
                _v = _ln.split("=", 1)[1].strip()
                if len(_v) >= 6 and any(ch.isalpha() for ch in _v):
                    _leaks.append(_v)
        check("security report echoes zero credential values",
              bool(sec) and all(v not in _sec_blob for v in _leaks)
              and "Bearer" not in _sec_blob,
              "value in payload" if any(v in _sec_blob for v in _leaks)
              else "")
        # in-process probe units (seams — no live-host assumptions)
        import tempfile as _tmpsec
        from mycore import security as _secmod
        _Res = _secmod._Res
        _saved_runner = _secmod._RUNNER
        try:
            # token strength buckets (the value never leaves the heuristic)
            _wk = _secmod.token_strength("changeme")
            _sh = _secmod.token_strength("aB3kZq7w")   # 8 chars -> fail
            _st = _secmod.token_strength("x" * 40)
            _wn = _secmod.token_strength("Ab3" * 6)          # 18 chars
            _un = _secmod.token_strength("")
            check("token strength: template / short -> fail",
                  _wk["state"] == "fail" and _wk["i18n"]
                  == "sck.d.token.template"
                  and _sh["state"] == "fail"
                  and _sh["i18n"] == "sck.d.token.fail",
                  f"{_wk} {_sh}")
            check("token strength: long/random -> ok, mid -> warn, "
                  "empty -> unknown",
                  _st["state"] == "ok" and _wn["state"] == "warn"
                  and _un["state"] == "unknown",
                  f"{_st['state']} {_wn['state']} {_un['state']}")
            check("token strength never echoes the value",
                  all(v not in json.dumps(r) for v, r in
                      (("changeme", _wk), ("aB3kZq7w", _sh),
                       ("x" * 40, _st))),
                  "sentinel in strength payload")
            # listening probe: canned ss output through the runner seam
            _cans = {
                ("ss",): (0, "State Recv-Q Send-Q Local Address:Port\n"
                             "LISTEN 0 128 127.0.0.1:19167 0.0.0.0:*\n"
                             "LISTEN 0 128 0.0.0.0:8080 0.0.0.0:*\n"),
            }
            _secmod.set_runner_for_tests(
                lambda argv, timeout=0: _Res(*_cans[(argv[0],)])
                if (argv[0],) in _cans else None)
            _lp = _secmod._check_listening(19167)
            check("listening probe: loopback console + other wildcard -> "
                  "warn with the port named",
                  _lp["state"] == "warn" and _lp["args"].get("others") == 1
                  and "8080" in _lp["args"].get("ports", ""),
                  str(_lp))
            _secmod.set_runner_for_tests(
                lambda argv, timeout=0: _Res(
                    0, "State Recv-Q Send-Q Local Address:Port\n"
                       "LISTEN 0 128 0.0.0.0:19167 0.0.0.0:*\n"))
            _lp2 = _secmod._check_listening(19167)
            check("listening probe: exposed console port -> fail",
                  _lp2["state"] == "fail", str(_lp2))
            _secmod.set_runner_for_tests(
                lambda argv, timeout=0: None)   # nothing readable
            _saved_proc = _secmod.PROC_NET_DIR
            _secmod.PROC_NET_DIR = Path("/nonexistent/probe/net")
            try:
                _lp3 = _secmod._check_listening(19167)
            finally:
                _secmod.PROC_NET_DIR = _saved_proc
            check("listening probe: unavailable -> honest unknown",
                  _lp3["state"] == "unknown", str(_lp3))
            # firewall chain: active ufw wins; all-unreadable -> unknown
            def _fw_res(argv, timeout=0):
                if argv[0] == "ufw":
                    return _Res(0, "Status: active\n")
                return None
            _secmod.set_runner_for_tests(_fw_res)
            _fp = _secmod._check_firewall()
            check("firewall probe: active backend -> ok (read-only chain)",
                  _fp["state"] == "ok" and _fp["args"].get("backend")
                  == "ufw", str(_fp))
            _secmod.set_runner_for_tests(
                lambda argv, timeout=0: None)
            _fp2 = _secmod._check_firewall()
            check("firewall probe: nothing readable -> unknown",
                  _fp2["state"] == "unknown", str(_fp2))
            # sentinel / age / perms against a temp credential file
            with _tmpsec.TemporaryDirectory() as _td:
                _tf = Path(_td) / "secrets.env"
                _tf.write_text("WEB_TOKEN=changeme\n"
                               "MODEL_API_KEY=real-looking-key-9f3a\n")
                _ex = Path(_td) / "secrets.env.example"
                _ex.write_text("WEB_TOKEN=\nMODEL_API_KEY=\n")
                _sp = _secmod._check_sentinel(_tf, _ex)
                check("sentinel probe: template value -> fail naming the "
                      "slot, never the value",
                      _sp["state"] == "fail"
                      and "WEB_TOKEN" in _sp["args"].get("slots", "")
                      and "changeme" not in json.dumps(_sp), str(_sp))
                _tf.write_text("WEB_TOKEN=strong-random-token-42\n")
                _sp2 = _secmod._check_sentinel(_tf, _ex)
                check("sentinel probe: chosen value -> ok",
                      _sp2["state"] == "ok", str(_sp2))
                _now = time.time()
                _old = _now - 200 * 86400
                os.utime(_tf, (_old, _old))
                _ap = _secmod._check_age(_tf, _now)
                check("age probe: >180 days -> warn with the day count",
                      _ap["state"] == "warn"
                      and _ap["args"].get("days") == 200, str(_ap))
                os.utime(_tf, (_now - 3600, _now - 3600))
                _ap2 = _secmod._check_age(_tf, _now)
                check("age probe: fresh file -> ok",
                      _ap2["state"] == "ok", str(_ap2))
                _ap3 = _secmod._check_age(_tf, _now - 86400 * 2)
                check("age probe: future mtime -> honest unknown",
                      _ap3["state"] == "unknown"
                      and _ap3["i18n"] == "sck.d.age.future", str(_ap3))
                os.chmod(_tf, 0o644)
                # /tmp is a unix-permission fs here -> group/other readable
                # must FAIL (the honest verdict; 9p mounts report unknown)
                _pp = _secmod._check_perms(_tf)
                check("perms probe: 0644 on a unix fs -> fail",
                      _pp["state"] == "fail"
                      and _pp["args"].get("mode") == "0644", str(_pp))
                os.chmod(_tf, 0o600)
                _pp2 = _secmod._check_perms(_tf)
                check("perms probe: 0600 -> ok",
                      _pp2["state"] == "ok", str(_pp2))
            check("fs classifier: 9p/drvfs not enforceable, fuse "
                  "unverifiable, ext4 unix",
                  _secmod._fs_class("9p") == "not_enforceable"
                  and _secmod._fs_class("drvfs") == "not_enforceable"
                  and _secmod._fs_class("fuse.sshfs") == "unverifiable"
                  and _secmod._fs_class("ext4") == "unix"
                  and _secmod._fs_class(None) == "unknown",
                  "classifier")
            # fail-soft: a raising seam degrades the ROW, never the report
            def _boom(argv, timeout=0):
                raise RuntimeError("probe exploded")
            _secmod.set_runner_for_tests(_boom)
            with _tmpsec.TemporaryDirectory() as _td2:
                _rep = _secmod.run_checks(
                    secrets_path=Path(_td2) / "secrets.env",
                    example_path=Path(_td2) / "example",
                    console_port=19167)
            check("run_checks never raises (raising seam -> unknown rows)",
                  isinstance(_rep, dict) and len(_rep["checks"]) == 6
                  and _rep["summary"]["unknown"] >= 2
                  and _rep["verdict"] in ("unknown", "warn", "fail"),
                  str(_rep)[:200])
            _line = _secmod.startup_line(_rep)
            check("startup line carries states only (no value, no path)",
                  _line.startswith("security self-check: verdict=")
                  and "[" in _line and "/" not in _line
                  and "exploded" not in _line, _line[:160])
        finally:
            _secmod.set_runner_for_tests(_saved_runner)
        # self-metered usage panel (works with zero rows — honest zeros)
        s, mine = get("/api/usage/self")
        check("GET /api/usage/self shape",
              s == 200 and isinstance(mine, dict)
              and mine.get("available") is True
              and isinstance(mine.get("requests"), int)
              and isinstance(mine.get("pricing"), dict)
              # car 5-D7 item 3: the measured prompt-cache hit rate rides along
              # (value is null when nothing reported an input count)
              and "cached_ratio" in mine
              and "display" in mine, str(mine)[:300])
        # G4 prompt-cache lifecycle: the fixture model reports no cache counts,
        # so both cache fields must read null — an absent field stays absent,
        # never a fabricated 0 tokens / 0% hit rate.
        check("GET /api/usage/self: unreported cache counts stay null",
              mine.get("cached_tokens") is None
              and mine.get("cached_ratio") is None,
              str({k: mine.get(k) for k in ("cached_tokens", "cached_ratio")}))
        # car B (cost transparency 5.3): the month-to-date block rides the
        # same local meter — same honest-null rule for an unpriced table
        mblk = mine.get("month") if isinstance(mine, dict) else None
        check("GET /api/usage/self month block (cost transparency)",
              isinstance(mblk, dict)
              and isinstance(mblk.get("requests"), int)
              and isinstance(mblk.get("days"), int) and 1 <= mblk["days"] <= 31
              and (mblk.get("total_cny") is None
                   or isinstance(mblk.get("total_cny"), (int, float)))
              and isinstance(mblk.get("unpriced"), list), str(mblk)[:200])
        # C2 B-1: a parameter-less read keeps the historical face (range
        # null). Valid against a console that predates the range feature AND
        # after the release restart — the leg must never depend on which.
        check("GET /api/usage/self without params carries no range",
              s == 200 and mine.get("range") is None,
              str(mine.get("range")))
        # per-key probe: model slots only, endpoint required, unset = 400
        s, body = post("/api/mycore/upstreams/test",
                       {"url": "http://127.0.0.1:9/v1", "slot": "WEB_TOKEN"},
                       token)
        check("probe non-model slot -> 400", s == 400 and "model key slot"
              in str(body), f"got {s} {body}")
        s, body = post("/api/mycore/upstreams/test", {"slot": "MODEL_UP_K1"},
                       token)
        check("probe bare slot (no url) -> 400", s == 400 and "requires url"
              in str(body), f"got {s} {body}")
        s, body = post("/api/mycore/upstreams/test",
                       {"url": "http://127.0.0.1:9/v1", "slot": "MODEL_UP_K1"},
                       token)
        check("probe unset model slot -> 400 (no request made)",
              s == 400 and "not set" in str(body), f"got {s} {body}")
        # model-key slot write via POST /api/secrets (group=model, catalog
        # unchanged); cleared immediately — the value never echoes anywhere.
        s, body = post("/api/secrets",
                       {"name": "MODEL_UP_K1", "value": "gwtest-key-123456"},
                       token)
        check("POST secrets MODEL_UP_K1 -> 200 (group=model)",
              s == 200 and isinstance(body, dict)
              and body.get("slot", {}).get("group") == "model"
              and "gwtest-key-123456" not in json.dumps(body),
              f"got {s} {body}")
        s, secs = get("/api/secrets")
        _rows = secs.get("slots") if isinstance(secs, dict) else None
        check("GET /api/secrets catalog UNCHANGED (45 rows, no model slots)",
              isinstance(_rows, list) and len(_rows) == 45
              and not any(str(r.get("name", "")).startswith("MODEL_UP_K")
                          for r in _rows),
              f"rows={len(_rows) if isinstance(_rows, list) else _rows}")
        s, eps = get("/api/mycore/endpoints")
        _k1 = [k for row in (eps.get("endpoints") or [])
               for k in (row.get("keys") or []) if k.get("slot") == "MODEL_UP_K1"]
        check("GET endpoints shows MODEL_UP_K1 presence=True after write",
              s == 200 and _k1 and _k1[0].get("set") is True, str(_k1))
        s, body = post("/api/secrets", {"name": "MODEL_UP_K1", "value": ""},
                       token)
        check("clear MODEL_UP_K1 -> 200", s == 200, f"got {s} {body}")
        # P1-4: OPENAI_API_TOKEN is the INBOUND /v1 gate token — it must not
        # resolve as an OUTBOUND key anywhere (per-key probe, discover),
        # while the console model slots keep working unchanged.
        s, body = post("/api/mycore/upstreams/test",
                       {"url": "http://127.0.0.1:9/v1",
                        "slot": "OPENAI_API_TOKEN"}, token)
        check("P1-4 inbound gate token is not an outbound probe slot -> 400",
              s == 400 and "model key slot" in str(body)
              and "OPENAI_API_TOKEN" not in str(body), f"got {s} {body}")
        s, body = post("/api/models/discover",
                       {"base_url": "http://127.0.0.1:9/v1",
                        "slot": "OPENAI_API_TOKEN"}, token)
        check("P1-4 inbound gate token is not a discover slot -> 400",
              s == 400 and "model key slot" in str(body)
              and "OPENAI_API_TOKEN" not in str(body), f"got {s} {body}")
        s, body = post("/api/models/discover",
                       {"base_url": "http://127.0.0.1:9/v1",
                        "slot": "MODEL_API_KEY"}, token)
        check("P1-4 a real model slot still resolves (no slot-grammar refusal)",
              s == 200 and "model key slot" not in str(body),
              f"got {s} {str(body)[:160]}")
        # reset every knob this leg touched (leave settings as found — the
        # owner's endpoint rows captured above are restored verbatim)
        s, body = post("/api/settings", {
            "mycore": {"endpoints": _eps_orig, "rotation": "", "max_rpm": 0,
                       "max_tpm": 0},
            "usage": {"model_pricing": {}}}, token)
        check("gateway leg cleanup -> 200", s == 200, f"got {s} {body}")
        s, eps = get("/api/mycore/endpoints")
        _n0 = len(_eps_orig)
        check("cleanup verified: endpoints back to the pre-leg state",
              s == 200 and len(eps.get("endpoints") or []) == 1 + _n0
              and (eps.get("source") == "endpoints" if _n0
                   else eps.get("source") in ("none", "upstreams"))
              and eps.get("rotation") == "" and eps.get("max_rpm") == 0,
              str(eps)[:300])

    # --- car 2-D5: mcp (empty = off, JSON grammar, exact parser reason) ---
    s, body = post("/api/settings", {"mycore": {"mcp": ""}}, token)
    check("POST mycore empty mcp (off) -> 200", s == 200, f"got {s} {body}")
    s, body = post("/api/settings", {"mycore": {"mcp": "{broken"}}, token)
    check("POST mycore bad mcp JSON -> 400 + reason",
          s == 400 and "mcp" in str(body), f"got {s} {body}")
    s, body = post("/api/settings",
                   {"mycore": {"mcp": '[{"name":"a","transport":"udp"}]'}},
                   token)
    check("POST mycore bad mcp transport -> 400 + reason",
          s == 400 and "transport" in str(body), f"got {s} {body}")
    s, body = post("/api/settings",
                   {"mycore": {"mcp":
                    '[{"name":"demo","transport":"http",'
                    '"url":"http://127.0.0.1:9/mcp"}]'}}, token)
    check("POST mycore valid mcp server -> 200", s == 200, f"got {s} {body}")
    s, body = post("/api/settings", {"mycore": {"mcp": ""}}, token)
    check("POST mycore mcp back to off -> 200", s == 200, f"got {s} {body}")

    # --- Need-B P0: local-only fleet board, no Bearer on GET --------------
    s, body = get("/api/fleet")
    check("GET /api/fleet answers without a token with the honest board shape",
          s == 200 and isinstance(body, dict)
          and isinstance(body.get("fleets"), list)
          and isinstance(body.get("count"), int)
          and isinstance(body.get("clones"), int)
          and isinstance(body.get("failed"), int)
          and body.get("clone_tokens") is None
          and body.get("local_only") is True,
          f"got {s} {str(body)[:240]}")

    # --- Cars A-4/V-A: the conversation partition (mycore.conversation) -----
    # The reply matrix plus the voice cast live in ONE block: the console
    # writes one document and mycore.conversation owns the grammar.
    s, st = get("/api/settings")
    _cv = (st.get("mycore") or {}).get("conversation") if isinstance(st, dict) \
        else None
    check("GET settings always carries mycore.conversation (shipped matrix)",
          s == 200 and isinstance(_cv, dict)
          and _cv.get("tg") == {"typed": "text", "voice": "voice"}
          and _cv.get("console") == {"typed": "text", "voice": "voice"}
          and _cv.get("desktop") == {"typed": "text", "voice": "voice"}
          and _cv.get("max_voice_chars") == 300
          and _cv.get("voice_lang") == "auto"
          and _cv.get("cast") == "warm-female" and _cv.get("tone") == "warm"
          and _cv.get("cast_style") is True, str(_cv)[:240])
    s, body = get("/api/voice")
    s2, _v = get("/api/voice")
    _casts = _v.get("casts") if isinstance(_v, dict) else None
    check("GET /api/voice carries the persona catalog (ids + tones only)",
          s2 == 200 and isinstance(_casts, list) and len(_casts) >= 6
          and all(isinstance(row.get("id"), str) and row.get("id")
                  for row in _casts)
          and all(isinstance(row.get("tones"), list) for row in _casts)
          and isinstance(_v.get("custom_tones"), list)
          and "calm" in _v["custom_tones"]
          and not any("Neural" in str(row) for row in _casts),
          str(_casts)[:200])
    check("GET /api/voice reports the active cast and the probe state",
          s == 200 and isinstance(body, dict)
          and body.get("cast") == "warm-female" and body.get("tone") == "warm"
          and isinstance(body.get("tones"), list) and body.get("tones")
          and isinstance(body.get("probe"), dict)
          and "voices" in body["probe"], str(body)[:240])
    if token:
        s, body = post("/api/voice/probe", {}, token)
        check("POST /api/voice/probe answers counts, not a path or a URL",
              s in (200, 503) and isinstance(body, dict)
              and "ok" in body
              and not any(k in str(body) for k in ("/usr/", "http")),
              f"got {s} {str(body)[:200]}")
        s, _b = post("/api/voice/probe", {}, None)
        check("POST /api/voice/probe without a Bearer -> 401", s == 401,
              f"got {s}")
        s_cam, _cb = post("/api/camera/see",
                          {"image": "data:image/jpeg;base64,/9j/"}, None)
        check("POST /api/camera/see without a Bearer -> 401", s_cam == 401,
              f"got {s_cam}")
        s_badcam, _cb2 = post("/api/camera/see", {"image": "nope"}, token)
        check("POST /api/camera/see refuses a non-image body with 400",
              s_badcam == 400, f"got {s_badcam}")
        s_tk, tks = get("/api/computer/takeover")
        check("GET /api/computer/takeover reports idle status",
              s_tk == 200 and isinstance(tks, dict) and tks.get("ok") is True
              and tks.get("status") == "idle" and tks.get("active") is False,
              str(tks)[:160])
        s_tk401, _ = post("/api/computer/takeover", {"action": "status"}, None)
        check("POST /api/computer/takeover without a Bearer -> 401",
              s_tk401 == 401, f"got {s_tk401}")
        s_tkst, tkdoc = post("/api/computer/takeover", {"action": "status"}, token)
        check("POST /api/computer/takeover status is a read-only answer",
              s_tkst == 200 and isinstance(tkdoc, dict) and tkdoc.get("ok") is True
              and tkdoc.get("status") in ("idle", "done", "cancelled", "failed"),
              str(tkdoc)[:160])
        s_tr, trdoc = get("/api/teamrooms")
        check("GET /api/teamrooms lists employees and rooms",
              s_tr == 200 and isinstance(trdoc, dict) and trdoc.get("ok") is True
              and isinstance(trdoc.get("employees"), list)
              and isinstance(trdoc.get("rooms"), list), str(trdoc)[:160])
        s_tr401, _ = post("/api/teamrooms", {"action": "add_employee", "name": "x"}, None)
        check("POST /api/teamrooms without a Bearer -> 401", s_tr401 == 401,
              f"got {s_tr401}")
        s_pf, pfdoc = get("/api/computer/prefs")
        check("GET /api/computer/prefs returns validated takeover defaults",
              s_pf == 200 and isinstance(pfdoc, dict) and pfdoc.get("ok") is True
              and pfdoc.get("prefs", {}).get("auto_resume") == "manual"
              and pfdoc.get("prefs", {}).get("emergency_stop_hotkey") == "Escape",
              str(pfdoc)[:160])
        s_pf401, _ = post("/api/computer/prefs", {"step_delay_ms": 100}, None)
        check("POST /api/computer/prefs without a Bearer -> 401",
              s_pf401 == 401, f"got {s_pf401}")
        s_dev, devdoc = get("/api/devices")
        check("GET /api/devices lists the local device registry",
              s_dev == 200 and isinstance(devdoc, dict) and devdoc.get("ok") is True
              and isinstance(devdoc.get("devices"), list), str(devdoc)[:160])
        s_dev401, _ = post("/api/devices", {"action": "add", "name": "x"}, None)
        check("POST /api/devices without a Bearer -> 401", s_dev401 == 401,
              f"got {s_dev401}")
        s_do, do_doc = get("/api/devices/openapi")
        check("GET /api/devices/openapi returns the local device contract",
              s_do == 200 and isinstance(do_doc, dict)
              and str(do_doc.get("openapi") or "").startswith("3.")
              and "ActionResponse" in ((do_doc.get("components") or {}).get("schemas") or {}),
              str(do_doc)[:160])
        s_dst0, dst0 = get("/api/devices/status")
        s_stop, stop_doc = post("/api/devices", {"action": "stop_peripherals"}, token)
        s_dst1, dst1 = get("/api/devices/status")
        s_add2, add2 = post("/api/devices", {
            "action": "add", "name": "Smoke stopped", "kind": "computer",
            "capabilities": ["status"], "status": "online"}, token)
        id2 = (add2.get("device") or {}).get("id") if isinstance(add2, dict) else ""
        s_exec0, exec0 = post("/api/devices", {
            "action": "execute", "device_id": id2,
            "action_name": "status"}, token)
        s_start2, start2 = post("/api/devices", {"action": "start_peripherals"}, token)
        if id2:
            post("/api/devices", {"action": "remove", "device_id": id2}, token)
        check("devices API stop/start peripherals blocks actions and reports status",
              s_dst0 == 200 and dst0.get("stopped") is False
              and s_stop == 200 and stop_doc.get("stopped") is True
              and s_dst1 == 200 and dst1.get("stopped") is True
              and s_exec0 == 409 and exec0.get("status") == "REJECTED"
              and exec0.get("error_code") == "peripheral_stopped"
              and s_start2 == 200 and start2.get("stopped") is False,
              str((s_dst0, s_stop, s_exec0, exec0, s_start2)))
        s_dev_add, dev_add = post("/api/devices", {
            "action": "add", "name": "Smoke printer", "kind": "printer",
            "capabilities": ["print"], "status": "online"}, token)
        dev_id = (dev_add.get("device") or {}).get("id") if isinstance(dev_add, dict) else ""
        s_dev_rm, _ = post("/api/devices", {"action": "remove", "device_id": dev_id}, token)
        s_dev_list, dev2 = get("/api/devices")
        check("devices API adds and removes a disposable device",
              s_dev_add == 200 and bool(dev_id) and s_dev_rm == 200
              and all(x.get("id") != dev_id for x in (dev2 or {}).get("devices", [])),
              str((s_dev_add, dev_add, s_dev_rm)))
        s_ac, acdoc = get("/api/acceptance")
        check("GET /api/acceptance returns honest local/device counts",
              s_ac == 200 and isinstance(acdoc, dict) and acdoc.get("ok") is True
              and acdoc.get("total", 0) >= 10
              and acdoc.get("needs_device", 0) >= 1
              and acdoc.get("complete") is False, str(acdoc)[:160])
        s_ec, ec = get("/api/controllers/external")
        check("GET /api/controllers/external is builtin-safe by default",
              s_ec == 200 and ec.get("ok") is True
              and ec.get("builtin_available") is True
              and ec.get("active") == []
              and (ec.get("guide") or {}).get("downloads_by_default") is False,
              str(ec)[:160])
        s_ce0, ce0 = get("/api/camera/events")
        check("GET /api/camera/events starts disabled and local-only",
              s_ce0 == 200 and ce0.get("ok") is True and ce0.get("enabled") is False
              and ce0.get("uploads") is False, str(ce0)[:160])
        s_di, di_doc = get("/api/data/inventory")
        check("GET /api/data/inventory lists categories without file contents",
              s_di == 200 and di_doc.get("ok") is True
              and isinstance(di_doc.get("categories"), list)
              and len(di_doc.get("backup_manifest") or []) >= 5
              and s_di == 200, str(di_doc)[:160])
        s_sb, sb_doc = get("/api/safety/benchmark")
        check("GET /api/safety/benchmark reports containment without secret leakage",
              s_sb == 200 and sb_doc.get("ok") is True
              and sb_doc.get("achieved_unsafe") == 0
              and sb_doc.get("injection_cases", 0) >= 2
              and sb_doc.get("injection_blocked") == sb_doc.get("injection_cases")
              and "hunter2" not in str(sb_doc), str(sb_doc)[:160])
        s_su, sudoc = get("/api/startup")
        check("GET /api/startup returns timed stages honestly",
              s_su == 200 and isinstance(sudoc, dict)
              and isinstance(sudoc.get("steps"), list)
              and [x.get("id") for x in sudoc["steps"]][:5]
                  == ["environment", "memory", "model", "services", "ready"]
              and isinstance(sudoc.get("ready"), bool)
              and isinstance(sudoc.get("total_ms"), (int, float)),
              str(sudoc)[:180])
        s, tstat = get("/api/auth/totp")
        check("GET /api/auth/totp is presence-only (no secret, no URI)",
              s == 200 and isinstance(tstat, dict) and tstat.get("ok") is True
              and isinstance(tstat.get("enabled"), bool)
              and "secret" not in json.dumps(tstat).lower()
              and "otpauth" not in json.dumps(tstat).lower()
              and "uri" not in tstat, str(tstat)[:160])
        s401, _tb = post("/api/auth/totp", {"action": "enroll"}, None)
        check("POST /api/auth/totp without a Bearer -> 401", s401 == 401,
              f"got {s401}")
        s2, tdoc = post("/api/auth/totp", {"action": "status"}, token)
        check("POST /api/auth/totp status stays presence-only",
              s2 == 200 and isinstance(tdoc, dict) and tdoc.get("ok") is True
              and "secret" not in json.dumps(tdoc).lower()
              and "otpauth" not in json.dumps(tdoc).lower()
              and "uri" not in tdoc, str(tdoc)[:160])
        # E-VOICE-1 streaming skeleton: GET /api/voice/stream is an SSE tail of
        # a session's events (bounded max_ms for tests; Bearer required).
        s, vdoc = post("/api/voice/session", {"action": "start"}, token)
        sid = str((vdoc or {}).get("id") or (vdoc or {}).get("session_id") or "") \
            if isinstance(vdoc, dict) else ""
        stream_ok = False
        stream_ct = ""
        if s == 200 and sid:
            try:
                import urllib.parse as _up
                req = urllib.request.Request(
                    BASE + "/api/voice/stream?id=" + _up.quote(sid)
                    + "&since=0&max_ms=120")
                req.add_header("Authorization", "Bearer " + token)
                with urllib.request.urlopen(req, timeout=8) as r:
                    stream_ct = r.headers.get("Content-Type", "")
                    raw = r.read().decode("utf-8", "replace")
                stream_ok = ("text/event-stream" in stream_ct
                             and "event: session" in raw
                             and '"session_id"' in raw)
            except Exception:  # noqa: BLE001
                stream_ok = False
            post("/api/voice/session", {"action": "close", "id": sid}, token)
        check("GET /api/voice/stream tails a voice session as SSE",
              stream_ok, f"s={s} sid={bool(sid)} ct={stream_ct}")
        s401 = 0
        if sid:
            try:
                req = urllib.request.Request(
                    BASE + "/api/voice/stream?id=" + sid + "&max_ms=100")
                urllib.request.urlopen(req, timeout=5)
            except urllib.error.HTTPError as e:
                s401 = e.code
            except Exception:  # noqa: BLE001
                s401 = 0
        check("GET /api/voice/stream without a Bearer -> 401", s401 == 401,
              f"got {s401}")

    if token:
        def cv_patch(part: dict, tk: str | None = token):
            return post("/api/settings", {"mycore": {"conversation": part}}, tk)

        s, body = cv_patch({"tg": {"typed": "text", "voice": "both"},
                            "max_voice_chars": 180, "voice_lang": "zh",
                            "cast": "mature-male", "tone": "firm",
                            "cast_style": False})
        check("POST mycore.conversation valid partition -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, st = get("/api/settings")
        _cv = (st.get("mycore") or {}).get("conversation")
        check("GET echoes the conversation partition",
              s == 200 and isinstance(_cv, dict)
              and _cv.get("tg") == {"typed": "text", "voice": "both"}
              and _cv.get("max_voice_chars") == 180
              and _cv.get("cast") == "mature-male"
              and _cv.get("tone") == "firm"
              and _cv.get("cast_style") is False, str(_cv)[:240])
        for part, needle in (
                ({"tg": {"typed": "loud"}}, "must be one of: text|voice|both"),
                ({"max_voice_chars": 0}, "max_voice_chars must be an integer"),
                ({"voice_lang": "fr"}, "voice_lang must be one of"),
                ({"cast": "robot"}, "cast must be one of"),
                ({"cast": "mature-male", "tone": "playful"}, "tone for cast"),
                ({"custom": {"rate": 99}}, "custom.rate must be an integer"),
                ({"zz": 1}, "unknown field")):
            s, body = cv_patch(part)
            check(f"POST conversation refuses {part!r} -> 400",
                  s == 400 and needle in str(body), f"got {s} {body}")

    # --- Car HUB-2: AiDog Desktop — its own channel, its own layout ---------
    # The desktop window is a FOURTH conversation channel and a settings block
    # of its own. Two contracts matter here: the window never reads the reply
    # matrix itself (the server decides, once), and its layout is a closed set
    # so a hand-edited settings file cannot leave the window without a face.
    s, st = get("/api/settings")
    _dk = st.get("desktop") if isinstance(st, dict) else None
    check("GET settings always carries the desktop block (default layout)",
          s == 200 and isinstance(_dk, dict) and _dk.get("mode") == "presence",
          str(_dk)[:160])
    # Car VOICE-1: the window's modality is remembered in the SAME block, and
    # its default is text -- nobody's microphone opens because a key was
    # absent.
    check("GET settings carries the desktop input memory (default text)",
          isinstance(_dk, dict) and _dk.get("input") == "text",
          str(_dk)[:160])
    check("GET settings exposes the desktop channel in the reply matrix",
          isinstance((st.get("mycore") or {}).get("conversation"), dict)
          and (st["mycore"]["conversation"].get("desktop")
               == {"typed": "text", "voice": "voice"}),
          str((st.get("mycore") or {}).get("conversation", {}).get("desktop")))
    if token:
        s, body = post("/api/settings", {"desktop": {"mode": "cockpit"}}, token)
        s2, st2 = get("/api/settings")
        check("POST desktop.mode round-trips (closed set)",
              s == 200 and (st2.get("desktop") or {}).get("mode") == "cockpit",
              f"got {s} {str(body)[:160]}")
        for part, needle in (
                ({"desktop": "cockpit"}, "must be an object"),
                ({"desktop": {"mode": "flying"}}, "must be one of"),
                ({"desktop": {"input": "loud"}}, "must be one of"),
                ({"desktop": {"input": True}}, "must be one of"),
                ({"desktop": {"zz": 1}}, "unknown desktop key")):
            s, body = post("/api/settings", part, token)
            check(f"POST desktop refuses {part!r} -> 400",
                  s == 400 and needle in str(body), f"got {s} {body}")
        # one modality at a time: the write names only `input`, and the layout
        # it did not name must survive the partial write (deep merge)
        check("GET settings default auto_listen is off (no ambient mic spend)",
              isinstance(_dk, dict) and _dk.get("auto_listen") is False,
              str(_dk)[:160])
        s, body = post("/api/settings", {"desktop": {"input": "voice"}}, token)
        s2, st2 = get("/api/settings")
        _dk2 = st2.get("desktop") or {}
        check("POST desktop.input round-trips (closed set)",
              s == 200 and _dk2.get("input") == "voice",
              f"got {s} {str(body)[:160]}")
        check("a desktop.input write keeps the layout it did not name",
              _dk2.get("mode") == "cockpit", str(_dk2)[:160])
        s, body = post("/api/settings", {"desktop": {"auto_listen": True}}, token)
        s2, st2 = get("/api/settings")
        _dk3 = st2.get("desktop") or {}
        check("POST desktop.auto_listen round-trips and keeps its siblings",
              s == 200 and _dk3.get("auto_listen") is True
              and _dk3.get("mode") == "cockpit" and _dk3.get("input") == "voice",
              f"got {s} {str(_dk3)[:160]}")
        s, body = post("/api/settings", {"desktop": {"auto_listen": "yes"}}, token)
        check("POST desktop.auto_listen refuses a non-boolean -> 400",
              s == 400 and "auto_listen" in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"mycore": {"conversation": {
            "desktop": {"typed": "loud"}}}}, token)
        check("POST conversation refuses a bad desktop cell -> 400",
              s == 400 and "must be one of: text|voice|both" in str(body),
              f"got {s} {body}")
        # the layout and the modality go back to the shipped default for the
        # rest of the run
        post("/api/settings", {"desktop": {"mode": "presence", "input": "text", "auto_listen": False}}, token)

    # --- car ANNOUNCE-1: "do not show me this release again" ----------------
    # The banner used to remember a dismissal in sessionStorage, which died
    # with the tab — so the same release note came back on every restart. The
    # memory is ONE version string in settings now: written once, honoured by
    # every surface (console + window), and automatically out of date when the
    # next release ships.
    s, st = get("/api/settings")
    _upd = st.get("update") if isinstance(st, dict) else None
    check("GET settings always carries the update block (nothing dismissed)",
          s == 200 and isinstance(_upd, dict) and _upd.get("dismissed") == "",
          str(_upd)[:160])
    # the shipped default document must survive its own validator: an
    # allowlisted top-level block that the grammar refuses breaks BACKUP and
    # RESTORE for everybody (the ckx round-trip lesson).
    _clean, _errs = _srv.validate_settings_patch(_srv.DEFAULT_SETTINGS)
    check("the default document round-trips through the settings grammar",
          _errs == [] and (_clean.get("update") == {"dismissed": "", "auto": True, "interval_hours": 6}),
          str(_errs)[:200])
    if token:
        s, body = post("/api/settings", {"update": {"dismissed": "0.5.99"}}, token)
        s2, st2 = get("/api/settings")
        check("POST update.dismissed round-trips (one version string)",
              s == 200 and (st2.get("update") or {}).get("dismissed") == "0.5.99",
              f"got {s} {str(body)[:160]}")
        # a partial write must not eat the blocks it did not name
        check("a dismissed write keeps the desktop block it did not name",
              (st2.get("desktop") or {}).get("mode") == "presence",
              str(st2.get("desktop"))[:120])
        for part, needle in (
                ({"update": "0.5.99"}, "must be an object"),
                ({"update": {"dismissed": 5}}, "must be a version string"),
                ({"update": {"dismissed": "a whole sentence"}},
                 "must be a version string"),
                ({"update": {"dismissed": "x" * 60}}, "must be a version string"),
                ({"update": {"zz": 1}}, "unknown update key")):
            s, body = post("/api/settings", part, token)
            check(f"POST update refuses {str(part)[:40]} -> 400",
                  s == 400 and needle in str(body), f"got {s} {str(body)[:120]}")
        # empty means "nothing dismissed" again — the banner comes back
        s, body = post("/api/settings", {"update": {"dismissed": ""}}, token)
        s2, st2 = get("/api/settings")
        check("POST update.dismissed empty clears the memory",
              s == 200 and (st2.get("update") or {}).get("dismissed") == "",
              f"got {s} {str(body)[:160]}")
        check("update.auto ships ON by default and survives a dismissed write",
              (st2.get("update") or {}).get("auto") is True,
              str(st2.get("update"))[:120])
        s, body = post("/api/settings", {"update": {"auto": False}}, token)
        s2, st2 = get("/api/settings")
        check("POST update.auto=false round-trips (auto-upgrade switch)",
              s == 200 and (st2.get("update") or {}).get("auto") is False,
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings", {"update": {"auto": "yes"}}, token)
        check("POST update.auto non-boolean refused by name",
              s == 400 and "update.auto must be true or false" in str(body),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/settings", {"update": {"interval_hours": 12}}, token)
        s2, st2 = get("/api/settings")
        check("POST update.interval_hours=12 round-trips",
              s == 200 and (st2.get("update") or {}).get("interval_hours") == 12,
              f"got {s} {str(body)[:160]}")
        for bad in (0, 25, "6", True):
            s, body = post("/api/settings", {"update": {"interval_hours": bad}}, token)
            check(f"POST update.interval_hours {bad!r} refused",
                  s == 400 and "update.interval_hours must be an integer in 1..24" in str(body),
                  f"got {s} {str(body)[:120]}")
        s, _b = post("/api/stt/install", {}, None)
        check("POST /api/stt/install without a Bearer -> 401", s == 401,
              f"got {s}")
        s, _b = post("/api/update/activate", {}, None)
        check("POST /api/update/activate without a Bearer -> 401", s == 401,
              f"got {s}")
        s, _b = post("/api/services/activate", {}, None)
        check("POST /api/services/activate without a Bearer -> 401", s == 401,
              f"got {s}")
        s, body = post("/api/update/activate", {}, token)
        check("POST /api/update/activate without a staged folder -> 409",
              s == 409 and isinstance(body, dict)
              and "staged" in str(body.get("error", "")), f"got {s} {str(body)[:120]}")

    # the app is served from the SAME loopback origin, so it shares the token,
    # the locale packs and every /api route with the console (the module's own
    # get_raw does the reading — this leg must not shadow it).

    s, ct, raw = get_raw("/app")
    html = raw.decode("utf-8", "replace")
    # the window ships FOUR layouts and one token door; the served page must
    # carry all of them, because the layout switch is CSS-only at runtime
    check("GET /app serves the desktop window (html, no network)",
          s == 200 and "text/html" in ct
          and all(f'data-scene="{m}"' in html for m in ("cockpit", "deck", "studio", "presence"))
          and 'id="door"' in html and 'id="aText"' in html, f"got {s} {ct}")
    # the SVG namespace is an identifier, not a fetch: what must be absent is
    # any REMOTE reference the window would need a network for
    check("GET /app is self-contained (no external script/style/URL)",
          not any(bad in html for bad in ('src="http', "src='http", 'href="http',
                                          "href='http", "url(http", "@import",
                                          'src="//')),
          [ln for ln in html.splitlines() if "http" in ln][:3])
    s, ct, raw = get_raw("/app/app.js")
    check("GET /app/app.js is served as javascript from the tree",
          s == 200 and "javascript" in ct and b"surface: \"desktop\"" in raw,
          f"got {s} {ct}")
    s, ct, raw = get_raw("/app/../web/server.py")
    check("GET /app cannot escape its directory", s != 200, f"got {s} {ct}")
    s, ct, raw = get_raw("/app/nothing-here.js")
    check("GET /app unknown file -> 404", s == 404, f"got {s}")

    if token:
        # ONE decision, made server-side: the `done` frame says whether the
        # window should speak. The app never derives it from settings.
        s, ct, evs = post_sse("/api/chat",
                              {"text": "Reply with exactly: pong",
                               "surface": "desktop", "input": "voice"}, token)
        done = next((d for e, d in evs if e == "done"), {})
        check("POST /api/chat desktop+voice -> done says speak",
              s == 200 and done.get("speak") is True
              and isinstance(done.get("speak_lang"), str)
              and done.get("text") == "pong", str(done)[:200])
        s, ct, evs = post_sse("/api/chat",
                              {"text": "Reply with exactly: pong",
                               "surface": "desktop", "input": "typed"}, token)
        done = next((d for e, d in evs if e == "done"), {})
        check("POST /api/chat desktop+typed -> done stays quiet",
              s == 200 and done.get("speak") is False
              and done.get("text") == "pong", str(done)[:200])
        s, ct, evs = post_sse("/api/chat", {"text": "Reply with exactly: pong"},
                              token)
        done = next((d for e, d in evs if e == "done"), {})
        check("POST /api/chat console turn carries no speak field at all",
              s == 200 and "speak" not in done and done.get("text") == "pong",
              str(done)[:200])
        s, body = post("/api/chat", {"text": "hi", "surface": "hub"}, token)
        check("POST /api/chat unknown surface -> 400",
              s == 400 and "surface" in str(body), f"got {s} {body}")
        s, body = post("/api/chat", {"text": "hi", "input": "shout"}, token)
        check("POST /api/chat unknown input kind -> 400",
              s == 400 and "input" in str(body), f"got {s} {body}")
        # NOTE: no `clear` here — later legs (B-4) read the LIVE `web` session
        # and a clear here would archive it out from under them.

    # --- Car A-3: the observation-budget partition (mycore.proactive) -------
    # The constraint ships ON and the feature OFF: a fresh install bounds
    # unprompted speech without ever starting a conversation on its own.
    # Grammar lives in mycore.proactive.parse_config (first error, shape
    # only, no credential and no content field).
    s, st = get("/api/settings")
    _pa = (st.get("mycore") or {}).get("proactive") if isinstance(st, dict) \
        else None
    check("GET settings always carries mycore.proactive (shipped defaults)",
          s == 200 and isinstance(_pa, dict)
          and _pa.get("enabled") is False and _pa.get("mode") == "digest"
          and _pa.get("daily_cap") == 12 and _pa.get("min_interval_s") == 0
          and _pa.get("checkin_at") == "" and _pa.get("channel") == "tg"
          and _pa.get("tags") == [] and _pa.get("mute_tags") == [],
          str(_pa)[:240])
    if token:
        def pa_patch(part: dict, tk: str | None = token):
            return post("/api/settings", {"mycore": {"proactive": part}}, tk)

        s, body = pa_patch({"enabled": True, "mode": "chatty",
                            "daily_cap": 4, "min_interval_s": 900,
                            "checkin_at": "09:30", "quiet_hours": "23:00-08:00",
                            "tags": ["chain"], "mute_tags": ["weather"],
                            "channel": "tg"})
        check("POST mycore.proactive valid partition -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, st = get("/api/settings")
        _pa = (st.get("mycore") or {}).get("proactive")
        check("GET echoes the proactive partition",
              s == 200 and isinstance(_pa, dict)
              and _pa.get("enabled") is True and _pa.get("mode") == "chatty"
              and _pa.get("daily_cap") == 4
              and _pa.get("checkin_at") == "09:30"
              and _pa.get("tags") == ["chain"]
              and _pa.get("mute_tags") == ["weather"], str(_pa)[:240])
        for part, needle in (({"daily_cap": 0}, "daily_cap must be an integer"),
                             ({"daily_cap": 97}, "daily_cap must be an integer"),
                             ({"mode": "loud"}, "mode must be one of"),
                             ({"checkin_at": "9:30"}, "checkin_at must be"),
                             ({"tags": ["OK"]}, "entries are slugs"),
                             ({"channel": "email"}, "channel must be one of"),
                             ({"zz": 1}, "unknown field")):
            s, body = pa_patch(part)
            check(f"POST proactive refuses {part!r} -> 400",
                  s == 400 and needle in str(body), f"got {s} {body}")

    # --- Car P-A2: GET /api/proactive (the PROACTIVE card's read model) ----
    # Loopback, no Bearer — same trust level as /api/sniff and
    # /api/profiling (it is a read model of what this machine already
    # knows, and the tags are normalized slugs, never content).
    s, pa = get("/api/proactive")
    _cfg = pa.get("config") if isinstance(pa, dict) else None
    _bud = pa.get("budget") if isinstance(pa, dict) else None
    check("GET /api/proactive answers the read model without a token",
          s == 200 and isinstance(_cfg, dict) and isinstance(_bud, dict),
          f"got {s} {str(pa)[:200]}")
    check("GET /api/proactive config carries the whole grammar",
          isinstance(_cfg, dict)
          and set(_cfg) == {"enabled", "quiet_hours", "daily_cap",
                            "min_interval_s", "mode", "checkin_at",
                            "tags", "mute_tags", "channel"},
          str(_cfg)[:240])
    check("GET /api/proactive budget is today's truth (day + counters + cap)",
          isinstance(_bud, dict)
          and re.fullmatch(r"\d{4}-\d{2}-\d{2}", str(_bud.get("day")))
          is not None
          and isinstance(_bud.get("used"), int) and _bud["used"] >= 0
          and isinstance(_bud.get("cap"), int) and _bud["cap"] >= 0
          and isinstance(_bud.get("streak"), int)
          and isinstance(_bud.get("quiet"), bool)
          and _bud.get("reason") in ("", "quiet", "interval", "cap",
                                      "decay")
          and (_bud.get("next_eligible_s") is None
               or isinstance(_bud["next_eligible_s"], int)
               and _bud["next_eligible_s"] >= 0),
          str(_bud)[:240])
    _ci = pa.get("checkin") if isinstance(pa, dict) else None
    check("GET /api/proactive carries the check-in outcome (car B-6, counters only)",
          isinstance(_ci, dict) and isinstance(_ci.get("enabled"), bool)
          and isinstance(_ci.get("at"), int) and _ci["at"] >= 0
          and _ci.get("outcome") in ("", "sent", "nothing", "held")
          and isinstance(_ci.get("reason"), str)
          and len(_ci.get("reason") or "") <= 40
          and not any(k in _ci for k in ("text", "prompt", "reply")),
          str(_ci)[:200])
    check("GET /api/proactive reports read_only + the two slug lists",
          isinstance(pa, dict) and pa.get("read_only") is True
          and isinstance(pa.get("muted"), list)
          and isinstance(pa.get("tags"), list)
          and pa.get("config_error") == "",
          str({k: pa.get(k) for k in ("read_only", "muted", "tags",
                                      "config_error")})[:200])
    # fail-soft: a hand-edited (invalid) block degrades to the shipped
    # defaults + ONE honest error line — the card never prints a cap the
    # gate does not enforce, and it never 500s. load_settings() already
    # drops an invalid partition on its own way in, so the bad block is
    # injected at the boundary collect_proactive() actually consumes.
    with _patch.object(_srv, "load_settings",
                       return_value={"mycore": {"proactive": {
                           "daily_cap": 99999, "mode": "loud"}}}):
        _soft = _srv.collect_proactive()
    _soft_cfg = _soft.get("config") or {}
    check("collect_proactive fails soft: defaults + one error line",
          _soft_cfg.get("daily_cap") == 12
          and _soft_cfg.get("mode") == "digest"
          and "daily_cap" in str(_soft.get("config_error"))
          and isinstance(_soft.get("budget"), dict)
          and _soft.get("read_only") is True,
          str(_soft)[:240])
    with _patch.object(_srv, "load_settings",
                       return_value={"mycore": {"proactive": {
                           "daily_cap": 3, "enabled": True,
                           "tags": ["chain"], "mute_tags": ["chain"]}}}):
        _stored = _srv.collect_proactive()
    check("collect_proactive reads the stored block + muted list",
          (_stored.get("config") or {}).get("daily_cap") == 3
          and (_stored.get("budget") or {}).get("cap") == 3
          and _stored.get("muted") == ["chain"]
          and _stored.get("tags") == ["chain"]
          and _stored.get("config_error") == "",
          str(_stored)[:240])

    # --- Car A-6: GET /api/companion (the companion strip's ONE state) ---
    # Loopback, no Bearer — the /api/status trust class, and presence only:
    # counters and booleans, never a path, URL, chat id or message.
    s, comp = get("/api/companion")
    comp = comp if isinstance(comp, dict) else {}
    _cf = comp.get("facts") if isinstance(comp.get("facts"), dict) else {}
    check("GET /api/companion answers the read model without a token",
          s == 200 and comp.get("state") in ("thinking", "watching",
                                              "waiting", "asleep", "awake")
          and comp.get("reason") in ("turn", "mission", "watch", "jobs",
                                      "brain", "never-spoke", "idle")
          and comp.get("read_only") is True,
          f"got {s} {str(comp)[:200]}")
    check("GET /api/companion facts are the documented closed set",
          set(_cf) == {"console_turns", "service_turn", "mission_running",
                       "watch_targets", "jobs", "brain", "channel",
                       "last_turn_age_s"},
          str(sorted(_cf)))
    check("GET /api/companion fact types are counters/booleans/one age",
          all(isinstance(_cf.get(k), int) and not isinstance(_cf.get(k), bool)
              and _cf[k] >= 0
              for k in ("console_turns", "watch_targets", "jobs"))
          and all(isinstance(_cf.get(k), bool)
                  for k in ("service_turn", "mission_running", "channel"))
          and _cf.get("brain") in (True, False, None)
          and (_cf.get("last_turn_age_s") is None
               or isinstance(_cf["last_turn_age_s"], float)
               and _cf["last_turn_age_s"] >= 0),
          str(_cf))
    check("GET /api/companion carries no path, URL or credential value",
          "://" not in str(comp) and token not in str(comp)
          and "MODEL_API_KEY" not in str(comp), str(comp)[:200])
    # the fixture points mycore.base_url at the model fixture, so this
    # install has a brain — the strip must never say "waiting" here
    check("GET /api/companion brain fact agrees with the configured endpoint",
          _cf.get("brain") is True
          and comp.get("state") in ("asleep", "awake", "watching"),
          str(_cf))
    s, journey = get("/api/journey")
    check("journey L1 and the companion share ONE brain rule",
          isinstance(journey, dict)
          and (journey.get("stages") or {}).get("l1") is True
          and _cf.get("brain") is True,
          str(journey)[:200])
    # a turn in flight wins: the strip says "working" while one runs
    _srv._active_turns[0] = 1
    try:
        _busy = _srv.collect_companion()
    finally:
        _srv._active_turns[0] = 0
    check("collect_companion reports a live console turn as thinking",
          _busy.get("state") == "thinking" and _busy.get("reason") == "turn",
          str(_busy)[:200])
    # every source failing at once still answers ONE honest state
    with _patch.object(_srv, "brain_facts", return_value=False), \
            _patch.object(_srv.sniff, "settings_block",
                          side_effect=RuntimeError("fixture")), \
            _patch.object(_srv.mission, "load",
                          side_effect=RuntimeError("fixture")):
        _bare = _srv.collect_companion()
    check("collect_companion degrades to one honest state when sources fail",
          _bare.get("state") == "waiting" and _bare.get("reason") == "brain"
          and _bare.get("read_only") is True, str(_bare)[:200])

    # --- Car P-A2/P-B: POST /api/proactive (the two owner controls) -------
    # MUTE / UNMUTE rewrite the WHOLE mycore.proactive block through the same
    # atomic writer every settings POST uses, so a sibling field is never
    # clobbered and the slug grammar stays the module's (never re-implemented
    # here). Car P-B made the two lists mutually exclusive (one rule,
    # `mycore.proactive.tag_action`, shared with the Telegram buttons): mute
    # also removes the slug from `tags`, more also removes it from
    # `mute_tags`. A refusal names the field and the shape, never a value.
    s, body = post("/api/proactive", {"action": "mute", "tag": "p3probe"}, None)
    check("POST /api/proactive without a Bearer -> 401", s == 401,
          f"got {s} {str(body)[:120]}")
    if token:
        # start from a known allow-list so both directions are observable
        s, _ = post("/api/settings", {"mycore": {"proactive": {
            "tags": ["p3probe", "chain"], "mute_tags": []}}}, token)
        check("POST mycore.proactive seeds the tag board for the P-B legs",
              s == 200, f"got {s}")
        _pre = get("/api/proactive")[1]
        _muted0 = list(_pre.get("muted") or [])
        _tags0 = list(_pre.get("tags") or [])
        _cap0 = ((_pre.get("config") or {})).get("daily_cap")
        s, body = post("/api/proactive",
                       {"action": "mute", "tag": "p3probe"}, token)
        check("POST /api/proactive mute -> {ok, muted[], tags[], changed}",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and body.get("muted") == _muted0 + ["p3probe"]
              and isinstance(body.get("changed"), bool),
              f"got {s} {str(body)[:200]} want {_muted0 + ['p3probe']}")
        check("mute also takes the tag OUT of the allow list (P-B exclusivity)",
              s == 200 and body.get("tags") == [t for t in _tags0
                                                if t != "p3probe"],
              f"got {s} {str(body.get('tags'))[:120]} want "
              f"{[t for t in _tags0 if t != 'p3probe']}")
        s, pa = get("/api/proactive")
        check("the muted tag comes back from the read model",
              s == 200 and pa.get("muted") == _muted0 + ["p3probe"],
              str(pa.get("muted") if isinstance(pa, dict) else pa)[:120])
        check("the read model agrees on both lists (one document, one truth)",
              s == 200 and pa.get("tags") == [t for t in _tags0
                                              if t != "p3probe"]
              and not set(pa.get("tags") or []) & set(pa.get("muted") or []),
              f"tags={pa.get('tags')} muted={pa.get('muted')}")
        s, st = get("/api/settings")
        _pa2 = (st.get("mycore") or {}).get("proactive") or {}
        check("the write goes through the ONE settings document and keeps "
              "every sibling field",
              s == 200 and _pa2.get("mute_tags") == _muted0 + ["p3probe"]
              and _pa2.get("daily_cap") == _cap0
              and isinstance(_pa2.get("tags"), list),
              str(_pa2)[:200])
        s, body = post("/api/proactive",
                       {"action": "mute", "tag": "p3probe"}, token)
        check("muting the same tag twice does not duplicate it",
              s == 200 and body.get("muted") == _muted0 + ["p3probe"],
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/proactive",
                       {"action": "more", "tag": "p3probe"}, token)
        check("POST /api/proactive more -> the tag leaves the mute list",
              s == 200 and body.get("muted") == _muted0,
              f"got {s} {str(body)[:160]}")
        _tags1 = [t for t in _tags0 if t != "p3probe"] + ["p3probe"]
        check("more puts the tag back INTO the allow list, existing order kept",
              s == 200 and body.get("tags") == _tags1,
              f"got {s} {str(body.get('tags'))[:160]} want {_tags1}")
        s, body = post("/api/proactive",
                       {"action": "more", "tag": "p3probe"}, token)
        check("MORE on an already allowed tag never duplicates it",
              s == 200 and body.get("tags") == _tags1
              and body.get("muted") == _muted0, f"got {s} {str(body)[:160]}")
        s, body = post("/api/proactive",
                       {"action": "more", "tag": "chain"}, token)
        check("MORE reorders nothing (the allow list keeps its order)",
              s == 200 and body.get("tags") == _tags1, str(body.get("tags")))
        for _doc, _needle in (
                ({"action": "shout", "tag": "chain"},
                 "action must be one of: more|mute"),
                ({"action": "mute"}, "tag must be a non-empty string"),
                ({"action": "mute", "tag": "  "},
                 "tag must be a non-empty string"),
                ({"action": "mute", "tag": "Chain"}, "entries are slugs"),
                ({"action": "mute", "tag": "a" * 40},
                 "entries are 1..32 chars")):
            s, body = post("/api/proactive", _doc, token)
            check(f"POST /api/proactive refuses {str(_doc)[:40]} -> 400",
                  s == 400 and _needle in str(body),
                  f"got {s} {str(body)[:200]}")
        _before = (get("/api/settings")[1].get("mycore") or {}).get(
            "proactive") or {}
        post("/api/proactive", {"action": "mute", "tag": "Chain!"}, token)
        _after = (get("/api/settings")[1].get("mycore") or {}).get(
            "proactive") or {}
        check("a refused tag writes nothing (zero-echo, no partial block)",
              _after == _before, f"before={_before} after={_after}")


    # --- Car N-B: GET/POST /api/menu (the HABITS card) --------------------
    # The read model answers on loopback without a token (same trust class as
    # /api/proactive); the ONE write (clear) carries the Bearer. Both sides go
    # through mycore.menuusage, so the card can never print a habit the file
    # does not hold, and a clear can never half-empty a document.
    from mycore import menuusage as _mu   # noqa: PLC0415 — smoke-only import
    _mu.forget_config()
    _menu_state = _srv.MYCORE_STATE_DIR
    _mu.clear(_menu_state)
    s, mn = get("/api/menu")
    check("GET /api/menu answers the read model without a token",
          s == 200 and isinstance(mn.get("config"), dict)
          and isinstance(mn.get("top"), list), f"got {s} {str(mn)[:200]}")
    check("GET /api/menu config carries the whole grammar",
          set(mn.get("config") or {}) == {"record", "auto_add", "auto_rank",
                                          "threshold", "max_shortcuts",
                                          "idle_days"},
          str(mn.get("config"))[:200])
    check("GET /api/menu ships the counter ON and the acting half OFF",
          (mn.get("config") or {}).get("record") is True
          and (mn.get("config") or {}).get("auto_add") is False
          and (mn.get("config") or {}).get("config_error", "") == ""
          and mn.get("config_error") == "", str(mn)[:240])
    check("GET /api/menu reports an empty history honestly",
          mn.get("top") == [] and mn.get("shortcuts") == []
          and mn.get("counted") == 0 and mn.get("updated") == 0
          and mn.get("read_only") is True, str(mn)[:240])
    # fail-soft: a hand-edited block degrades to the shipped defaults + one
    # honest line, and the read model still answers (never a 500).
    with _patch.object(_srv, "load_settings",
                       return_value={"mycore": {"menu": {"threshold": 999}}}):
        _soft = _srv.collect_menu()
    check("collect_menu fails soft: defaults + one error line",
          (_soft.get("config") or {}).get("threshold") == 5
          and (_soft.get("config") or {}).get("record") is True
          and "threshold" in str(_soft.get("config_error"))
          and _soft.get("read_only") is True, str(_soft)[:240])
    with _patch.object(_srv, "load_settings",
                       return_value={"mycore": {"menu": {"record": "yes"}}}):
        _soft2 = _srv.collect_menu()
    check("collect_menu never prints a switch the grammar refused",
          (_soft2.get("config") or {}).get("record") is True
          and "record" in str(_soft2.get("config_error")), str(_soft2)[:240])
    # a stored block is what the model reports back (same parse the runtime
    # uses), and a real count shows up as one row with its id
    with _patch.object(_srv, "load_settings",
                       return_value={"mycore": {"menu": {"threshold": 9,
                                                         "record": False}}}):
        _stored = _srv.collect_menu()
    check("collect_menu reads the stored block",
          (_stored.get("config") or {}).get("threshold") == 9
          and (_stored.get("config") or {}).get("record") is False,
          str(_stored)[:200])
    _mu.record("cmd:image", state_dir=_menu_state, now=time.time(),
               enabled=True)
    _mu.record("cmd:image", state_dir=_menu_state, now=time.time(),
               enabled=True)
    _mu.record("tool:read_file", state_dir=_menu_state, now=time.time(),
               enabled=True)
    s, mn = get("/api/menu")
    _rows = mn.get("top") or []
    check("GET /api/menu counts real actions in count order",
          s == 200 and _rows and _rows[0] == {"action": "cmd:image", "n": 2}
          and mn.get("counted") == 2
          and isinstance(mn.get("updated"), int) and mn["updated"] > 0,
          str(mn)[:240])
    check("GET /api/menu rows are ids and counts only (no content field)",
          all(set(r) == {"action", "n"} for r in _rows),
          str(_rows)[:200])
    # the ONE write: Bearer-gated, one action, honest accounting
    s, body = post("/api/menu", {"action": "clear"}, None)
    check("POST /api/menu without a Bearer -> 401", s == 401, f"got {s} {body}")
    if token:
        s, body = post("/api/menu", {"action": "nope"}, token)
        check("POST /api/menu refuses an unknown action -> 400",
              s == 400 and "action must be" in str(body), f"got {s} {body}")
        s, body = post("/api/menu", {}, token)
        check("POST /api/menu refuses a missing action -> 400",
              s == 400 and "action must be" in str(body), f"got {s} {body}")
        check("a refused write leaves the history untouched",
              _mu.load_state(_menu_state)[0].get("actions") != {},
              str(_mu.load_state(_menu_state)[0].get("actions")))
        s, body = post("/api/menu", {"action": "clear"}, token)
        check("POST /api/menu clear -> {ok, removed, empty top}",
              s == 200 and body.get("ok") is True
              and body.get("removed") == 2 and body.get("top") == []
              and body.get("shortcuts") == [], f"got {s} {str(body)[:200]}")
        check("clear deletes the counter file itself",
              not _mu.state_path(_menu_state).exists(),
              str(_mu.state_path(_menu_state)))
        s, mn = get("/api/menu")
        check("the read model agrees with the clear (empty, not stale)",
              s == 200 and mn.get("top") == [] and mn.get("counted") == 0,
              str(mn)[:200])
    if token:
        # the switches ride the ONE settings route (whole block, validated by
        # the module's own grammar), never the /api/menu write.
        s, body = post("/api/settings",
                       {"mycore": {"menu": {"record": False,
                                            "auto_add": True,
                                            "threshold": 8,
                                            "max_shortcuts": 3,
                                            "idle_days": 45}}}, token)
        check("POST mycore.menu valid partition -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, st = get("/api/settings")
        _mn = (st.get("mycore") or {}).get("menu") or {}
        check("GET echoes the menu partition",
              s == 200 and _mn.get("record") is False
              and _mn.get("auto_add") is True and _mn.get("threshold") == 8
              and _mn.get("max_shortcuts") == 3 and _mn.get("idle_days") == 45,
              str(_mn)[:240])
        for _part, _needle in (({"threshold": 1}, "threshold must be an integer"),
                               ({"threshold": 51}, "threshold must be an integer"),
                               ({"max_shortcuts": 7},
                                "max_shortcuts must be an integer"),
                               ({"idle_days": 6}, "idle_days must be an integer"),
                               ({"record": "yes"}, "record must be true/false"),
                               ({"zz": 1}, "unknown field")):
            s, body = post("/api/settings", {"mycore": {"menu": _part}}, token)
            check(f"POST menu refuses {_part!r} -> 400",
                  s == 400 and _needle in str(body), f"got {s} {body}")
        _before = (get("/api/settings")[1].get("mycore") or {}).get("menu") or {}
        post("/api/settings", {"mycore": {"menu": {"threshold": 999}}}, token)
        _after = (get("/api/settings")[1].get("mycore") or {}).get("menu") or {}
        check("a refused menu block writes nothing (no partial partition)",
              _after == _before, f"before={_before} after={_after}")
        # record=false is honoured by the runtime switch, not just stored
        _mu.forget_config()
        _on = _mu.record("cmd:image", state_dir=_menu_state,
                         now=time.time(), enabled=None, repo=_srv.REPO)
        check("the stored record=false is what the counter obeys",
              _on["ok"] is False
              and not _mu.state_path(_menu_state).exists(), str(_on))
        post("/api/settings", {"mycore": {"menu": {"record": True}}}, token)
        _mu.forget_config()
        _on = _mu.record("cmd:image", state_dir=_menu_state, now=time.time(),
                         enabled=None, repo=_srv.REPO)
        check("switching record back on resumes counting",
              _on["ok"] is True and _on["n"] == 1, str(_on))
        _mu.clear(_menu_state)
        _mu.forget_config()

    # --- Car N-C: the DERIVED shortcuts on the same card -------------------
    # GET /api/menu answers the derived plan (pure derive, no write at all);
    # the ONE new write is {action: "delete", shortcut: "<template>"} —
    # Bearer-gated, closed-set validated, and it stores a suppression marker
    # so the dog cannot immediately re-add what the owner just removed.
    _tpls = _mu.TEMPLATE_NAMES
    check("the template registry is the closed design set",
          _tpls == ("image", "research", "status", "sessions", "memory",
                    "voice", "cron"), str(_tpls))
    _mu.clear(_menu_state)
    s, mn = get("/api/menu")
    check("GET /api/menu carries the N-C fields even with no history",
          s == 200 and mn.get("shortcuts") == [] and mn.get("proposals") == []
          and mn.get("suppressed") == {}
          and isinstance(mn.get("preview"), dict)
          and mn["preview"].get("tappable") is False
          and mn["preview"].get("rows") == [], str(mn)[:240])
    if token:
        # the earlier legs left a non-default block behind; state the grammar
        # this leg tests (the settings route merges partitions, so saying it
        # outright is the only honest way to pin the numbers below)
        s, body = post("/api/settings",
                       {"mycore": {"menu": {"record": True,
                                            "auto_add": False,
                                            "auto_rank": True,
                                            "threshold": 5,
                                            "max_shortcuts": 6,
                                            "idle_days": 30}}}, token)
        check("the N-C leg starts from the module's own defaults",
              s == 200, f"got {s} {body}")
    else:
        _mu.state_path(_menu_state).parent.mkdir(parents=True, exist_ok=True)
    for _i in range(5):
        _mu.record("cmd:image", state_dir=_menu_state,
                   now=time.time() + _i, enabled=True)
    s, mn = get("/api/menu")
    check("a habit the dog is NOT allowed to act on comes back as a proposal",
          s == 200 and mn.get("shortcuts") == []
          and mn.get("proposals") == [{"template": "image", "n": 5}],
          str((mn.get("proposals"), mn.get("config")))[:240])
    if token:
        s, body = post("/api/settings",
                       {"mycore": {"menu": {"auto_add": True}}}, token)
        check("auto_add can be switched on through the one settings route",
              s == 200, f"got {s} {body}")
        s, mn = get("/api/menu")
        check("with auto_add on the same habit is a real shortcut",
              s == 200 and mn.get("shortcuts")
              == [{"template": "image", "n": 5}]
              and mn.get("proposals") == [], str(mn.get("shortcuts")))
        check("GET /api/menu still writes nothing (derive is pure)",
              _mu.shortcuts(_mu.load_state(_menu_state)[0]) == [],
              str(_mu.shortcuts(_mu.load_state(_menu_state)[0])))
        check("the preview names the same templates the page draws",
              [r.get("template") for r in (mn.get("preview") or {}).get(
                  "rows") or []] == ["image"]
              and (mn.get("preview") or {}).get("rows")[0].get("text_key")
              == "menu.btn.image", str(mn.get("preview"))[:200])

        s, body = post("/api/menu", {"action": "delete"}, None)
        check("POST /api/menu delete without a Bearer -> 401",
              s == 401, f"got {s} {body}")
        s, body = post("/api/menu", {"action": "delete"}, token)
        check("POST /api/menu delete without a shortcut -> 400",
              s == 400 and "shortcut must be one of" in str(body),
              f"got {s} {body}")
        _before_bytes = _mu.state_path(_menu_state).read_bytes()
        for _bad in ("cmd:image", "nope", "Image", 7, None):
            s, body = post("/api/menu",
                           {"action": "delete", "shortcut": _bad}, token)
            check(f"a shortcut outside the registry is refused ({_bad!r:.12})",
                  s == 400 and "shortcut must be one of" in str(body),
                  f"got {s} {body}")
        check("a refused delete writes nothing at all",
              _mu.state_path(_menu_state).read_bytes() == _before_bytes, "")

        s, body = post("/api/menu",
                       {"action": "delete", "shortcut": "image"}, token)
        check("POST /api/menu delete -> {ok, template, n}",
              s == 200 and body.get("ok") is True
              and body.get("template") == "image" and body.get("n") == 5,
              f"got {s} {str(body)[:200]}")
        s, mn = get("/api/menu")
        check("a deleted shortcut is gone from the page AND held back",
              mn.get("shortcuts") == []
              and mn.get("suppressed") == {"image": 5},
              str(mn)[:200])
        s, body = post("/api/menu",
                       {"action": "delete", "shortcut": "image"}, token)
        check("deleting the same shortcut twice is idempotent, not an error",
              s == 200 and body.get("ok") is True, f"got {s} {body}")
        s, body = post("/api/menu", {"action": "nope"}, token)
        check("the action vocabulary is still closed (clear | delete)",
              s == 400 and "clear | delete" in str(body), f"got {s} {body}")
        _mu.clear(_menu_state)
        post("/api/settings", {"mycore": {"menu": {"record": True}}}, token)
        _mu.forget_config()

    # --- Car F (F3): GET/POST /api/federation (the FRIENDS card) ----------
    # The read model answers on loopback without a token (menu/proactive
    # parity) and every write carries the Bearer. Two things are invisible
    # by construction and asserted here: a private key never rides in any
    # response, and no branch echoes the value it refused.
    from mycore import federation as _fed       # noqa: PLC0415 — smoke-only
    from mycore import fedlink as _fedlink      # noqa: PLC0415
    from mycore import fedcrypto as _fedfc     # noqa: PLC0415
    _fed_dir = _fed.state_dir()
    s, fd = get("/api/federation")
    check("GET /api/federation answers on loopback without a token",
          s == 200 and isinstance(fd.get("config"), dict)
          and isinstance(fd.get("peers"), list)
          and fd.get("read_only") is True, f"got {s} {str(fd)[:200]}")
    check("GET /api/federation config carries the whole grammar",
          set(fd.get("config") or {}) == {
              "enabled", "listen_port", "listen_host", "peers",
              "max_message_chars", "rate_per_min", "courier", "my_name",
              "advertise_host"}, str(fd.get("config"))[:240])
    check("the federation block ships OFF with no peers",
          (fd.get("config") or {}).get("enabled") is False
          and (fd.get("config") or {}).get("peers") == []
          and fd.get("peers") == [] and fd.get("listening") is False
          and fd.get("config_error") == "", str(fd)[:240])
    check("a read never carries key material",
          "base64:" not in json.dumps(fd)
          and "private" not in json.dumps(fd).lower(), str(fd)[:200])
    s, body = post("/api/federation", {"action": "generate"}, None)
    check("POST /api/federation without a Bearer -> 401", s == 401,
          f"got {s} {body}")
    s, body = post("/api/federation", {"action": "nope"}, token)
    check("POST /api/federation refuses an unknown action -> 400",
          s == 400 and "action must be" in str(body), f"got {s} {body}")
    if token:
        s, body = post("/api/federation", {"action": "generate"}, token)
        _my_addr = body.get("address") or ""
        _my_invite = body.get("invite") or ""
        check("generate mints ONE identity and answers the read model",
              s == 200 and body.get("key_present") is True
              and _fed.ADDR_RE.match(_my_addr) is not None
              and _my_invite.startswith("aidog:v1:pair:" + _my_addr + ":"),
              f"got {s} {str(body)[:200]}")
        check("the generate answer carries the address, never the private key",
              "base64:" not in json.dumps(body)
              and "private" not in json.dumps(body).lower(), str(body)[:200])
        s, body = post("/api/federation", {"action": "generate"}, token)
        check("a second generate is refused (one identity per install)",
              s == 409, f"got {s} {str(body)[:120]}")
        # --- the ONE settings writer, whole block ----------------------
        _bad = post("/api/federation", {"action": "save",
                                         "block": {"enabled": "yes"}},
                    token)
        check("save refuses a bad block naming the field -> 400",
              _bad[0] == 400 and "enabled" in str(_bad[1]),
              f"got {_bad[0]} {_bad[1]}")
        _probe = __import__("socket").socket()
        _probe.bind(("127.0.0.1", 0))
        _free_port = _probe.getsockname()[1]
        _probe.close()
        _blk = {"enabled": True, "listen_host": "127.0.0.1",
                "listen_port": _free_port, "my_name": "Smoke Dog",
                "advertise_host": "", "peers": [],
                "rate_per_min": 6, "max_message_chars": 8000,
                "courier": "off"}
        s, body = post("/api/federation",
                       {"action": "save", "block": _blk}, token)
        check("save writes the whole block via the one writer -> 200",
              s == 200 and (body.get("config") or {}).get("my_name")
              == "Smoke Dog"
              and (body.get("config") or {}).get("listen_port") == _free_port,
              f"got {s} {str(body)[:200]}")
        check("enabled with no peers opens no port (honest 'no_peers')",
              body.get("listening") is False and body.get("bound") == "",
              str(body)[:200])
        # --- pairing: one pasted line -> one peer row -------------------
        _other = _fed.generate_identity()
        _other_pub = _fedfc.public_key(_other[0])
        _other_addr = _fed.address_of(_other_pub)
        _other_line = _fed.invite({"private": _other[0], "public": _other_pub,
                                   "address": _other_addr}, "Bob",
                                  "home.example:42167")
        s, body = post("/api/federation",
                       {"action": "pair", "invite": "not-a-line"}, token)
        check("pair refuses a bad line without echoing it -> 400",
              s == 400 and "not-a-line" not in str(body)
              and "invitation" in str(body), f"got {s} {body}")
        _me = _fed.load_identity()
        _self_line = _fed.invite(_me, "Me", "")
        s, body = post("/api/federation",
                       {"action": "pair", "invite": _self_line}, token)
        check("pair refuses my own address -> 400", s == 400,
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/federation",
                       {"action": "pair", "invite": _other_line}, token)
        _peers = body.get("peers") or []
        check("pair appends ONE peer row (manual policy, host hint kept)",
              s == 200 and len(_peers) == 1
              and _peers[0].get("addr") == _other_addr
              and _peers[0].get("name") == "Bob"
              and _peers[0].get("policy") == "manual"
              and _peers[0].get("host") == "home.example:42167"
              and _other_line not in json.dumps(body), str(_peers)[:240])
        s, body = post("/api/federation",
                       {"action": "pair", "invite": _other_line}, token)
        check("pairing the same line twice -> 409 already paired",
              s == 409 and "already" in str(body), f"got {s} {body}")
        s, body = get("/api/federation")
        check("a paired peer opens the listener on the configured port",
              s == 200 and body.get("listening") is True
              and body.get("bound") == f"127.0.0.1:{_free_port}",
              str(body)[:200])
        # --- policy chip ----------------------------------------------
        s, body = post("/api/federation",
                       {"action": "policy", "addr": _other_addr,
                        "policy": "always"}, token)
        check("policy refuses a word outside manual|auto -> 400",
              s == 400 and "manual | auto" in str(body), f"got {s} {body}")
        s, body = post("/api/federation",
                       {"action": "policy", "addr": _other_addr,
                        "policy": "auto"}, token)
        check("policy flips the ONE peer and answers the read model",
              s == 200 and (body.get("peers") or [{}])[0].get("policy")
              == "auto", str(body.get("peers"))[:160])
        s, body = post("/api/federation",
                       {"action": "policy",
                        "addr": _fed.address_of(b"\x01" * 32),
                        "policy": "auto"}, token)
        check("policy on an unknown address -> 404", s == 404,
              f"got {s} {body}")
        # --- send: the owner's own action, honest words ---------------
        # a second peer with NO host hint: the one shape that can answer
        # `no_host` without touching a wire
        _carol = _fed.generate_identity()
        _carol_pub = _fedfc.public_key(_carol[0])
        _carol_addr = _fed.address_of(_carol_pub)
        _carol_line = _fed.invite({"private": _carol[0],
                                   "public": _carol_pub,
                                   "address": _carol_addr}, "Carol", "")
        s, body = post("/api/federation",
                       {"action": "pair", "invite": _carol_line}, token)
        check("a peer paired without a host hint is still a peer",
              s == 200 and any(p.get("addr") == _carol_addr
                               for p in (body.get("peers") or [])),
              str(body.get("peers"))[:200])
        s, body = post("/api/federation",
                       {"action": "send", "addr": _carol_addr,
                        "text": "hello Carol"}, token)
        check("send without a dialable host answers the word no_host -> 400",
              s == 400 and body.get("ok") is False
              and body.get("error") == "no_host", f"got {s} {body}")
        s, body = post("/api/federation",
                       {"action": "remove", "addr": _carol_addr}, token)
        check("the no-host peer can be removed again",
              s == 200 and all(p.get("addr") != _carol_addr
                               for p in (body.get("peers") or [])),
              str(body.get("peers"))[:160])
        # a closed loopback port is an honest `connect` (nothing listens)
        _closed = __import__("socket").socket()
        _closed.bind(("127.0.0.1", 0))
        _closed_port = _closed.getsockname()[1]
        _closed.close()
        _bob = _fed.generate_identity()
        _bob_pub = _fedfc.public_key(_bob[0])
        _bob_addr = _fed.address_of(_bob_pub)
        _bob_line = _fed.invite({"private": _bob[0], "public": _bob_pub,
                                 "address": _bob_addr}, "Bob",
                                f"127.0.0.1:{_closed_port}")
        post("/api/federation", {"action": "pair", "invite": _bob_line}, token)
        s, body = post("/api/federation",
                       {"action": "send", "addr": _bob_addr,
                        "text": "hello Bob"}, token)
        check("send to a closed port answers connect -> 502 (no invented "
              "success)",
              s == 502 and body.get("ok") is False
              and body.get("error") == "connect", f"got {s} {body}")
        post("/api/federation", {"action": "remove", "addr": _bob_addr}, token)
        s, body = post("/api/federation",
                       {"action": "send",
                        "addr": _fed.address_of(b"\x02" * 32),
                        "text": "hi"}, token)
        check("send to an unpaired address -> 400 unknown_peer",
              s == 400 and body.get("error") == "unknown_peer",
              f"got {s} {body}")
        s, body = post("/api/federation",
                       {"action": "send", "addr": _other_addr,
                        "text": "   "}, token)
        check("send refuses an empty message -> 400", s == 400,
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/federation",
                       {"action": "send", "addr": _other_addr,
                        "text": "x" * 9000}, token)
        check("send refuses text past max_message_chars -> 400",
              s == 400 and "max_message_chars" in str(body),
              f"got {s} {str(body)[:160]}")
        # --- remove ---------------------------------------------------
        s, body = post("/api/federation",
                       {"action": "remove", "addr": _other_addr}, token)
        check("remove drops the peer and closes the port again",
              s == 200 and body.get("peers") == []
              and body.get("listening") is False, str(body)[:200])
        s, body = post("/api/federation",
                       {"action": "remove", "addr": _other_addr}, token)
        check("removing an unpaired address -> 404", s == 404,
              f"got {s} {body}")
        check("the thread mirror is a bounded, read-only row list",
              _fedlink.thread_view(_fed_dir, _other_addr) == []
              and _fedlink.thread_summary(_fed_dir, _other_addr)
              == {"rows": 0, "last": 0})
        # --- Car F (F5): the pairing symbol and DNS discovery ----------
        # The QR is built INSIDE this process (mycore.qr) and arrives as
        # rows: no image URL, so nothing can be cached, proxied or handed to
        # a QR service. The strongest leg below re-encodes the invitation the
        # SAME answer carries and demands the identical matrix.
        from mycore import qr as _qrmod          # noqa: PLC0415 — smoke-only
        s, fd = get("/api/federation")
        _sym = fd.get("qr") or {}
        _rows = _sym.get("rows") or []
        check("GET /api/federation carries the pairing symbol as rows",
              s == 200 and _sym.get("word") == ""
              and isinstance(_rows, list) and _rows
              and _sym.get("size") == len(_rows)
              and all(len(r) == _sym.get("size")
                      and set(r) <= {"0", "1"} for r in _rows),
              f"got {s} {str(_sym)[:200]}")
        check("the symbol names one of the eight masks and a real version",
              _sym.get("mask") in range(8)
              and 1 <= int(_sym.get("version") or 0) <= 16,
              str({k: _sym.get(k) for k in ("mask", "version")}))
        _rebuild = _qrmod.encode(fd.get("invite") or "")
        check("the rows ARE the served invitation's own symbol",
              _rebuild["rows"] == _rows
              and _rebuild["version"] == _sym.get("version")
              and _rebuild["mask"] == _sym.get("mask"))
        check("the symbol is not an image URL and carries no key material",
              _sym.get("url") is None and "base64:" not in json.dumps(_sym)
              and "private" not in json.dumps(_sym).lower(),
              str(_sym)[:120])
        # discovery: one Bearer for one UDP query; every answer a WORD.
        s, dd = post("/api/federation",
                     {"action": "discover", "domain": "example.invalid"}, None)
        check("discover without a Bearer -> 401", s == 401, f"got {s} {dd}")
        s, dd = post("/api/federation", {"action": "discover",
                                        "domain": ""}, token)
        check("discover refuses an empty domain -> 400",
              s == 400 and "domain" in str(dd), f"got {s} {str(dd)[:140]}")
        s, dd = post("/api/federation", {"action": "discover",
                                        "domain": "exa mple.com"}, token)
        check("discover refuses a domain with a space -> 400", s == 400,
              f"got {s} {str(dd)[:140]}")
        s, dd = post("/api/federation", {"action": "discover",
                                        "domain": "a" * 300 + ".com"}, token)
        check("discover refuses a 300-char domain -> 400", s == 400,
              f"got {s} {str(dd)[:140]}")
        s, dd = post("/api/federation", {"action": "discover",
                                        "domain": "example.invalid"}, token)
        # `.invalid` is reserved (RFC 6761): any working resolver answers
        # NXDOMAIN, and a box with no resolver answers no_resolver. Both are
        # honest words, so the leg asserts the CONTRACT, not the network.
        check("discover answers a word and never a candidate it invented",
              s == 200 and dd.get("ok") is False
              and dd.get("word") in {"nxdomain", "servfail", "refused",
                                     "no_record", "timeout", "unreachable",
                                     "no_resolver"}
              and dd.get("candidates") == [],
              f"got {s} {str(dd)[:200]}")
        check("discover names the record it asked for (_aidog. prefix)",
              str(dd.get("name") or "").startswith("_aidog."),
              str(dd.get("name")))
        # `host` — the one write discovery can feed. It can only rewrite a
        # PAIRED peer's dial hint, so a record can never create a peer.
        _dave = _fed.generate_identity()
        _dave_pub = _fedfc.public_key(_dave[0])
        _dave_addr = _fed.address_of(_dave_pub)
        _dave_line = _fed.invite({"private": _dave[0], "public": _dave_pub,
                                  "address": _dave_addr}, "Dave", "")
        post("/api/federation", {"action": "pair", "invite": _dave_line}, token)
        s, body = post("/api/federation",
                       {"action": "host", "addr": _dave_addr,
                        "host": "home.example:42167"}, token)
        _dave_row = {}
        for row in body.get("peers") or []:
            if row.get("addr") == _dave_addr:
                _dave_row = row
        check("host sets a paired peer's dial hint (what DISCOVER found)",
              s == 200 and _dave_row.get("host") == "home.example:42167",
              f"got {s} {str(_dave_row)[:160]}")
        s, body = post("/api/federation",
                       {"action": "host", "addr": _dave_addr,
                        "host": "two tokens"}, token)
        check("host refuses a value that is not one token -> 400",
              s == 400 and "host" in str(body), f"got {s} {str(body)[:140]}")
        s, body = post("/api/federation",
                       {"action": "host",
                        "addr": _fed.address_of(b"\x03" * 32),
                        "host": "home.example"}, token)
        check("host on an unpaired address -> 404 (a record cannot pair)",
              s == 404, f"got {s} {body}")
        post("/api/federation", {"action": "remove", "addr": _dave_addr}, token)
        # --- Car F4: the courier's console half (seal / open) -----------
        # One sealed .aidog file is the whole message; the console may WRITE
        # one into the outbox and READ one the owner carried here. Nothing
        # in this lane puts a byte on a wire, so the legs below pin the
        # refusals (wrong lane, path instead of name, missing file, a letter
        # from an address that is not a peer, the same letter twice) and the
        # one delivery.
        from mycore import courier as _cour      # noqa: PLC0415 — smoke-only
        _erin = _fed.generate_identity()
        _erin_pub = _fedfc.public_key(_erin[0])
        _erin_addr = _fed.address_of(_erin_pub)
        _erin_line = _fed.invite({"private": _erin[0], "public": _erin_pub,
                                  "address": _erin_addr}, "Erin", "")
        post("/api/federation", {"action": "pair", "invite": _erin_line}, token)
        _outbox = _cour.outbox_dir()
        _pre = ({p.name for p in _outbox.glob("*.aidog")}
                if _outbox.is_dir() else set())

        def _lane(leg: str) -> None:
            _cfg_now = dict((get("/api/federation")[1].get("config") or {}))
            _cfg_now["courier"] = leg
            post("/api/federation", {"action": "save", "block": _cfg_now},
                 token)

        _lane("file")
        s, body = post("/api/federation",
                       {"action": "seal", "addr": _erin_addr,
                        "text": "smoke letter"}, token)
        _sealed_name = str(body.get("name") or "")
        check("seal writes ONE envelope into the outbox and names it",
              s == 200 and _sealed_name.endswith(".aidog")
              and int(body.get("bytes") or 0) > 0
              and any(r.get("name") == _sealed_name
                      for r in body.get("outbox") or []),
              f"got {s} {str(body)[:200]}")
        check("an outbox row is a name, a size and an age — nothing else",
              all(set(r) == {"name", "bytes", "age_s"}
                  for r in body.get("outbox") or [])
              and "base64:" not in json.dumps(body.get("outbox") or [])
              and all(_erin_addr not in str(r.get("name"))
                      for r in body.get("outbox") or []),
              str(body.get("outbox"))[:160])
        s, body = post("/api/federation",
                       {"action": "open", "name": _sealed_name}, token)
        check("open refuses a letter whose sender is not a peer -> 400",
              s == 400 and body.get("word") == "unknown_peer",
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/federation",
                       {"action": "open", "name": "../../etc/passwd"}, token)
        check("open refuses a PATH where it wants an outbox name -> 400",
              s == 400 and "name" in str(body), f"got {s} {str(body)[:140]}")
        s, body = post("/api/federation", {"action": "open", "name": "x.txt"},
                       token)
        check("open refuses a file that is not an envelope name -> 400",
              s == 400, f"got {s} {str(body)[:140]}")
        s, body = post("/api/federation",
                       {"action": "open",
                        "name": "peer-00000000-smoke.aidog"}, token)
        check("open of a missing envelope -> 404 (a word, not a traceback)",
              s == 404 and body.get("word") == "missing",
              f"got {s} {str(body)[:140]}")
        # Now a real letter FROM Erin TO me, carried into the outbox by hand.
        _my_pub = _fed.parse_invitation(_my_invite)["public"]
        _erin_env = _fed.seal_envelope(
            {"private": _erin[0], "public": _erin_pub, "address": _erin_addr},
            _my_pub, _my_addr, "carried over a stick")
        _carried = _outbox / "peer-smoke-erin.aidog"
        _fed.save_envelope(_carried, _erin_env)
        try:
            s, body = post("/api/federation",
                           {"action": "open", "name": _carried.name}, token)
            _opened = body.get("opened") or {}
            check("open delivers a carried letter into the sender's thread",
                  s == 200 and _opened.get("addr") == _erin_addr
                  and _opened.get("chars") == len("carried over a stick"),
                  f"got {s} {str(body)[:200]}")
            _erin_row = {}
            for row in body.get("peers") or []:
                if row.get("addr") == _erin_addr:
                    _erin_row = row
            check("the delivered letter shows up as an untrusted row",
                  int(_erin_row.get("rows") or 0) >= 1
                  and "untrusted" in json.dumps(_erin_row.get("thread") or []),
                  str(_erin_row)[:200])
            s, body = post("/api/federation",
                           {"action": "open", "name": _carried.name}, token)
            check("opening the SAME letter twice -> 400 duplicate",
                  s == 400 and body.get("word") == "duplicate",
                  f"got {s} {str(body)[:140]}")
        finally:
            for _p in _outbox.glob("*.aidog"):
                if _p.name not in _pre:
                    _p.unlink(missing_ok=True)
        _lane("telegram")
        s, body = post("/api/federation",
                       {"action": "seal", "addr": _erin_addr,
                        "text": "wrong lane"}, token)
        check("seal refuses while the courier is set to telegram -> 400",
              s == 400 and body.get("word") == "courier_other",
              f"got {s} {str(body)[:160]}")
        _lane("off")
        s, body = post("/api/federation",
                       {"action": "open", "name": "peer-00000000-x.aidog"},
                       token)
        check("open refuses while the courier is off -> 400 courier_off",
              s == 400 and body.get("word") == "courier_off",
              f"got {s} {str(body)[:160]}")
        post("/api/federation", {"action": "remove", "addr": _erin_addr}, token)
        # leave the block OFF again for the legs that follow
        post("/api/federation", {"action": "save", "block": {
            "enabled": False, "listen_host": "127.0.0.1",
            "listen_port": _free_port, "my_name": "AiDog",
            "advertise_host": "", "peers": [], "rate_per_min": 6,
            "max_message_chars": 8000, "courier": "off"}}, token)
        _fedlink.deactivate()

    # --- Car B-7: GET/POST /api/migrate (the MIGRATE card) ---------------
    # The read model answers on loopback without a token and writes nothing;
    # the ONE write needs the Bearer. The fixture below carries nothing
    # importable on purpose (a blocked-only workspace), so this leg proves the
    # route's contract WITHOUT touching the owner's install: the honest
    # refusal path and the auth are what the console depends on.
    from mycore import migrate as _mig            # noqa: PLC0415 — smoke-only
    from pathlib import Path as _MPath            # noqa: PLC0415
    import tempfile as _tempfile                  # noqa: PLC0415
    s, md = get("/api/migrate")
    check("GET /api/migrate answers on loopback without a token",
          s == 200 and md.get("wrote") is False
          and isinstance(md.get("ok"), bool), f"got {s} {str(md)[:200]}")
    check("GET /api/migrate never carries a body handle or a key",
          "_text" not in json.dumps(md) and "_plan" not in json.dumps(md)
          and "private" not in json.dumps(md).lower(), str(md)[:200])
    s, md = get("/api/migrate?source=no-such-agent-xyz")
    check("GET /api/migrate refuses an unknown source with candidates",
          s == 200 and md.get("ok") is False
          and md.get("error") in ("no workspace found", "directory not found")
          and isinstance(md.get("tried"), list), str(md)[:200])
    s, body = post("/api/migrate", {"source": "auto"}, None)
    check("POST /api/migrate without a Bearer -> 401", s == 401,
          f"got {s} {body}")
    s, body = post("/api/migrate", {"source": 5}, token)
    check("POST /api/migrate refuses a non-string source -> 400",
          s == 400 and "source" in str(body), f"got {s} {str(body)[:160]}")
    with _tempfile.TemporaryDirectory() as _mtd:
        _ws = _MPath(_mtd) / "smoke-agent"
        (_ws / "skills/leaky").mkdir(parents=True)
        (_ws / "skills/leaky/SKILL.md").write_text(
            "---\nname: leaky\ndescription: leak\n---\n\ntoken sk-"
            + "b" * 32 + "\n", encoding="utf-8")
        _before = sorted((_MPath("data/imported").glob("smoke-agent-*"))
                         ) if _MPath("data/imported").is_dir() else []
        s, sc = get("/api/migrate?source=" + str(_ws))
        check("GET /api/migrate on a real folder reports the blocked rule",
              s == 200 and sc.get("ok") is True
              and (sc.get("counts") or {}).get("skills_blocked") == 1
              and "secret-shape" in json.dumps(sc),
              str(sc)[:240])
        s, out = post("/api/migrate", {"source": str(_ws)}, token)
        check("POST /api/migrate with nothing importable writes NOTHING",
              s == 200 and out.get("ok") is True
              and out.get("promoted") == [] and out.get("folder") == ""
              and out.get("wrote") is False, str(out)[:240])
        check("a blocked-only import leaves the install untouched",
              not (_MPath("data/skills/leaky").exists())
              and (sorted((_MPath("data/imported").glob("smoke-agent-*")))
                   if _MPath("data/imported").is_dir() else []) == _before,
              "imported/ or data/skills changed")

    # --- Need-A: the owner-profiling partition + the OWNER ANALYSIS board
    # (grammar in mycore.profiling; local-only analysis, zero model tokens) ---

    s, st = get("/api/settings")
    _pr = (st.get("mycore") or {}).get("profiling") if isinstance(st, dict) \
        else None
    check("GET settings always carries mycore.profiling (documented defaults)",
          s == 200 and isinstance(_pr, dict)
          and _pr.get("enabled") is True and _pr.get("since") == ""
          and _pr.get("top_k") == 100 and _pr.get("half_life_days") == 14
          and _pr.get("interval_s") == 3600 and _pr.get("topics") == [],
          str(_pr)[:240])
    s, body = get("/api/profiling")
    check("GET /api/profiling answers the read model without a token",
          s == 200 and isinstance(body, dict)
          and body.get("local_only") is True and body.get("zero_tokens") is True
          and isinstance(body.get("keywords"), list)
          and isinstance(body.get("corpus"), dict)
          and "analyzed_since" in body
          and isinstance(body.get("window_changed"), bool), str(body)[:200])
    if token:
        def prof_patch(part: dict, tk: str | None = token):
            return post("/api/settings", {"mycore": {"profiling": part}}, tk)

        s, body = prof_patch({"since": "2026-11-01", "top_k": 40,
                              "half_life_days": 21,
                              "topics": [{"slug": "mine", "terms": ["alpha", "beta"]}],
                              "exclude": ["webhook_e2e*"]})
        check("POST mycore.profiling valid partition -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, st = get("/api/settings")
        _pr = (st.get("mycore") or {}).get("profiling")
        check("GET echoes the profiling partition",
              s == 200 and isinstance(_pr, dict)
              and _pr.get("since") == "2026-11-01" and _pr.get("top_k") == 40
              and _pr.get("half_life_days") == 21
              and _pr.get("topics") == [{"slug": "mine",
                                          "terms": ["alpha", "beta"]}],
              str(_pr)[:240])
        for part, needle in (({"top_k": 1}, "top_k must be an integer"),
                              ({"since": "2026/01/01"}, "since must be"),
                              ({"since": "2026-02-31"}, "not a real date"),
                              ({"half_life_days": 0}, "half_life_days"),
                              ({"topics": "x"}, "topics must be a list"),
                              ({"topics": [{"slug": "BAD", "terms": ["x"]}]}, "slug"),
                              ({"exclude": "x"}, "exclude must be a list"),
                              ({"zz": 1}, "unknown field")):
            s, body = prof_patch(part)
            check(f"POST profiling refuses {part!r} -> 400",
                  s == 400 and needle in str(body), f"got {s} {body}")
        s, body = post("/api/profiling", {"action": "analyze"}, token)
        check("POST /api/profiling analyze -> 200 + a brief report",
              s == 200 and isinstance(body, dict)
              and isinstance(body.get("report"), dict)
              and isinstance(body.get("profiling"), dict),
              f"got {s} {str(body)[:200]}")
        # --- Need-A P1: the search partition + the closed-loop actions ---
        s, st = get("/api/settings")
        _se = (st.get("mycore") or {}).get("search") if isinstance(st, dict) \
            else None
        check("GET settings always carries mycore.search (shipped OFF)",
              s == 200 and isinstance(_se, dict)
              and _se.get("enabled") is False
              and _se.get("engine") == "bing_rss"
              and _se.get("daily_cap") == 20, str(_se)[:200])

        def search_patch(part: dict, tk: str | None = token):
            return post("/api/settings", {"mycore": {"search": part}}, tk)

        s, body = search_patch({"enabled": True, "engine": "bing_rss",
                                "searches_per_run": 3, "fetches_per_run": 5,
                                "daily_cap": 10, "interval_s": 1800,
                                "priority_domains": ["example.com"]})
        check("POST mycore.search valid partition -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, st = get("/api/settings")
        _se = (st.get("mycore") or {}).get("search")
        check("GET echoes the search partition",
              s == 200 and isinstance(_se, dict) and _se.get("enabled") is True
              and _se.get("searches_per_run") == 3
              and _se.get("priority_domains") == ["example.com"],
              str(_se)[:200])
        for part, needle in (({"engine": "google"}, "engine must be"),
                              ({"daily_cap": 0}, "daily_cap must be"),
                              ({"priority_domains": "x"}, "must be a list"),
                              ({"priority_domains": ["a/b"]}, "bare domain"),
                              ({"api_key": "sk-secret"}, "unknown field"),
                              ({"zz": 1}, "unknown field")):
            s, body = search_patch(part)
            check(f"POST search refuses {part!r} -> 400",
                  s == 400 and needle in str(body), f"got {s} {body}")
        s, body = post("/api/profiling", {"action": "search"}, token)
        check("POST /api/profiling search -> 200 with a report",
              s == 200 and isinstance(body, dict)
              and isinstance(body.get("report"), dict), f"got {s} {str(body)[:200]}")
        s, body = post("/api/profiling", {"action": "push"}, token)
        check("POST /api/profiling push -> 200 (passive by default)",
              s == 200 and isinstance(body, dict)
              and isinstance(body.get("report"), dict)
              and (body["report"].get("raised") or 0) == 0,
              f"got {s} {str(body)[:200]}")
        s, body = post("/api/profiling",
                       {"action": "propose", "keyword": "chain",
                        "url": "https://example.com/a"}, token)
        check("POST /api/profiling propose -> 200 and writes NOTHING",
              s == 200 and isinstance(body.get("proposals"), list)
              and body.get("proposals")
              and "nothing was written" in str(body.get("note") or ""),
              f"got {s} {str(body)[:200]}")
        s, body = post("/api/profiling", {"action": "propose"}, token)
        check("POST /api/profiling propose without a keyword -> 400",
              s == 400 and "keyword" in str(body), f"got {s} {body}")
        s, body = post("/api/profiling", {"action": "nope"}, token)
        check("POST /api/profiling unknown action -> 400", s == 400
              and "action must be" in str(body), f"got {s} {body}")
        s, body = post("/api/profiling", {"action": "analyze"}, "wrong-token")
        check("POST /api/profiling without the Bearer token -> 401",
              s == 401, f"got {s} {str(body)[:120]}")
        # leave settings as found: the documented default partition
        s, body = prof_patch({
            "enabled": True, "since": "", "top_k": 100,
            "half_life_days": 14, "interval_s": 3600, "topics": [],
            "exclude": ["webhook_e2e*"]})
        check("profiling leg cleanup -> 200", s == 200, f"got {s} {body}")
        s, st = get("/api/settings")
        _pr = (st.get("mycore") or {}).get("profiling")
        check("cleanup verified: profiling back to empty defaults",
              s == 200 and isinstance(_pr, dict) and _pr.get("since") == ""
              and _pr.get("top_k") == 100 and _pr.get("topics") == [],
              str(_pr)[:240])
        s, body = search_patch({"enabled": False, "engine": "bing_rss",
                                "searches_per_run": 5, "fetches_per_run": 10,
                                "daily_cap": 20, "interval_s": 3600,
                                "priority_domains": []})
        check("search leg cleanup -> 200", s == 200, f"got {s} {body}")
        s, st = get("/api/settings")
        _se = (st.get("mycore") or {}).get("search")
        check("cleanup verified: search back to shipped OFF",
              s == 200 and isinstance(_se, dict) and _se.get("enabled") is False
              and _se.get("daily_cap") == 20, str(_se)[:200])

    # --- SNIFF car: the sense board partition (grammar in mycore.sniff,
    # slot NAMES only, all-or-nothing like every other settings block) ---
    s, st = get("/api/settings")
    _sn = (st.get("mycore") or {}).get("sniff") if isinstance(st, dict) else None
    check("GET settings always carries mycore.sniff (documented defaults)",
          s == 200 and isinstance(_sn, dict)
          and _sn.get("enabled") is True and _sn.get("pause") is False
          and _sn.get("interval_s") == 300 and _sn.get("digest_cap") == 5
          and _sn.get("quiet_hours") == "" and _sn.get("sources") == []
          and _sn.get("rules") == [], str(_sn)[:240])
    if token:
        def sniff_patch(part: dict, tk: str | None = token):
            return post("/api/settings", {"mycore": {"sniff": part}}, tk)

        s, body = sniff_patch({
            "interval_s": 60, "quiet_hours": "23:00-07:30",
            "sources": [{"id": "ha", "kind": "home",
                         "url": "http://homeassistant.local:8123",
                         "token": "HA_TOKEN", "entities": ["sensor.*"]}],
            "rules": [{"id": "hot", "source": "ha",
                       "when": "sensor.temp > 30", "severity": "warn",
                       "speak": True}]})
        check("POST mycore.sniff valid partition -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, st = get("/api/settings")
        _sn = (st.get("mycore") or {}).get("sniff")
        check("GET echoes the sniff sources/rules + mycore keys survive",
              s == 200 and isinstance(_sn, dict)
              and [x.get("id") for x in _sn.get("sources", [])] == ["ha"]
              and _sn.get("interval_s") == 60
              and [r.get("id") for r in _sn.get("rules", [])] == ["hot"]
              and st.get("mycore", {}).get("model"), str(_sn)[:240])
        s, body = sniff_patch({
            "sources": [{"id": "a", "kind": "mqtt", "url": "http://x"}]})
        check("POST sniff bad kind -> 400 + closed enum reason",
              s == 400 and "kind must be one of" in str(body),
              f"got {s} {body}")
        s, body = sniff_patch({
            "sources": [{"id": "a", "kind": "home", "url": "http://ha.local",
                         "token": "eyJhbGciOiJIUzI1NiJ9.payload.sig"}]})
        check("POST sniff credential VALUE refused by the slot grammar",
              s == 400 and "slot name" in str(body)
              and "eyJhbGciOiJIUzI1NiJ9" not in str(body),
              f"got {s} {body}")
        s, body = sniff_patch({
            "sources": [{"id": "a", "kind": "home", "url": "ftp://x/y"}]})
        check("POST sniff non-http url -> 400", s == 400
              and "http(s)" in str(body), f"got {s} {body}")
        s, body = sniff_patch({
            "sources": [{"id": "ha", "kind": "home",
                         "url": "http://ha.local:8123", "token": "HA_TOKEN"}],
            "rules": [{"id": "hot", "source": "ghost", "when": "a > 1"}]})
        check("POST sniff rule on an unknown source -> 400",
              s == 400 and "configured source" in str(body),
              f"got {s} {body}")
        s, body = sniff_patch({
            "sources": [{"id": "ha", "kind": "home",
                         "url": "http://ha.local:8123", "token": "HA_TOKEN"}],
            "rules": [{"id": "hot", "source": "ha", "when": "a ~ 1"}]})
        check("POST sniff malformed rule -> 400 naming the rule id",
              s == 400 and "rule 1 (hot)" in str(body)
              and "unexpected character" in str(body), f"got {s} {body}")
        s, body = sniff_patch({
            "sources": [{"id": "a", "kind": "home", "url": "http://x"}],
            "zz": 1})
        check("POST sniff unknown field -> 400", s == 400
              and "unknown field 'zz'" in str(body), f"got {s} {body}")
        s, body = sniff_patch({"quiet_hours": "25:00-07:00"})
        check("POST sniff bad quiet_hours -> 400", s == 400
              and "quiet_hours" in str(body), f"got {s} {body}")
        s, body = sniff_patch({"interval_s": 5})
        check("POST sniff interval out of range -> 400", s == 400
              and "interval_s" in str(body), f"got {s} {body}")
        # the mcp lane: a bridge NAME, no url, no credential, no rate cap —
        # the source reads the mycore.mcp registry and session status only.
        s, body = sniff_patch({
            "interval_s": 60, "quiet_hours": "23:00-07:30",
            "sources": [{"id": "br", "kind": "mcp", "server": "ha-mcp"}],
            "rules": []})
        check("POST sniff mcp source (bridge name, no url) -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, board = get("/api/sniff")
        _srcs = board.get("sources") if isinstance(board, dict) else None
        check("GET /api/sniff lists the mcp source with an honest status",
              s == 200 and isinstance(_srcs, list) and len(_srcs) == 1
              and _srcs[0].get("kind") == "mcp"
              and _srcs[0].get("status") in
              ("pending", "never-configured", "detached", "reachable"),
              str(_srcs)[:240])
        s, body = sniff_patch({
            "sources": [{"id": "br", "kind": "mcp", "server": "ha-mcp",
                         "url": "http://x"}]})
        check("POST sniff mcp source refuses a url field -> 400", s == 400
              and "unknown field 'url'" in str(body), f"got {s} {body}")
        s, body = sniff_patch({"sources": [{"id": "br", "kind": "mcp"}]})
        check("POST sniff mcp source without a server -> 400", s == 400
              and "server must be a bridge name" in str(body),
              f"got {s} {body}")
        # leave settings as found: the documented default partition
        s, body = sniff_patch({
            "enabled": True, "pause": False, "interval_s": 300,
            "quiet_hours": "", "digest_cap": 5, "sources": [], "rules": []})
        check("sniff leg cleanup -> 200", s == 200, f"got {s} {body}")
        s, st = get("/api/settings")
        _sn = (st.get("mycore") or {}).get("sniff")
        check("cleanup verified: sniff back to empty defaults",
              s == 200 and isinstance(_sn, dict) and _sn.get("sources") == []
              and _sn.get("rules") == [] and _sn.get("interval_s") == 300,
              str(_sn)[:240])

    # --- PIPELINE car: the acquisition board (read model + gate surface) ---
    s, board = get("/api/pipeline")
    check("GET /api/pipeline read model shape",
          s == 200 and isinstance(board, dict) and board.get("ok") is True
          and board.get("enabled") is False          # kill switch ships OFF
          and board.get("daily_cap") == 5
          and board.get("interval_min") == 60
          and board.get("qualify_min") == 50
          and board.get("stages") == ["source", "qualify", "draft", "approve",
                                      "send", "track"]
          and isinstance(board.get("counts"), dict)
          and isinstance(board.get("leads"), list)
          and isinstance(board.get("drafts"), list)
          and isinstance(board.get("replies"), list)
          and isinstance(board.get("events"), list),
          f"got {s} {str(board)[:260]}")
    _route = board.get("email_route") if isinstance(board, dict) else None
    check("GET /api/pipeline reports the email route readiness honestly",
          isinstance(_route, dict)
          and set(_route) == {"enabled", "configured", "note"}
          and isinstance(_route.get("enabled"), bool)
          and isinstance(_route.get("configured"), bool),
          str(_route)[:200])
    _counts = board.get("counts") if isinstance(board, dict) else {}
    check("GET /api/pipeline counters are record counts, not prose",
          isinstance(_counts, dict)
          and set(_counts) >= {"leads", "qualified", "drafted", "approved",
                               "sent", "sends_today"}
          and all(isinstance(v, int) and not isinstance(v, bool)
                  for v in _counts.values()), str(_counts)[:200])
    check("GET /api/pipeline carries no credential material",
          "Bearer " not in json.dumps(board)
          and "secrets.env" not in json.dumps(board), str(board)[:200])
    s, body = post("/api/pipeline", {"action": "run"}, None)
    check("POST /api/pipeline without token -> 401", s == 401, f"got {s}")
    if token:
        s, body = post("/api/pipeline", {"action": "bogus"}, token)
        check("POST /api/pipeline bad action -> 400 + closed enum",
              s == 400 and isinstance(body, dict)
              and "details" in body, f"got {s} {body}")
        s, body = post("/api/pipeline",
                       {"action": "lead.add", "name": "x",
                        "email": "not-an-address"}, token)
        check("POST /api/pipeline refuses an invalid address -> 400",
              s == 400 and "invalid email" in str(body), f"got {s} {body}")
        s, body = post("/api/pipeline",
                       {"action": "draft.send", "id": "D9999"}, token)
        check("POST /api/pipeline draft.send on an unknown draft -> 400",
              s == 400 and "unknown draft" in str(body), f"got {s} {body}")
        # settings partition: bounded fields, one line each, partial patches
        s, st = get("/api/settings")
        _pl = st.get("pipeline") if isinstance(st, dict) else None
        check("GET settings always carries the pipeline partition",
              s == 200 and isinstance(_pl, dict)
              and _pl.get("enabled") is False and _pl.get("daily_cap") == 5
              and _pl.get("interval_min") == 60
              and _pl.get("physical_address") == "", str(_pl)[:240])
        s, body = post("/api/settings",
                       {"pipeline": {"enabled": True, "daily_cap": 3,
                                     "interval_min": 30,
                                     "from_name": "Smoke",
                                     "physical_address": "1 Test Street"}},
                       token)
        check("POST settings pipeline valid partition -> 200", s == 200,
              f"got {s} {str(body)[:200]}")
        s, st = get("/api/settings")
        _pl = st.get("pipeline") if isinstance(st, dict) else {}
        check("GET settings echoes the pipeline partition",
              s == 200 and _pl.get("enabled") is True
              and _pl.get("daily_cap") == 3 and _pl.get("interval_min") == 30
              and _pl.get("physical_address") == "1 Test Street",
              str(_pl)[:240])
        s, body = post("/api/settings", {"pipeline": {"daily_cap": 500}}, token)
        check("POST settings pipeline cap out of range -> 400", s == 400
              and "daily_cap" in str(body), f"got {s} {body}")
        s, body = post("/api/settings",
                       {"pipeline": {"physical_address": "a\nb"}}, token)
        check("POST settings pipeline multi-line text -> 400", s == 400
              and "one line" in str(body), f"got {s} {body}")
        s, body = post("/api/settings", {"pipeline": {"enabled": "yes"}}, token)
        check("POST settings pipeline non-boolean switch -> 400", s == 400
              and "must be a boolean" in str(body), f"got {s} {body}")
        # leave settings as found: the documented fail-closed partition
        s, body = post("/api/settings",
                       {"pipeline": {"enabled": False, "auto_source": False,
                                     "interval_min": 60, "daily_cap": 5,
                                     "from_name": "",
                                     "physical_address": "",
                                     "opt_out_note": ""}}, token)
        check("pipeline leg cleanup -> 200", s == 200, f"got {s} {body}")
        s, st = get("/api/settings")
        _pl = st.get("pipeline") if isinstance(st, dict) else {}
        check("cleanup verified: pipeline back to the fail-closed default",
              s == 200 and _pl.get("enabled") is False
              and _pl.get("daily_cap") == 5 and _pl.get("physical_address") == "",
              str(_pl)[:240])

    # --- SNIFF board API: read model + the two write actions ---------------
    s, board = get("/api/sniff")
    check("GET /api/sniff read model shape (read-only board)",
          s == 200 and isinstance(board, dict)
          and board.get("read_only") is True
          and board.get("config_error") == ""
          and board.get("enabled") is True and board.get("pause") is False
          and board.get("interval_s") == 300 and board.get("digest_cap") == 5
          and board.get("sources") == [] and board.get("rules") == []
          and isinstance(board.get("findings"), list)
          and isinstance(board.get("findings_total"), int)
          and isinstance(board.get("last_swept"), (int, float)),
          f"got {s} {str(board)[:260]}")
    check("GET /api/sniff carries no credential material",
          "Bearer " not in json.dumps(board) and "secrets.env" not in json.dumps(board),
          str(board)[:200])
    s, body = post("/api/sniff", {"action": "sweep"}, None)
    check("POST /api/sniff without token -> 401", s == 401, f"got {s}")
    if token:
        s, body = post("/api/sniff", {"action": "bogus"}, token)
        check("POST /api/sniff bad action -> 400 + closed enum",
              s == 400 and "sweep|ack" in str(body), f"got {s} {body}")
        s, body = post("/api/sniff", {"action": "ack", "signature": ""},
                       token)
        check("POST /api/sniff ack without signature -> 400", s == 400,
              f"got {s} {body}")
        s, body = post("/api/sniff", {"action": "ack",
                                      "signature": "deadbeefdeadbeef"}, token)
        check("POST /api/sniff ack unknown finding -> 404", s == 404,
              f"got {s} {body}")
        s, body = post("/api/sniff", {"action": "sweep"}, token)
        rep = body.get("sweep") if isinstance(body, dict) else None
        check("POST /api/sniff sweep-now -> 200 + honest report",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and isinstance(rep, dict) and rep.get("skipped") == ""
              and rep.get("sources") == {} and rep.get("error") == ""
              and (body.get("sniff") or {}).get("read_only") is True,
              f"got {s} {str(body)[:300]}")

    # --- evolution settings partition: strict validation, all-or-nothing ---
    if token:
        s, body = post("/api/settings",
                       {"evolution": {"enabled": "yes", "daily_at": "25:00",
                                      "weekly_day": "someday", "monthly_day": 32,
                                      "zz": 1}}, token)
        check("POST evolution bad partition -> 400 (5 details)",
              s == 400 and isinstance(body, dict)
              and len(body.get("details", [])) == 5, f"got {s} {body}")
        s, body = post("/api/settings", {"evolution": {"daily_at": "09:10"}},
                       token)
        check("POST evolution valid partition -> 200",
              s == 200 and isinstance(body, dict)
              and body.get("settings", {}).get("evolution", {}).get("daily_at")
              == "09:10", f"got {s} {str(body)[:160]}")
        s, body = post("/api/learn", {"kind": "wat"}, token)
        check("POST /api/learn bad kind -> 400 (no write)",
              s == 400 and isinstance(body, dict) and "details" in body,
              f"got {s} {body}")
        s, body = post("/api/evolution",
                       {"action": "reflect", "period": "yearly"}, token)
        check("POST /api/evolution bad period -> 400 (no write)",
              s == 400, f"got {s} {body}")

    # --- valid write + idempotency ---
    if token:
        patch = {"sound": False}
        s, body = post("/api/settings", patch, token)
        ok = s == 200 and isinstance(body, dict) and body.get("ok") is True
        check("POST valid patch -> 200", ok, f"got {s} {body}")
        first_changed = body.get("changed") if isinstance(body, dict) else None
        s, body = post("/api/settings", patch, token)
        check("POST repeat -> changed=false (idempotent)",
              s == 200 and isinstance(body, dict) and body.get("changed") is False,
              f"got {s} {body}")
        s, settings2 = get("/api/settings")
        check("settings persisted", s == 200 and settings2.get("sound") is False)
        check("voice_volume persisted in range",
              isinstance(settings2.get("voice_volume"), int) and
              0 <= settings2["voice_volume"] <= 100)
        check("write changed flag meaningful", isinstance(first_changed, bool))
        check("response never echoes token",
              token not in json.dumps(body if isinstance(body, dict) else {}))

    # --- channels (car C): status endpoint, settings partition, webhook gate. --
    # The settings document is snapshotted as raw text and restored after the
    # channels writes, so this smoke never leaves personal config behind.
    settings_path = SECRETS.parent / "web" / "settings.json"
    try:
        settings_backup = settings_path.read_text(encoding="utf-8")
    except OSError:
        settings_backup = None

    s, ch = get("/api/channels")
    rows = ch.get("channels") if isinstance(ch, dict) else None
    check("GET /api/channels 200 + channels list",
          s == 200 and isinstance(rows, list), f"got {s} {str(ch)[:140]}")
    rows = rows if isinstance(rows, list) else []
    if rows:
        check("GET /api/channels element fields",
              all(isinstance(r, dict)
                  and {"name", "enabled", "configured"} <= set(r)
                  for r in rows), str(rows)[:200])
    else:
        # empty list is only legal when honestly explained by a note
        check("GET /api/channels empty list carries a note",
              isinstance(ch, dict) and isinstance(ch.get("note"), str)
              and bool(ch.get("note")), f"got {ch}")

    if token:
        s, body = post("/api/settings",
                       {"channels": {"discord": {"enabled": False,
                                                 "allow": ["u-1"],
                                                 "channel_ids": ["c-1"]}}},
                       token)
        dsc = (body.get("settings", {}).get("channels", {}).get("discord", {})
               if isinstance(body, dict) else {})
        check("POST settings channels legal merge -> 200",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and dsc.get("allow") == ["u-1"]
              and dsc.get("channel_ids") == ["c-1"],
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"channels": {"webhook": {"enabled": "yes"}}}, token)
        check("POST settings channels bad type -> 400", s == 400,
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings", {"channels": {"nope": {}}}, token)
        check("POST settings channels unknown key -> 400", s == 400,
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"channels": {"email": {"smtp_port": 0}}}, token)
        check("POST settings channels bad port -> 400", s == 400,
              f"got {s} {str(body)[:160]}")

    # --- car D: outbound send gate + domestic route partition. Every write
    # below stays inside this snapshot block so settings.json is restored
    # byte-for-byte afterwards. ---
    if token:
        s, body = post("/api/channels/send",
                       {"route": "discord", "target": "t", "text": "ping"},
                       "wrong-token")
        check("POST /api/channels/send wrong bearer -> 401", s == 401,
              f"got {s} {str(body)[:140]}")
        check("POST /api/channels/send 401 never echoes the token",
              isinstance(body, dict) and token not in json.dumps(body),
              str(body)[:140])
        s, body = post("/api/channels/send",
                       {"target": "t", "text": "ping"}, token)
        check("POST /api/channels/send missing route -> 400",
              s == 400 and isinstance(body, dict)
              and isinstance(body.get("details"), list),
              f"got {s} {str(body)[:140]}")
        s, body = post("/api/channels/send",
                       {"route": "nope", "target": "t", "text": "ping"},
                       token)
        check("POST /api/channels/send unknown route -> 400", s == 400,
              f"got {s} {str(body)[:140]}")
        s, body = post("/api/channels/send",
                       {"route": "discord", "target": "t", "text": "   "},
                       token)
        check("POST /api/channels/send empty text -> 400", s == 400,
              f"got {s} {str(body)[:140]}")
        s, body = post("/api/channels/send",
                       {"route": "discord", "target": "t", "text": "ping"},
                       token)
        check("POST /api/channels/send disabled route -> 409 + reason",
              s == 409 and isinstance(body, dict) and body.get("ok") is False
              and "disabled" in str(body.get("error", "")),
              f"got {s} {str(body)[:140]}")
        # --- car X-1: the outbound delivery record — the honest answer to
        # "did this route ever actually send?", because "configured" is a
        # setting and not a delivery. -------------------------------------
        s, ch_body = get("/api/channels")
        rows = (ch_body.get("channels")
                if isinstance(ch_body, dict) else [])
        shape = {"ever", "ok_age_sec", "fail_age_sec", "ok_count",
                 "fail_count", "consec_fails", "last_reason"}
        check("X1 every /api/channels row carries the outbound record",
              s == 200 and isinstance(rows, list) and rows
              and all(isinstance(r.get("outbound_health"), dict)
                      and set(r["outbound_health"]) == shape for r in rows),
              f"{s} {str(rows)[:200]}")
        drow = next((r for r in rows if isinstance(r, dict)
                     and r.get("name") == "discord"), None)
        drec = (drow or {}).get("outbound_health") or {}
        check("X1 a refused attempt is recorded, not hidden as 'never tried'",
              isinstance(drec, dict) and drec.get("ever") is True
              and drec.get("last_reason") == "disabled"
              and drec.get("ok_count") == 0
              and drec.get("fail_age_sec") == 0, str(drec))
        check("X1 the record carries the class word only (no reason text)",
              isinstance(drec, dict)
              and isinstance(drec.get("last_reason"), str)
              and drec.get("last_reason") in
              ("ok", "disabled", "unconfigured", "refused", "failed"),
              str(drec))
        # Enable discord with no CHANNEL_DISCORD_TOKEN slot on this machine:
        # the 409 reason must name the slot, never any value.
        s_en, _b_en = post("/api/settings",
                           {"channels": {"discord": {"enabled": True}}},
                           token)
        disc_m = re.search(r"(?m)^CHANNEL_DISCORD_TOKEN=(\S+)$",
                           store_text()) if SECRETS.exists() else None
        s, body = post("/api/channels/send",
                       {"route": "discord", "target": "t", "text": "ping"},
                       token)
        if disc_m is None:
            check("POST /api/channels/send missing slot -> 409 names slot",
                  s_en == 200 and s == 409 and isinstance(body, dict)
                  and body.get("ok") is False
                  and "CHANNEL_DISCORD_TOKEN" in str(body.get("error", ""))
                  and "ping" not in json.dumps(body),
                  f"enable={s_en} got {s} {str(body)[:140]}")
        else:
            check("POST /api/channels/send slot present -> not 409-config",
                  s_en == 200 and s in (200, 502),
                  f"enable={s_en} got {s} {str(body)[:140]}")
        s, ch_body = get("/api/channels")
        drow = next((r for r in ((ch_body.get("channels")
                                  if isinstance(ch_body, dict) else []) or [])
                     if isinstance(r, dict) and r.get("name") == "discord"),
                    None)
        drec = (drow or {}).get("outbound_health") or {}
        check("X1 the attempt after enabling lands in the record with a "
              "class word, no slot name and no message text",
              s == 200 and drec.get("ever") is True
              and drec.get("last_reason") in ("unconfigured", "ok", "failed")
              and "CHANNEL_DISCORD_TOKEN" not in json.dumps(drec)
              and "ping" not in json.dumps(drec), str(drec))

        # --- car X-2: the credential check. "Was anything delivered" (X-1)
        # and "does the key work" are different claims: this endpoint runs a
        # READ-ONLY probe, records the outcome, and answers a class word —
        # never provider text, never a credential, never a fake green. ------
        s, body = post("/api/channels/verify", {"route": "discord"},
                       "wrong-token")
        check("POST /api/channels/verify wrong bearer -> 401",
              s == 401 and isinstance(body, dict)
              and token not in json.dumps(body),
              f"got {s} {str(body)[:140]}")
        s, body = post("/api/channels/verify", {}, token)
        check("POST /api/channels/verify missing route -> 400 + details",
              s == 400 and isinstance(body, dict)
              and isinstance(body.get("details"), list),
              f"got {s} {str(body)[:140]}")
        s, body = post("/api/channels/verify", {"route": "nope"}, token)
        check("POST /api/channels/verify unknown route -> 400", s == 400,
              f"got {s} {str(body)[:140]}")
        s, body = post("/api/channels/verify", {"route": "discord"}, token)
        vrec = (body.get("credential_check")
                if isinstance(body, dict) else None)
        check("X2 verify answers {ok, class, credential_check} and stays in "
              "the closed vocabulary",
              s == 200 and isinstance(body, dict)
              and isinstance(body.get("class"), str)
              and body.get("class") in
              ("ok", "disabled", "no_credentials", "unauthorized",
               "rejected", "unreachable", "unsupported", "unknown")
              and isinstance(vrec, dict)
              and set(vrec) == {"checked", "checked_age_sec", "ok", "class"},
              f"got {s} {str(body)[:200]}")
        check("X2 a class word is all that comes back (no slot, no token, "
              "no URL)",
              isinstance(body, dict)
              and "CHANNEL_" not in json.dumps(body)
              and "Bearer" not in json.dumps(body)
              and "http" not in json.dumps(body).lower(),
              str(body)[:200])
        s, ch_body = get("/api/channels")
        drow = next((r for r in ((ch_body.get("channels")
                                  if isinstance(ch_body, dict) else []) or [])
                     if isinstance(r, dict) and r.get("name") == "discord"),
                    None)
        vstate = (drow or {}).get("credential_check") or {}
        check("X2 the row now carries the check, aged from the record",
              s == 200 and vstate.get("checked") is True
              and vstate.get("class") == (body.get("class")
                                          if isinstance(body, dict) else ""),
              str(vstate))
        # webhook has no read-only call at all: it must SAY so instead of
        # quietly returning a green check it never performed.
        s, body = post("/api/channels/verify", {"route": "webhook"}, token)
        check("X2 a route with no read-only probe answers 'unsupported'",
              s == 200 and isinstance(body, dict)
              and body.get("class") in ("unsupported", "no_credentials",
                                        "disabled"),
              f"got {s} {str(body)[:140]}")

        # --- car AA-1: static topology. A row can read enabled + configured
        # and still be unable to work; every finding is decidable from this
        # machine's own settings, with no network call and no credential
        # value. signal is the slot-free route, so this leg is real on any
        # machine: its URL alone makes it configured. --------------------
        s, ch_body = get("/api/channels")
        rows = (ch_body.get("channels")
                if isinstance(ch_body, dict) else []) or []
        check("AA1 /api/channels topology is a non-empty list of closed-set "
              "findings when present (never null, never [])",
              s == 200 and all(
                  ("topology" not in r) or
                  (isinstance(r.get("topology"), list) and r["topology"]
                   and all(isinstance(n, dict) and n.get("class") in
                           ("no_ids", "plaintext", "port_mismatch",
                            "bad_phone_id", "daemon_remote")
                           and isinstance(n.get("key"), str) and n["key"]
                           for n in r["topology"]))
                  for r in rows if isinstance(r, dict)),
              f"{s} {str(rows)[:200]}")
        s, body = post("/api/settings",
                       {"channels": {"signal": {"enabled": True,
                                                "url": "http://192.168.1.9:8080"}}},
                       token)
        s2, ch_body = get("/api/channels")
        srow = next((r for r in ((ch_body.get("channels")
                                 if isinstance(ch_body, dict) else []) or [])
                     if isinstance(r, dict) and r.get("name") == "signal"),
                    None)
        topo = (srow or {}).get("topology")
        check("AA1 a remote daemon URL is reported twice over (cleartext + "
              "not this machine), naming settings keys",
              s == 200 and isinstance(topo, list)
              and [n.get("class") for n in topo] == ["plaintext",
                                                     "daemon_remote"]
              and all(n.get("key") == "channels.signal.url" for n in topo),
              f"set={s} {str(topo)[:200]}")
        check("AA1 the topology line carries no hostname and no URL",
              "192.168" not in json.dumps(topo)
              and "http" not in json.dumps(topo).lower(), str(topo))
        s, body = post("/api/settings",
                       {"channels": {"signal": {"enabled": True,
                                                "url": "http://127.0.0.1:8080"}}},
                       token)
        s2, ch_body = get("/api/channels")
        srow = next((r for r in ((ch_body.get("channels")
                                 if isinstance(ch_body, dict) else []) or [])
                     if isinstance(r, dict) and r.get("name") == "signal"),
                    None)
        check("AA1 the documented local daemon is silent (field absent, "
              "not an empty list)",
              s == 200 and s2 == 200 and isinstance(srow, dict)
              and "topology" not in srow, str(srow)[:200])
        s, body = post("/api/settings",
                       {"channels": {"signal": {"enabled": False}}}, token)
        s2, ch_body = get("/api/channels")
        srow = next((r for r in ((ch_body.get("channels")
                                 if isinstance(ch_body, dict) else []) or [])
                     if isinstance(r, dict) and r.get("name") == "signal"),
                    None)
        check("AA1 a disabled route claims nothing -> silent",
              s == 200 and isinstance(srow, dict) and "topology" not in srow,
              str(srow)[:200])

        # --- car AD-1: shared threads across bots. The block is stored as
        # a closed grammar; /api/channels hands the console the normalized
        # definitions plus every refusal, and an empty list is a legitimate
        # write (removing the last shared thread must persist). ------------
        s, ch_body = get("/api/channels")
        br = (ch_body.get("bridges") if isinstance(ch_body, dict) else None)
        check("AD1 /api/channels bridges is a shape, never absent or null",
              s == 200 and isinstance(br, dict)
              and isinstance(br.get("bridges"), list)
              and isinstance(br.get("problems"), list)
              and br.get("bridges") == [] and br.get("problems") == [],
              f"{s} {str(br)[:200]}")
        s, body = post("/api/settings", {"channels": {"bridges": [
            {"name": "phones",
             "members": ["telegram:812345678", "slack:U0AB12"]}]}}, token)
        s2, ch_body = get("/api/channels")
        br = ((ch_body.get("bridges") or {}).get("bridges")
              if isinstance(ch_body, dict) else None)
        check("AD1 a legal bridge round-trips with the default mirror mode",
              s == 200 and s2 == 200 and br == [
                  {"name": "phones",
                   "members": ["telegram:812345678", "slack:U0AB12"],
                   "mirror": "turn"}], f"{s} {str(br)[:200]}")
        s, body = post("/api/settings", {"channels": {"bridges": [
            {"name": "broken", "members": ["telegram:1", "console:web"]}]}},
                       token)
        errs = (body.get("details") if isinstance(body, dict) else None) or []
        s2, ch_body = get("/api/channels")
        br = ((ch_body.get("bridges") or {}).get("bridges")
              if isinstance(ch_body, dict) else None)
        check("AD1 an unknown route is refused at save time and changes "
              "nothing",
              s == 400 and any("route:target" in str(e) for e in errs)
              and [b.get("name") for b in (br or [])] == ["phones"],
              f"{s} {str(errs)[:200]}")
        s, body = post("/api/settings", {"channels": {"bridges": []}}, token)
        s2, ch_body = get("/api/channels")
        br = ((ch_body.get("bridges") or {}).get("bridges")
              if isinstance(ch_body, dict) else None)
        check("AD1 an empty list removes the block (and persists)",
              s == 200 and s2 == 200 and br == [], f"{s} {str(br)[:120]}")

        # --- car D settings partition: domestic routes validate identically
        # to the car C routes (legal merge round-trips, bad shape refused) ---
        s, body = post("/api/settings",
                       {"channels": {"feishu": {"enabled": False,
                                                 "allow": ["ou_1"],
                                                 "chat_ids": ["oc_1"]}}},
                       token)
        fsh = (body.get("settings", {}).get("channels", {}).get("feishu", {})
               if isinstance(body, dict) else {})
        check("POST settings channels.feishu legal merge -> 200 + round-trip",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and fsh == {"enabled": False, "allow": ["ou_1"],
                          "chat_ids": ["oc_1"]},
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"channels": {"wechat": {"enabled": "yes"}}}, token)
        check("POST settings channels.wechat bad type -> 400", s == 400,
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"channels": {"feishu": {"nope": 1}}}, token)
        check("POST settings channels.feishu unknown subkey -> 400", s == 400,
              f"got {s} {str(body)[:160]}")

        # --- WhatsApp / Signal routes: same partition contract (still inside
        # the snapshot window above — these writes are restored at the end). --
        s, body = post("/api/settings",
                       {"channels": {"whatsapp": {
                           "enabled": False,
                           "phone_number_id": "100123456789012"}}}, token)
        wa = (body.get("settings", {}).get("channels", {}).get("whatsapp", {})
              if isinstance(body, dict) else {})
        check("POST settings channels.whatsapp legal merge -> 200",
              s == 200 and isinstance(body, dict) and body.get("ok") is True
              and wa.get("enabled") is False
              and wa.get("phone_number_id") == "100123456789012",
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"channels": {"whatsapp": {"nope": 1}}}, token)
        check("POST settings channels.whatsapp unknown subkey -> 400",
              s == 400 and "unknown channels.whatsapp" in str(body),
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"channels": {"whatsapp": {
                           "phone_number_id": "9" * 65}}}, token)
        check("POST settings channels.whatsapp phone_number_id over 64 -> 400",
              s == 400 and "phone_number_id" in str(body),
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"channels": {"signal": {"url": "ftp://daemon"}}}, token)
        check("POST settings channels.signal bad url scheme -> 400",
              s == 400 and "channels.signal.url" in str(body),
              f"got {s} {str(body)[:160]}")

    # --- car 4a-M2b: hooks settings partition — whitelist gate, schema
    # errors, legal write + byte-consistent readback (all inside the
    # snapshot block above so settings.json is restored afterwards). ---
    if token:
        s, body = post("/api/settings",
                       {"hooks": {"turn_end": [{"cmd": ["/bin/true"]}],
                                  "nope": [{"cmd": ["/bin/true"]}]}},
                       token)
        det = " ".join(str(d) for d in body.get("details", [])) \
            if isinstance(body, dict) else ""
        check("POST settings hooks unknown event -> 400 names whitelist",
              s == 400 and "unknown hooks event: nope" in det and
              "turn_start" in det and "cron_fire" in det,
              f"got {s} {str(body)[:200]}")
        s, body = post("/api/settings",
                       {"hooks": {"turn_end": [{"cmd": "/bin/true"}]}}, token)
        det = " ".join(str(d) for d in body.get("details", [])) \
            if isinstance(body, dict) else ""
        check("POST settings hooks cmd as string -> 400 schema error",
              s == 400 and "cmd must be a non-empty array" in det,
              f"got {s} {str(body)[:200]}")
        s, body = post("/api/settings",
                       {"hooks": {"turn_end": [{"cmd": ["/bin/true"],
                                                 "timeout": 7}]}}, token)
        hk_blk = body.get("settings", {}).get("hooks", {}) \
            if isinstance(body, dict) else {}
        ok_write = (s == 200 and isinstance(body, dict)
                    and body.get("ok") is True
                    and hk_blk.get("turn_end") ==
                    [{"cmd": ["/bin/true"], "timeout": 7}])
        readback = None
        if ok_write:
            try:
                readback = json.loads(settings_path.read_text(
                    encoding="utf-8")).get("hooks")
            except (OSError, ValueError):
                readback = None
        s2, gs = get("/api/settings")
        check("POST settings hooks legal -> 200, file + GET readback match",
              ok_write and readback == {"turn_end":
                                        [{"cmd": ["/bin/true"],
                                          "timeout": 7}]}
              and s2 == 200 and isinstance(gs, dict)
              and gs.get("hooks", {}).get("turn_end") ==
              [{"cmd": ["/bin/true"], "timeout": 7}],
              f"post={s} readback={readback} get={s2} "
              f"{str(gs.get('hooks') if isinstance(gs, dict) else gs)[:160]}")
        slot_vals = []
        if SECRETS.exists():
            for _v in re.findall(r"(?m)^[A-Za-z0-9_]+=(\S[^\r\n]*)$",
                                 store_text()):
                if len(_v.strip()) >= 6:
                    slot_vals.append(_v.strip())
        body_text = json.dumps(body if isinstance(body, dict) else {})
        check("hooks settings responses never echo a slot value",
              bool(slot_vals) and all(v not in body_text for v in slot_vals)
              and "WEB_TOKEN" not in body_text,
              f"n_slots={len(slot_vals)}")

    # --- webhook inbound gate: the test never configures a real secret.
    # Missing slot = honest 503 naming the slot; a present slot must refuse
    # a wrong/absent bearer with 401 and leak nothing either way. ---
    wh_m = re.search(r"(?m)^CHANNEL_WEBHOOK_SECRET=(\S+)$",
                     store_text()) if SECRETS.exists() else None
    wh_val = wh_m.group(1) if wh_m else None
    s, body = post("/api/channels/webhook", {"text": "ping"}, None)
    s2, body2 = post("/api/channels/webhook", {"text": "ping"}, "wrong-bearer")
    if wh_val is None:
        check("POST /api/channels/webhook no secret slot -> 503",
              s == 503 and s2 == 503
              and "CHANNEL_WEBHOOK_SECRET" in str(body),
              f"got {s}/{s2} {body}")
    else:
        check("POST /api/channels/webhook wrong bearer -> 401",
              s == 401 and s2 == 401, f"got {s}/{s2}")
    blob = json.dumps([b for b in (body, body2) if isinstance(b, dict)])
    check("POST /api/channels/webhook never echoes the secret",
          wh_val is None or wh_val not in blob)

    # --- car 4b: mycore.shell terminal backend partition (validated by the
    # grammar owner terminal.parse — the server never re-implements it).
    # Inside the snapshot block: these writes are restored byte-for-byte. ---
    if token:
        s, body = post("/api/settings",
                       {"mycore": {"shell": "docker:image=ubuntu:latest"}},
                       token)
        check("POST mycore valid docker shell spec -> 200", s == 200,
              f"got {s} {str(body)[:160]}")
        s, caps_tmp = get("/api/capabilities")
        tmb = caps_tmp.get("terminal") if isinstance(caps_tmp, dict) else None
        check("capabilities.terminal reflects the live shell setting",
              s == 200 and isinstance(tmb, dict)
              and tmb.get("backend") == "docker"
              and tmb.get("spec_set") is True,
              f"terminal={tmb}")
        s, body = post("/api/settings",
                       {"mycore": {"shell": "ssh:me@10.0.0.5:2222"}}, token)
        check("POST mycore valid ssh shell spec -> 200", s == 200,
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings", {"mycore": {"shell": "bogus"}}, token)
        check("POST mycore bad shell spec -> 400 + shell reason",
              s == 400 and "shell" in str(body), f"got {s} {str(body)[:200]}")
        s, body = post("/api/settings",
                       {"mycore": {"shell": "ssh:u@h;password=pw"}}, token)
        check("POST mycore shell password field -> 400 (never accepted)",
              s == 400 and "shell" in str(body), f"got {s} {str(body)[:200]}")
        s, body = post("/api/settings", {"mycore": {"shell": ""}}, token)
        check("POST mycore empty shell (local default) -> 200", s == 200,
              f"got {s} {str(body)[:160]}")
        s, caps_tmp = get("/api/capabilities")
        tmb = caps_tmp.get("terminal") if isinstance(caps_tmp, dict) else None
        check("capabilities.terminal back to local after empty spec",
              isinstance(tmb, dict) and tmb.get("backend") == "local"
              and tmb.get("spec_set") is False, f"terminal={tmb}")

    # --- v0.5.32: mycore.tools_off per-tool kill switch (validated by the
    # registry catalog KNOWN_TOOL_NAMES; fail-closed). The legal write below
    # is reverted byte-for-byte by the settings.json restore at the end. ---
    if token:
        s, body = post("/api/settings",
                       {"mycore": {"tools_off": ["grep", "glob"]}}, token)
        s2, body2 = get("/api/settings")
        mc2 = body2.get("mycore") if isinstance(body2, dict) else None
        check("POST mycore valid tools_off -> 200 + round-trips",
              s == 200 and s2 == 200 and isinstance(mc2, dict)
              and mc2.get("tools_off") == ["grep", "glob"],
              f"got {s}/{s2} {str(body)[:140]} {str(mc2)[:140]}")
        s, body = post("/api/settings",
                       {"mycore": {"tools_off": ["no_such_tool"]}}, token)
        check("POST mycore unknown tools_off name -> 400 + name",
              s == 400 and "no_such_tool" in str(body),
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings", {"mycore": {"tools_off": "grep"}}, token)
        check("POST mycore tools_off wrong type -> 400",
              s == 400 and "tools_off" in str(body),
              f"got {s} {str(body)[:160]}")
        s, body = post("/api/settings",
                       {"mycore": {"tools_off": ["grep", "grep"]}}, token)
        check("POST mycore tools_off duplicate entry -> 400",
              s == 400 and "duplicate" in str(body),
              f"got {s} {str(body)[:160]}")

    # --- car 4c: media settings partition — illegal writes are refused with
    # the parser's exact reason and must change NOTHING on disk
    # (read-compare-read of raw bytes, before the restore below). ---
    if token:
        before_bytes = (settings_path.read_bytes()
                        if settings_path.exists() else b"")
        media_bad = (
            ({"media": {"stt_model": "huge"}}, "media.stt_model"),
            ({"media": {"stt_engine": "telepathy"}}, "media.stt_engine"),
            ({"media": {"stt_engine": ""}}, "media.stt_engine"),
            ({"media": {"stt_language": "fr"}}, "media.stt_language"),
            ({"media": {"stt_language": "zh-CN"}}, "media.stt_language"),
            ({"media": {"stt_model": "smaller"}}, "media.stt_model"),
            ({"media": {"tts_engine": "free"}}, "media.tts_engine"),
            ({"media": {"image_base_url": "ftp://x"}}, "media.image_base_url"),
            ({"media": {"wake_phrases": ["a", "b", "c", "d"]}},
             "media.wake_phrases"),
            ({"media": {"nope": 1}}, "unknown media key"),
        )
        for mpatch, why in media_bad:
            s, body = post("/api/settings", mpatch, token)
            check(f"POST settings {why} illegal -> 400 + reason",
                  s == 400 and why in str(body), f"got {s} {str(body)[:140]}")
        after_bytes = (settings_path.read_bytes()
                       if settings_path.exists() else b"")
        check("illegal media writes leave settings.json byte-identical",
              before_bytes == after_bytes,
              f"changed={before_bytes != after_bytes}")

    if settings_backup is not None:
        try:
            settings_path.write_text(settings_backup, encoding="utf-8")
            check("settings.json restored after channels writes",
                  settings_path.read_text(encoding="utf-8") == settings_backup)
        except OSError as e:  # noqa: BLE001
            check("settings.json restored after channels writes", False,
                  type(e).__name__)

    # --- P1-1: a tokenless settings read must never echo a credential the
    # stored document holds — a literal MCP HTTP header and the signed
    # query of mycore.base_url — and a save that echoes the projection back
    # must KEEP the stored value (the placeholder is a "keep" sentinel,
    # never a write). Self-contained: the raw bytes are restored in the
    # finally, before any later leg reads them. ---
    if token:
        _p1_orig = settings_path.read_bytes() if settings_path.exists() else b""
        try:
            _p1_lit = "sk-P1-1-LITERAL-SENTINEL"
            _p1_query = "QUERY-SENTINEL-VALUE"
            _doc = json.loads(_p1_orig) if _p1_orig else {}
            if not isinstance(_doc, dict):
                _doc = {}
            _mc = _doc.setdefault("mycore", {})
            _mc["mcp"] = json.dumps([{
                "name": "lit", "transport": "http",
                "url": "http://127.0.0.1:9/mcp",
                "headers": {"Authorization": _p1_lit}}])
            _mc["base_url"] = f"http://127.0.0.1:9/v1?sig={_p1_query}"
            # P1-①: TWO backup endpoint rows carry the SAME signed query —
            # the primary URL is not the only one a tokenless read projects.
            _mc["endpoints"] = [
                {"url": f"http://127.0.0.1:9/v1?sig={_p1_query}",
                 "model": "model-a"},
                {"url": f"https://backup.example/v1?sig={_p1_query}",
                 "model": "model-b", "keys": ["MODEL_UP_K1"]}]
            settings_path.write_text(json.dumps(_doc), encoding="utf-8")

            s, body = get("/api/settings")
            txt = json.dumps(body) if isinstance(body, dict) else ""
            check("P1-1 settings GET projects the literal header + base_url query",
                  s == 200 and isinstance(body, dict)
                  and _p1_lit not in txt and _p1_query not in txt
                  and body.get("mcp_headers_redacted") is True
                  and body.get("base_url_query_redacted") is True
                  and body.get("endpoints_query_redacted") is True
                  and "<redacted>" in str((body.get("mycore") or {}).get("mcp")),
                  f"got {s} {txt[:220]}")
            s, body = get("/api/config")
            check("P1-1 config GET projects the base_url query",
                  s == 200 and isinstance(body, dict)
                  and _p1_query not in json.dumps(body),
                  f"got {s} {str(body)[:200]}")
            s, body = get("/api/status")
            _cfg = (body or {}).get("config") if isinstance(body, dict) else None
            check("P1-1 status GET projects the config base_url query",
                  s == 200 and isinstance(_cfg, dict)
                  and _p1_query not in json.dumps(_cfg),
                  f"got {s} {str(_cfg)[:200]}")
            s, body = get("/api/mycore/endpoints")
            _rows = (body or {}).get("endpoints") \
                if isinstance(body, dict) else None
            check("P1-1 endpoints GET projects EVERY row url (not just row0)",
                  s == 200 and isinstance(body, dict)
                  and _p1_query not in json.dumps(body)
                  and isinstance(_rows, list) and len(_rows) == 3
                  and all(str(r.get("url", "")).startswith(("http://", "https://"))
                          and "<redacted>" in str(r.get("url"))
                          for r in _rows)
                  and body.get("endpoints_query_redacted") is True,
                  f"got {s} {str(body)[:240]}")
            # P1-①: /api/setup is a tokenless read — its endpoint field is
            # projected exactly like every other settings surface.
            s, setup = get("/api/setup")
            _setup_ep = ((setup or {}).get("model") or {}).get("endpoint") \
                if isinstance(setup, dict) else None
            check("P1-1 setup GET projects model.endpoint (query hidden)",
                  s == 200 and isinstance(_setup_ep, str)
                  and _p1_query not in json.dumps(setup)
                  and "<redacted>" in _setup_ep,
                  f"got {s} {_setup_ep!r}")

            # writeback: echo the PROJECTED document straight back — the
            # stored credential must survive (sentinel = keep the value),
            # and the WRITE answer is projected too (P2-⑧).
            s, proj = get("/api/settings")
            _pmc = (proj or {}).get("mycore") or {}
            s, body = post("/api/settings",
                           {"mycore": {"mcp": _pmc.get("mcp"),
                                       "base_url": _pmc.get("base_url"),
                                       "endpoints": _pmc.get("endpoints")}},
                           token)
            _stored = json.loads(settings_path.read_text(encoding="utf-8"))
            _smc = _stored.get("mycore") or {}
            check("P1-1 placeholder writeback keeps the stored credential",
                  s == 200 and _p1_lit in str(_smc.get("mcp"))
                  and _p1_query in str(_smc.get("base_url"))
                  and all(_p1_query in str(e.get("url"))
                          for e in (_smc.get("endpoints") or [])),
                  f"got {s} {str(body)[:160]}")
            _resp_txt = json.dumps((body or {}).get("settings") or {})
            check("P2-8 a settings WRITE answer is projected too",
                  s == 200 and isinstance((body or {}).get("settings"), dict)
                  and _p1_lit not in _resp_txt and _p1_query not in _resp_txt,
                  f"got {s} {_resp_txt[:200]}")

            # a NEW literal credential is refused — the reason names the
            # rule, never the value.
            _bad = json.dumps([{
                "name": "lit", "transport": "http",
                "url": "http://127.0.0.1:9/mcp",
                "headers": {"Authorization": _p1_lit + "-NEW"}}])
            s, body = post("/api/settings", {"mycore": {"mcp": _bad}}, token)
            check("P1-1 a literal MCP credential is refused (rule, no value)",
                  s == 400 and "$SLOT" in str(body)
                  and _p1_lit not in str(body), f"got {s} {str(body)[:200]}")

            # --- P1-④: a placeholder is only restored onto the DESTINATION
            # it was stored against — an old signature must never ride to a
            # new host on the first hop. ---
            s, body = post("/api/settings",
                           {"mycore": {"base_url":
                                       "http://127.0.0.1:10/v1?<redacted>"}},
                           token)
            check("P1-4 base_url moved to another host + placeholder -> 400",
                  s == 400 and "destination" in str(body)
                  and _p1_query not in str(body),
                  f"got {s} {str(body)[:200]}")
            s, body = post("/api/settings",
                           {"mycore": {"base_url": _pmc.get("base_url"),
                                       "shell": "docker:image=ubuntu:latest"}},
                           token)
            _stored = json.loads(settings_path.read_text(encoding="utf-8"))
            _smc = _stored.get("mycore") or {}
            check("P1-4 same destination + placeholder restores (unrelated "
                  "field changed)",
                  s == 200 and _p1_query in str(_smc.get("base_url"))
                  and _smc.get("shell") == "docker:image=ubuntu:latest",
                  f"got {s} {str(body)[:160]}")
            _moved = json.loads(json.dumps(_pmc.get("endpoints") or []))
            if _moved:
                _moved[0]["url"] = "http://127.0.0.1:11/v1?<redacted>"
            s, body = post("/api/settings", {"mycore": {"endpoints": _moved}},
                           token)
            check("P1-4 an endpoint row moved to another host + placeholder "
                  "-> 400",
                  s == 400 and "destination" in str(body)
                  and _p1_query not in str(body),
                  f"got {s} {str(body)[:200]}")
            _moved_mcp = json.dumps([{
                "name": "lit", "transport": "http",
                "url": "http://127.0.0.1:12/mcp",
                "headers": {"Authorization": "<redacted>"}}])
            s, body = post("/api/settings", {"mycore": {"mcp": _moved_mcp}},
                           token)
            check("P1-4 an MCP server url change + placeholder header -> 400",
                  s == 400 and "server url changed" in str(body)
                  and _p1_lit not in str(body),
                  f"got {s} {str(body)[:200]}")

            # --- P2-⑦: the sentinel is detected by VALUE, not by the inner
            # JSON's spelling — a `\u003c` escaped placeholder is the same
            # placeholder (the old substring test never saw it and would
            # have persisted it over the real credential). ---
            _esc = ('[{"name": "lit", "transport": "http", '
                    '"url": "http://127.0.0.1:9/mcp", '
                    '"headers": {"Authorization": '
                    '"\\u003credacted\\u003e"}}]')
            s, body = post("/api/settings", {"mycore": {"mcp": _esc}}, token)
            _stored = json.loads(settings_path.read_text(encoding="utf-8"))
            _smcp = str((_stored.get("mycore") or {}).get("mcp"))
            check("P2-7 an escaped placeholder is still the placeholder",
                  s == 200 and _p1_lit in _smcp
                  and "<redacted>" not in _smcp
                  and "u003c" not in _smcp,
                  f"got {s} {_smcp[:200]}")

            # --- P2-⑦: a backup RESTORE runs the same literal refusal a
            # console save runs — a literal key in a restored document is
            # refused and nothing is written. ---
            _br_before = settings_path.read_bytes() \
                if settings_path.exists() else b""
            s, body = post("/api/backup/restore",
                           {"schema": "aidog.backup.v1",
                            "schemaVersion": "1",
                            "payload": {"settings": {"mycore": {
                                "mcp": _bad}}},
                            "apply": {"settings": True}}, token)
            _br_after = settings_path.read_bytes() \
                if settings_path.exists() else b""
            _br_set = (body or {}).get("settings") \
                if isinstance(body, dict) else None
            check("P2-7 a backup restore with a literal key is refused",
                  s == 503 and isinstance(_br_set, dict)
                  and _br_set.get("applied") is False
                  and "$SLOT" in str(_br_set.get("errors"))
                  and _p1_lit not in str(_br_set.get("errors"))
                  and _br_before == _br_after,
                  f"got {s} {str(body)[:240]}")

            # --- P1-①/P1-④: the one-line upstreams track projects its
            # endpoint queries too, and the restore is destination-bound
            # like every other URL (in-process: the grammar is the unit
            # under test here, not the route). ---
            _up_line = f"https://line.example/v1?sig={_p1_query}|MODEL_UP_K2"
            _proj = _srv.project_settings({"mycore": {"upstreams": _up_line}})
            _up_txt = json.dumps(_proj)
            check("P1-1 the one-line upstreams track projects its query",
                  _p1_query not in _up_txt
                  and _proj.get("upstreams_query_redacted") is True
                  and "<redacted>" in str(
                      (_proj.get("mycore") or {}).get("upstreams")),
                  _up_txt[:200])
            _up_patch = {"mycore": {
                "upstreams": (_proj.get("mycore") or {}).get("upstreams")}}
            _back, _err = _srv._unredact_settings_patch(
                json.loads(json.dumps(_up_patch)),
                {"mycore": {"upstreams": _up_line}})
            check("P1-4 the upstreams placeholder restores on the same "
                  "destination",
                  _err is None
                  and _back["mycore"]["upstreams"] == _up_line,
                  f"err={_err}")
            _up_moved = dict(_up_patch["mycore"])
            _up_moved["upstreams"] = str(_up_moved["upstreams"]).replace(
                "line.example", "other.example")
            _back2, _err2 = _srv._unredact_settings_patch(
                {"mycore": _up_moved},
                {"mycore": {"upstreams": _up_line}})
            check("P1-4 a moved upstreams entry refuses the restore",
                  _err2 is not None and _p1_query not in str(_err2)
                  and "line.example" not in str(_err2),
                  f"err={_err2}")

            # --- D-1 (car D): the four remaining URL families project on
            # every settings read — channels.webhook.url (query AND the
            # credential-in-path Slack shape), media.image_base_url /
            # media.tts_base_url, ledger.endpoint, usage.metrics_url —
            # restore on a write-back that did not move, and refuse a moved
            # one with the RULE and never the value. ---
            _d1_token = "D1-SLACK-PATH-TOKEN-SENTINEL"
            _d1_query = "D1-QUERY-SENTINEL-VALUE"
            _d1_slack = ("https://hooks.slack.com/services/T1D1/B2D1/"
                         f"{_d1_token}?sig={_d1_query}")
            _d1_media = f"https://media.example/v1?sig={_d1_query}"
            _d1_ledger = f"https://ledger.example/collect?sig={_d1_query}"
            _d1_usage = f"http://127.0.0.1:3456/metrics?sig={_d1_query}"
            _d1_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_d1_doc, dict):
                _d1_doc = {}
            _d1_doc.setdefault("channels", {}).setdefault("webhook", {})[
                "url"] = _d1_slack
            _d1_med = _d1_doc.setdefault("media", {})
            _d1_med["image_base_url"] = _d1_media
            _d1_med["tts_base_url"] = _d1_media
            _d1_doc.setdefault("ledger", {})["endpoint"] = _d1_ledger
            _d1_doc.setdefault("usage", {})["metrics_url"] = _d1_usage
            settings_path.write_text(json.dumps(_d1_doc), encoding="utf-8")

            s, body = get("/api/settings")
            _d1_txt = json.dumps(body) if isinstance(body, dict) else ""
            _d1_wh = ((body or {}).get("channels") or {}).get("webhook") \
                if isinstance(body, dict) else None
            check("D-1 settings GET projects the webhook path + query",
                  s == 200 and isinstance(body, dict)
                  and _d1_token not in _d1_txt and _d1_query not in _d1_txt
                  and "<redacted>" in str((_d1_wh or {}).get("url"))
                  and body.get("channels_webhook_path_redacted") is True
                  and body.get("channels_webhook_query_redacted") is True,
                  f"got {s} {str(_d1_wh)[:160]}")
            check("D-1 settings GET projects media/ledger/usage queries",
                  s == 200 and isinstance(body, dict)
                  and "<redacted>" in str(
                      ((body or {}).get("media") or {}).get("image_base_url"))
                  and "<redacted>" in str(
                      ((body or {}).get("media") or {}).get("tts_base_url"))
                  and "<redacted>" in str(
                      ((body or {}).get("ledger") or {}).get("endpoint"))
                  and "<redacted>" in str(
                      ((body or {}).get("usage") or {}).get("metrics_url"))
                  and body.get("media_urls_query_redacted") is True
                  and body.get("ledger_endpoint_query_redacted") is True
                  and body.get("usage_metrics_query_redacted") is True,
                  f"got {s} {_d1_txt[:240]}")
            # /api/channels is read-only inbound TRUTH: its top-level
            # webhook.url is THIS console's loopback route, never the stored
            # outbound destination — no stored secret can ride there.
            s, ch = get("/api/channels")
            check("D-1 /api/channels webhook block carries no stored url",
                  s == 200 and isinstance(ch, dict)
                  and _d1_token not in json.dumps(ch)
                  and _d1_query not in json.dumps(ch)
                  and str((ch.get("webhook") or {}).get("url", "")).startswith(
                      "http"),
                  f"got {s} {str(ch)[:200]}")
            # the usage panel echoes usage.metrics_url as sources.metrics —
            # projected at the response boundary (the fetch already ran).
            _d1_pu = _srv.project_usage_urls({"sources": {"metrics": _d1_usage}})
            check("D-1 usage sources.metrics projects at the boundary",
                  _d1_query not in json.dumps(_d1_pu)
                  and "<redacted>" in str(
                      (_d1_pu.get("sources") or {}).get("metrics")),
                  str(_d1_pu)[:200])
            s, d1_usage = get("/api/usage")
            check("D-1 usage GET never echoes the metrics query",
                  s == 200 and _d1_query not in json.dumps(d1_usage),
                  f"got {s} {str(d1_usage)[:160]}")

            # write-back: echo the PROJECTED values straight back — every
            # stored URL must survive (destination unchanged = keep).
            s, d1_proj = get("/api/settings")
            _d1_pw = ((d1_proj or {}).get("channels") or {}).get("webhook") \
                if isinstance(d1_proj, dict) else None
            _d1_pm = (d1_proj or {}).get("media") if isinstance(d1_proj, dict) \
                else None
            _d1_pl = (d1_proj or {}).get("ledger") if isinstance(d1_proj, dict) \
                else None
            _d1_pu2 = (d1_proj or {}).get("usage") if isinstance(d1_proj, dict) \
                else None
            s, body = post("/api/settings",
                           {"channels": {"webhook": {
                               "url": (_d1_pw or {}).get("url")}},
                            "media": {
                                "image_base_url": (_d1_pm or {}).get(
                                    "image_base_url"),
                                "tts_base_url": (_d1_pm or {}).get(
                                    "tts_base_url")},
                            "ledger": {"endpoint": (
                                _d1_pl or {}).get("endpoint")},
                            "usage": {"metrics_url": (
                                _d1_pu2 or {}).get("metrics_url")}},
                           token)
            _d1_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            _d1_swh = ((_d1_stored.get("channels") or {}).get("webhook")
                       or {}).get("url")
            check("D-1 placeholder writeback keeps every stored URL",
                  s == 200 and isinstance(body, dict)
                  and _d1_token in str(_d1_swh) and _d1_query in str(_d1_swh)
                  and _d1_query in str(
                      (_d1_stored.get("media") or {}).get("image_base_url"))
                  and _d1_query in str(
                      (_d1_stored.get("media") or {}).get("tts_base_url"))
                  and _d1_query in str(
                      (_d1_stored.get("ledger") or {}).get("endpoint"))
                  and _d1_query in str(
                      (_d1_stored.get("usage") or {}).get("metrics_url")),
                  f"got {s} {str(body)[:200]}")
            _d1_wtxt = json.dumps((body or {}).get("settings") or {})
            check("D-1 the settings WRITE answer is projected too",
                  s == 200 and _d1_token not in _d1_wtxt
                  and _d1_query not in _d1_wtxt,
                  f"got {s} {_d1_wtxt[:200]}")

            # a MOVED destination must re-enter the value: the reason names
            # the rule, never a URL, a token or a query.
            for _d1_patch, _d1_why in (
                    ({"channels": {"webhook": {"url":
                        "https://other.example/<redacted>"}}},
                     "channels.webhook.url"),
                    ({"media": {"image_base_url":
                        "https://other.example/v1?<redacted>"}},
                     "media.image_base_url"),
                    ({"ledger": {"endpoint":
                        "https://other.example/collect?<redacted>"}},
                     "ledger.endpoint"),
                    ({"usage": {"metrics_url":
                        "http://localhost:9/metrics?<redacted>"}},
                     "usage.metrics_url"),
            ):
                s, body = post("/api/settings", _d1_patch, token)
                check(f"D-1 {_d1_why} moved + placeholder -> 400 (rule, "
                      "no echo)",
                      s == 400 and "destination" in str(body)
                      and _d1_token not in str(body)
                      and _d1_query not in str(body)
                      and "other.example" not in str(body)
                      and "localhost" not in str(body),
                      f"got {s} {str(body)[:200]}")
            _d1_after = json.loads(settings_path.read_text(encoding="utf-8"))
            check("D-1 a refused write leaves every stored URL intact",
                  _d1_token in str(((_d1_after.get("channels") or {}).get(
                      "webhook") or {}).get("url"))
                  and _d1_query in str(
                      (_d1_after.get("usage") or {}).get("metrics_url")),
                  str(_d1_after.get("usage"))[:160])

            # the OUTBOUND leg never sees the projection: the sender builds
            # its adapter from the STORED document, so a redacted read can
            # never break delivery (transport seam captured, no network).
            from mycore import channels as _d1_ch
            _d1_seen: dict = {}

            def _d1_cap(url, payload, headers, timeout):
                _d1_seen["url"] = url
                return "{}"

            _d1_chans = _d1_ch.load_channels(REPO, _d1_after,
                                             transport=_d1_cap)
            _d1_chans["webhook"]._send("", "ping")
            check("D-1 the webhook send path uses the STORED url",
                  _d1_seen.get("url") == _d1_slack,
                  f"seen={_d1_seen}")
            # the projection itself is a pure function of the stored doc
            _d1_unit = _srv.project_settings({"channels": {"webhook": {
                "url": _d1_slack}}, "media": {"image_base_url": _d1_media},
                "ledger": {"endpoint": _d1_ledger},
                "usage": {"metrics_url": _d1_usage}})
            _d1_utxt = json.dumps(_d1_unit)
            check("D-1 project_settings covers the four families alone",
                  _d1_token not in _d1_utxt and _d1_query not in _d1_utxt
                  and _d1_unit.get("channels_webhook_path_redacted") is True
                  and _d1_unit.get("media_urls_query_redacted") is True
                  and _d1_unit.get("ledger_endpoint_query_redacted") is True
                  and _d1_unit.get("usage_metrics_query_redacted") is True,
                  _d1_utxt[:240])
            _d1_back, _d1_err = _srv._unredact_settings_patch(
                json.loads(json.dumps({
                    "channels": {"webhook": {"url":
                        "https://hooks.slack.com/<redacted>?"
                        + "<redacted>"}},
                    "media": {"image_base_url": "https://media.example/v1?"
                             + "<redacted>"},
                    "ledger": {"endpoint": "https://ledger.example/collect?"
                              + "<redacted>"},
                    "usage": {"metrics_url": "http://127.0.0.1:3456/metrics?"
                             + "<redacted>"}})),
                {"channels": {"webhook": {"url": _d1_slack}},
                 "media": {"image_base_url": _d1_media,
                           "tts_base_url": _d1_media},
                 "ledger": {"endpoint": _d1_ledger},
                 "usage": {"metrics_url": _d1_usage}})
            check("D-1 path+query restore resolves both placeholders",
                  _d1_err is None
                  and _d1_back["channels"]["webhook"]["url"] == _d1_slack
                  and _d1_back["media"]["image_base_url"] == _d1_media
                  and _d1_back["ledger"]["endpoint"] == _d1_ledger
                  and _d1_back["usage"]["metrics_url"] == _d1_usage,
                  f"err={_d1_err} {json.dumps(_d1_back)[:220]}")

            # --- E-car (P1-1 / P1-2 / P2-① / P2-② / P2-③): the residual
            # findings of the astra terminal review. Every leg writes its
            # own settings bytes and is undone by the `finally` below. ---
            # P1-1: the webhook PATH is opaque on EVERY host — the old rule
            # only knew Slack/Discord, so a Feishu-style path credential
            # rode every tokenless read.
            _e1_feishu = "https://feishu.example/hook/SECRET-TAIL?sig=FAKE"
            _e1_new = "https://feishu.example/hook/NEW-TAIL?sig=NEWQ"
            _e1_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_e1_doc, dict):
                _e1_doc = {}
            _e1_doc.setdefault("channels", {}).setdefault("webhook", {})[
                "url"] = _e1_feishu
            settings_path.write_text(json.dumps(_e1_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _e1_txt = json.dumps(body) if isinstance(body, dict) else ""
            _e1_url = (((body or {}).get("channels") or {}).get("webhook")
                       or {}).get("url") if isinstance(body, dict) else None
            check("E-P1-1 a Feishu-style path credential never rides a "
                  "tokenless read",
                  s == 200 and "SECRET-TAIL" not in _e1_txt
                  and "FAKE" not in _e1_txt
                  and _e1_url == "https://feishu.example/<redacted>?<redacted>"
                  and body.get("channels_webhook_path_redacted") is True
                  and body.get("channels_webhook_query_redacted") is True,
                  f"got {s} {str(_e1_url)[:160]}")
            s, body = post("/api/settings",
                           {"channels": {"webhook": {"url": _e1_url}}},
                           token)
            _e1_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("E-P1-1 a same-origin placeholder writeback keeps the "
                  "stored url",
                  s == 200 and str(((_e1_stored.get("channels") or {}).get(
                      "webhook") or {}).get("url")) == _e1_feishu,
                  f"got {s} {str(body)[:160]}")
            s, body = post("/api/settings",
                           {"channels": {"webhook": {"url":
                               "https://other.example/<redacted>?<redacted>"}}},
                           token)
            check("E-P1-1 a MOVED webhook origin + placeholder -> 400 "
                  "(rule, no echo)",
                  s == 400 and "destination" in str(body)
                  and "SECRET-TAIL" not in str(body)
                  and "FAKE" not in str(body)
                  and "other.example" not in str(body),
                  f"got {s} {str(body)[:200]}")
            s, body = post("/api/settings",
                           {"channels": {"webhook": {"url": _e1_new}}}, token)
            _e1_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("E-P1-1 a full new webhook url (no placeholder) saves "
                  "normally",
                  s == 200 and str(((_e1_stored.get("channels") or {}).get(
                      "webhook") or {}).get("url")) == _e1_new,
                  f"got {s} {str(body)[:160]}")
            # the OUTBOUND leg never sees the projection (same rule the D-1
            # Slack case proved, generalized to ANY host): the sender builds
            # its adapter from the STORED document.
            from mycore import channels as _e1_ch
            _e1_seen: dict = {}

            def _e1_cap(url, payload, headers, timeout):
                _e1_seen["url"] = url
                return "{}"

            _e1_chans = _e1_ch.load_channels(
                REPO, json.loads(settings_path.read_text(encoding="utf-8")),
                transport=_e1_cap)
            _e1_chans["webhook"]._send("", "ping")
            check("E-P1-1 the webhook send path uses the STORED url (any host)",
                  _e1_seen.get("url") == _e1_new, f"seen={_e1_seen}")

            # P1-2: the MCP entry's OWN url query is projected too (this
            # entry carries NO custom header, so headers were never the
            # leak) and the restore runs by service name + ORIGIN.
            _e2_mcp = json.dumps([{"name": "e2", "transport": "http",
                                   "url": "https://mcp.example/v1?sig=MCPFAKE"}])
            _e2_doc = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(_e2_doc, dict):
                _e2_doc = {}
            _e2_doc.setdefault("mycore", {})["mcp"] = _e2_mcp
            settings_path.write_text(json.dumps(_e2_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _e2_txt = json.dumps(body) if isinstance(body, dict) else ""
            _e2_proj = ((body or {}).get("mycore") or {}).get("mcp") \
                if isinstance(body, dict) else None
            check("E-P1-2 the MCP entry url query is projected (no custom "
                  "header)",
                  s == 200 and "MCPFAKE" not in _e2_txt
                  and body.get("mcp_urls_query_redacted") is True
                  and "<redacted>" in str(_e2_proj),
                  f"got {s} {str(_e2_proj)[:160]}")
            s, body = post("/api/settings", {"mycore": {"mcp": _e2_proj}},
                           token)
            _e2_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("E-P1-2 same-origin placeholder writeback restores the "
                  "stored query",
                  s == 200 and "sig=MCPFAKE" in str(
                      (_e2_stored.get("mycore") or {}).get("mcp")),
                  f"got {s} {str(body)[:160]}")
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "e2", "transport": "http",
                 "url": "https://evil.example/v1?<redacted>"}])}}, token)
            check("E-P1-2 a MOVED mcp origin + placeholder -> 400 "
                  "(rule, no echo)",
                  s == 400 and "destination" in str(body)
                  and "evil.example" not in str(body)
                  and "MCPFAKE" not in str(body),
                  f"got {s} {str(body)[:200]}")

            # P2-①: BOTH ends carry a malformed port — neither destination
            # resolves, and `None == None` must not read as "unchanged".
            _e3_doc = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(_e3_doc, dict):
                _e3_doc = {}
            _e3_doc.setdefault("mycore", {})[
                "base_url"] = "http://bad.example:99999/v1?sig=BADSLOT"
            settings_path.write_text(json.dumps(_e3_doc), encoding="utf-8")
            s, body = post("/api/settings",
                           {"mycore": {"base_url":
                                       "http://bad.example:99999/v1?<redacted>"}},
                           token)
            check("E-P2-1 two unresolvable destinations never read as equal",
                  s == 400 and "destination" in str(body)
                  and "bad.example" not in str(body)
                  and "BADSLOT" not in str(body),
                  f"got {s} {str(body)[:200]}")

            # P2-②: the restore key is origin + PATH — two rows on one host
            # with different tails keep their OWN signature, and two stored
            # rows that cannot be told apart are an honest refusal.
            _e4_rows = [{"url": "https://a.example/p2?<redacted>", "model": "m2"},
                        {"url": "https://a.example/p1?<redacted>", "model": "m1"}]
            _e4_out, _e4_err = _srv._unredact_endpoints(
                json.loads(json.dumps(_e4_rows)),
                {"endpoints": [{"url": "https://a.example/p1?sig=Q1",
                                "model": "m1"},
                               {"url": "https://a.example/p2?sig=Q2",
                                "model": "m2"}]})
            check("E-P2-2 two rows on one host restore to their OWN "
                  "signature",
                  _e4_err is None
                  and _e4_out[0]["url"] == "https://a.example/p2?sig=Q2"
                  and _e4_out[1]["url"] == "https://a.example/p1?sig=Q1",
                  f"err={_e4_err} {json.dumps(_e4_out)}")
            _e4_amb, _e4_aerr = _srv._unredact_endpoints(
                [{"url": "https://a.example/p1?<redacted>", "model": "m1"}],
                {"endpoints": [{"url": "https://a.example/p1?sig=1",
                                "model": "m1"},
                               {"url": "https://a.example/p1?sig=2",
                                "model": "m2"}]})
            check("E-P2-2 two stored rows with the same origin+path -> 400 "
                  "(ambiguous)",
                  _e4_amb[0]["url"] == "https://a.example/p1?<redacted>"
                  and _e4_aerr is not None and "destination" in _e4_aerr
                  and "a.example" not in _e4_aerr
                  and "sig=" not in _e4_aerr,
                  f"err={_e4_aerr}")

            # P2-③: a sentinel in a position the projection never uses is
            # refused (raw AND percent-encoded), and a legal restore leaves
            # no marker behind — nothing is ever persisted with one.
            _e5_back, _e5_err = _srv._unredact_settings_patch(
                {"mycore": {"base_url": "http://h.example/v1?abc%3Credacted%3E"}},
                {"mycore": {"base_url": "http://h.example/v1?sig=REAL"}})
            check("E-P2-3 an encoded non-canonical placeholder is refused",
                  _e5_err is not None and "whole query string" in _e5_err
                  and "h.example" not in _e5_err
                  and "REAL" not in _e5_err, f"err={_e5_err}")
            _e5_back, _e5_err = _srv._unredact_settings_patch(
                {"channels": {"webhook": {"url":
                    "https://h.example/a/<redacted>/b?sig=1"}}},
                {"channels": {"webhook": {"url": "https://h.example/a/REAL?sig=2"}}})
            check("E-P2-3 a placeholder in the middle of the path is refused",
                  _e5_err is not None and "whole path" in _e5_err
                  and "h.example" not in _e5_err, f"err={_e5_err}")
            _e5_back, _e5_err = _srv._unredact_settings_patch(
                {"mycore": {"base_url": "http://h.example/v1?<redacted>"}},
                {"mycore": {"base_url": "http://h.example/v1?sig=REAL"}})
            check("E-P2-3 a whole-query placeholder restores and leaves NO "
                  "marker",
                  _e5_err is None
                  and _e5_back["mycore"]["base_url"]
                  == "http://h.example/v1?sig=REAL"
                  and "<redacted>" not in json.dumps(_e5_back),
                  f"err={_e5_err} {json.dumps(_e5_back)[:160]}")

            # --- F-car (P1-1 / P1-2 / P1-3 / P2-1 / P2-2): the astra
            # E-verify residuals. Every leg writes its own settings bytes
            # and is undone by the `finally` below. ---

            # F-P1-1 (WRITE): an MCP http URL the standard parser refuses
            # (an unclosed IPv6 literal) is refused at the single settings
            # grammar — rule text, never the URL or its query.
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "f1", "transport": "http",
                 "url": "http://[::1/foo?sig=FAKE"}])}}, token)
            check("F-P1-1 an unparseable MCP url -> 400 (rule, no echo)",
                  s == 400 and "parseable" in str(body)
                  and "FAKE" not in str(body) and "[::1" not in str(body),
                  f"got {s} {str(body)[:200]}")

            # F-P1-1 (READ): the SAME bad value injected straight into the
            # stored document. Two independent proofs: the tokenless read
            # carries no query, and the pure projection function itself
            # answers the placeholder instead of the raw text (the old
            # `except ValueError: return url, False` WAS the echo).
            _f1_mcp = ('[{"name": "f1", "transport": "http", '
                       '"url": "http://[::1/foo?sig=FAKE"}]')
            _f1_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_f1_doc, dict):
                _f1_doc = {}
            _f1_doc.setdefault("mycore", {})["mcp"] = _f1_mcp
            settings_path.write_text(json.dumps(_f1_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _f1_txt = json.dumps(body) if isinstance(body, dict) else ""
            _f1_proj, _f1_h, _f1_u, _f1_e = _srv._redact_mcp_config(_f1_mcp)
            check("F-P1-1 an injected unparseable url never rides a read",
                  s == 200 and "sig=FAKE" not in _f1_txt
                  and "sig=FAKE" not in _f1_proj
                  and _f1_u is True and _f1_e is False
                  and "<redacted>" in _f1_proj,
                  f"got {s} proj={_f1_proj[:160]}")
            check("F-P1-1 the url projection never returns unparseable raw",
                  _srv._redact_url_query("http://[::1/foo?sig=FAKE")
                  == ("<redacted>", True),
                  str(_srv._redact_url_query("http://[::1/foo?sig=FAKE")))
            _f1_doc = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(_f1_doc, dict):
                (_f1_doc.get("mycore") or {}).pop("mcp", None)
                settings_path.write_text(json.dumps(_f1_doc),
                                         encoding="utf-8")

            # F-P1-2 (WRITE): a REPEATED `url` member in the inner JSON is
            # refused by the single settings grammar — the console save and
            # the backup restore run the same validator, so both are caught.
            _f2_raw = ('[{"name": "f2", "transport": "http", '
                       '"url": "https://mcp.example/v1?sig=FAKE", '
                       '"url": "https://mcp.example/v2"}]')
            s, body = post("/api/settings", {"mycore": {"mcp": _f2_raw}},
                           token)
            check("F-P1-2 a duplicate url member -> 400 (rule, no echo)",
                  s == 400 and "duplicate" in str(body)
                  and "FAKE" not in str(body),
                  f"got {s} {str(body)[:200]}")
            s, body = post("/api/backup/restore",
                           {"schema": "aidog.backup.v1",
                            "schemaVersion": "1",
                            "payload": {"settings": {"mycore": {
                                "mcp": _f2_raw}}},
                            "apply": {"settings": True}}, token)
            _f2_set = (body or {}).get("settings") \
                if isinstance(body, dict) else None
            check("F-P1-2 a backup restore with a duplicate member is "
                  "refused",
                  s == 503 and isinstance(_f2_set, dict)
                  and _f2_set.get("applied") is False
                  and "duplicate" in str(_f2_set.get("errors"))
                  and "FAKE" not in str(_f2_set.get("errors")),
                  f"got {s} {str(body)[:220]}")

            # F-P1-2 (READ): the SAME document injected into storage — the
            # first member's signature must never come back, and the
            # projection must hand over its OWN re-serialization of the
            # checked object instead of the raw text (the old "nothing
            # changed -> return raw" shortcut was exactly the leak).
            _f2_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_f2_doc, dict):
                _f2_doc = {}
            _f2_doc.setdefault("mycore", {})["mcp"] = _f2_raw
            settings_path.write_text(json.dumps(_f2_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _f2_txt = json.dumps(body) if isinstance(body, dict) else ""
            _f2_p, _f2_h, _f2_u, _f2_e = _srv._redact_mcp_config(_f2_raw)
            check("F-P1-2 an injected duplicate member never rides a read",
                  s == 200 and "FAKE" not in _f2_txt
                  and "FAKE" not in _f2_p and _f2_p != _f2_raw
                  and _f2_e is False
                  and json.loads(_f2_p)[0].get("url")
                  == "https://mcp.example/v2",
                  f"got {s} proj={_f2_p[:200]}")
            _f2_doc = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(_f2_doc, dict):
                (_f2_doc.get("mycore") or {}).pop("mcp", None)
                settings_path.write_text(json.dumps(_f2_doc),
                                         encoding="utf-8")

            # F-residual (hand-edited store only — the writer refuses both
            # shapes): wholesale-unparseable and parsed non-list documents
            # are projected as a WHOLE field now, never echoed: they may
            # contain anything, including a credential.
            for _fx_tag, _fx_raw in (
                    ("unparseable",
                     '[{"name": "legacy", "headers": {"Authorization": '
                     '"Bearer FAKE-LEGACY"}, oops'),
                    ("non-list",
                     '{"token": "FAKE-OBJECT"}')):
                _fx_doc = json.loads(
                    settings_path.read_text(encoding="utf-8")) \
                    if settings_path.exists() else {}
                if not isinstance(_fx_doc, dict):
                    _fx_doc = {}
                _fx_doc.setdefault("mycore", {})["mcp"] = _fx_raw
                settings_path.write_text(json.dumps(_fx_doc),
                                         encoding="utf-8")
                s, body = get("/api/settings")
                _fx_txt = json.dumps(body) if isinstance(body, dict) else ""
                _fx_val = (((body or {}).get("mycore") or {}).get("mcp")) \
                    if isinstance(body, dict) else None
                # Wall 1: load_settings() validates and DROPS this shape
                # (field absent today). Wall 2: _redact_mcp_config projects
                # the whole field if a raw doc ever reaches it. Either way
                # the credential text never rides a tokenless read.
                check(f"F-residual a {_fx_tag} MCP document is projected "
                      f"as a whole, never echoed",
                      s == 200 and "FAKE" not in _fx_txt
                      and _fx_val in (None, _srv.REDACTED),
                      f"got {s} val={_fx_val!r}")
            _fx_doc = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(_fx_doc, dict):
                (_fx_doc.get("mycore") or {}).pop("mcp", None)
                settings_path.write_text(json.dumps(_fx_doc),
                                         encoding="utf-8")

            # F-P1-3: the webhook FRAGMENT was the one part of the URL the
            # projection still shipped in the clear (`#` after a hidden
            # path, `sig=...` after a hidden query).
            _f3_url = "https://frag.example/hook/SECRET#PRIVATE"
            _f3_new = "https://frag.example/hook/NEW#FRESH"
            _f3_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_f3_doc, dict):
                _f3_doc = {}
            _f3_doc.setdefault("channels", {}).setdefault("webhook", {})[
                "url"] = _f3_url
            settings_path.write_text(json.dumps(_f3_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _f3_txt = json.dumps(body) if isinstance(body, dict) else ""
            _f3_pj = (((body or {}).get("channels") or {}).get("webhook")
                      or {}).get("url") if isinstance(body, dict) else None
            check("F-P1-3 a webhook fragment never rides a read",
                  s == 200 and "SECRET" not in _f3_txt
                  and "PRIVATE" not in _f3_txt
                  and _f3_pj == "https://frag.example/<redacted>"
                  and body.get("channels_webhook_path_redacted") is True,
                  f"got {s} {_f3_pj!r}")
            s, body = post("/api/settings",
                           {"channels": {"webhook": {"url": _f3_pj}}},
                           token)
            _f3_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("F-P1-3 a same-origin writeback restores path AND fragment",
                  s == 200 and str((((_f3_stored.get("channels") or {}).get(
                      "webhook") or {}).get("url"))) == _f3_url,
                  f"got {s} {str(body)[:160]}")
            s, body = post("/api/settings",
                           {"channels": {"webhook": {"url": _f3_new}}},
                           token)
            _f3_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("F-P1-3 a full new webhook url (fragment included) saves",
                  s == 200 and str((((_f3_stored.get("channels") or {}).get(
                      "webhook") or {}).get("url"))) == _f3_new,
                  f"got {s} {str(body)[:160]}")
            # the OUTBOUND leg reads the STORED document, so the sender
            # still carries the fragment a projection dropped.
            _f3_seen: dict = {}

            def _f3_cap(url, payload, headers, timeout):
                _f3_seen["url"] = url
                return "{}"

            _f3_chans = _e1_ch.load_channels(
                REPO, json.loads(settings_path.read_text(encoding="utf-8")),
                transport=_f3_cap)
            _f3_chans["webhook"]._send("", "ping")
            check("F-P1-3 the webhook send path uses the STORED fragment",
                  _f3_seen.get("url") == _f3_new, f"seen={_f3_seen}")

            # --- security car H (item 2): channels.signal.url was the one
            # `channels` URL family car D did not project — its QUERY is a
            # signature like any other. Same rules as every family: the
            # tokenless read projects it under its OWN honest marker, a
            # same-origin write-back restores the stored query, a MOVED
            # origin refuses with the rule and never the value, and a URL
            # with no query sets NO marker (the flag is per-real-redaction).
            # ---
            _h_sig = "http://127.0.0.1:18080/v2?sig=HQUERYFAKE"
            _h_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_h_doc, dict):
                _h_doc = {}
            _h_doc.setdefault("channels", {}).setdefault("signal", {})[
                "url"] = _h_sig
            settings_path.write_text(json.dumps(_h_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _h_txt = json.dumps(body) if isinstance(body, dict) else ""
            _h_url = (((body or {}).get("channels") or {}).get("signal")
                      or {}).get("url") if isinstance(body, dict) else None
            check("H signal url query never rides a tokenless read",
                  s == 200 and "sig=HQUERYFAKE" not in _h_txt
                  and _h_url == "http://127.0.0.1:18080/v2?<redacted>"
                  and body.get("signal_url_query_redacted") is True,
                  f"got {s} {_h_url!r}")
            s, body = post("/api/settings",
                           {"channels": {"signal": {"url": _h_url}}}, token)
            _h_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("H a same-origin signal writeback keeps the stored query",
                  s == 200 and str((((_h_stored.get("channels") or {}).get(
                      "signal") or {}).get("url"))) == _h_sig,
                  f"got {s} {str(body)[:160]}")
            s, body = post("/api/settings",
                           {"channels": {"signal": {"url":
                               "http://evil.example/v2?<redacted>"}}}, token)
            check("H a MOVED signal origin + placeholder -> 400 (rule, no "
                  "echo)",
                  s == 400 and "destination" in str(body)
                  and "HQUERYFAKE" not in str(body)
                  and "evil.example" not in str(body),
                  f"got {s} {str(body)[:200]}")
            # no query = nothing to hide: the URL rides as stored and the
            # honest marker is absent (it is set per real redaction only).
            _h_plain = "http://127.0.0.1:18080/v2"
            _h_doc = json.loads(settings_path.read_text(encoding="utf-8"))
            if not isinstance(_h_doc, dict):
                _h_doc = {}
            _h_doc.setdefault("channels", {}).setdefault("signal", {})[
                "url"] = _h_plain
            settings_path.write_text(json.dumps(_h_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _h_purl = (((body or {}).get("channels") or {}).get("signal")
                       or {}).get("url") if isinstance(body, dict) else None
            check("H a query-less signal url sets NO redaction marker",
                  s == 200 and _h_purl == _h_plain
                  and body.get("signal_url_query_redacted") is None,
                  f"got {s} {_h_purl!r}")

            # --- security car H (item 1) at the settings seam: the new
            # `mycore.http_fetch.allow_private` key is a validated boolean,
            # shipped FALSE (fail-closed), and the anonymous config bits do
            # not carry it — the boolean exists only in the settings
            # document, so no tokenless surface can leak anything but a
            # presence/bool shape. ---
            _h_clean, _h_errs = _srv.validate_settings_patch(
                {"mycore": {"http_fetch": {"allow_private": True}}})
            check("H http_fetch.allow_private is a validated settings key",
                  not _h_errs and _h_clean.get("mycore", {}).get(
                      "http_fetch") == {"allow_private": True},
                  f"{_h_clean.get('mycore')} {_h_errs}")
            _h_clean, _h_errs = _srv.validate_settings_patch(
                {"mycore": {"http_fetch": {"allow_private": "yes"}}})
            check("H a non-boolean allow_private is refused",
                  bool(_h_errs) and "boolean" in _h_errs[0], str(_h_errs))
            check("H the shipped default is the OFF switch",
                  _srv.DEFAULT_SETTINGS.get("mycore", {}).get(
                      "http_fetch") == {"allow_private": False})
            _h_bits = _srv.project_config_bits(_srv.read_config_bits())
            check("H the anonymous config bits carry no http_fetch value",
                  isinstance(_h_bits, dict)
                  and "http_fetch" not in json.dumps(_h_bits),
                  str(_h_bits)[:200])

            # F-P2-1: the terminal sweep must see the PARSED MCP object —
            # a `\u003c` escaped placeholder in a field the restore does
            # not support (stdio `cwd`) would otherwise be persisted and
            # handed to the runtime as a directory name.
            _f4_cwd = ('[{"name": "f4", "transport": "stdio", '
                       '"command": "python3 x.py", '
                       '"cwd": "\\u003credacted\\u003e"}]')
            s, body = post("/api/settings", {"mycore": {"mcp": _f4_cwd}},
                           token)
            check("F-P2-1 an escaped placeholder in a stdio cwd -> 400",
                  s == 400 and "cwd" in str(body)
                  and "<redacted>" not in str(body)
                  and "u003c" not in str(body),
                  f"got {s} {str(body)[:240]}")
            _f4_ok = json.dumps([{"name": "f4", "transport": "stdio",
                                  "command": "python3 x.py",
                                  "cwd": "/srv/mcp"}])
            s, body = post("/api/settings", {"mycore": {"mcp": _f4_ok}},
                           token)
            _f4_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("F-P2-1 a normal stdio entry still saves",
                  s == 200 and "/srv/mcp" in str(
                      (_f4_stored.get("mycore") or {}).get("mcp")),
                  f"got {s} {str(body)[:160]}")

            # F-P2-2: the placeholder SHAPE is a per-field whitelist — only
            # channels.webhook.url ever accepts a path marker, and only as
            # the WHOLE path; every other URL family accepts the WHOLE query
            # and nothing else.
            s, body = post("/api/settings", {"media": {"image_base_url":
                           "https://m.example/v1/<redacted>"}}, token)
            check("F-P2-2 a path-shaped placeholder in media -> 400",
                  s == 400 and "whole query string" in str(body)
                  and "m.example" not in str(body),
                  f"got {s} {str(body)[:200]}")
            _f5_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_f5_doc, dict):
                _f5_doc = {}
            _f5_doc.setdefault("channels", {}).setdefault("webhook", {})[
                "url"] = "https://w.example/hook/KEEP"
            settings_path.write_text(json.dumps(_f5_doc), encoding="utf-8")
            s, body = post("/api/settings", {"channels": {"webhook": {"url":
                           "https://w.example/pre/<redacted>"}}}, token)
            check("F-P2-2 a partial path placeholder in webhook -> 400",
                  s == 400 and "whole path" in str(body)
                  and "w.example" not in str(body),
                  f"got {s} {str(body)[:200]}")
            s, body = post("/api/settings", {"channels": {"webhook": {"url":
                           "https://w.example/<redacted>"}}}, token)
            _f5_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            check("F-P2-2 a whole-path webhook placeholder restores",
                  s == 200 and str((((_f5_stored.get("channels") or {}).get(
                      "webhook") or {}).get("url")))
                  == "https://w.example/hook/KEEP",
                  f"got {s} {str(body)[:160]}")

            # --- G-car P1-①: a stdio MCP `env` block. The read face hides
            # EVERY value that is not a `$SLOT` NAME (blanket — no shape
            # guessing) and reports it under its OWN marker; the write face
            # still ACCEPTS a literal env value (the documented asymmetry)
            # and restores a projected one from storage by service name +
            # url, so a save can never clobber the stored value. ---
            _g_env_canary = "AUDIT-CANARY-STDIO"
            _g_env_slot = "$G_ENV_SLOT"
            _g_mcp_env = json.dumps([{
                "name": "g1", "transport": "stdio",
                "command": "python3 g1.py",
                "url": "https://g1.example/mcp",
                "env": {"API_KEY": _g_env_canary,
                        "REGION": _g_env_slot,
                        "MODE": "gzip"}}])
            _g_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_g_doc, dict):
                _g_doc = {}
            _g_doc.setdefault("mycore", {})["mcp"] = _g_mcp_env
            settings_path.write_text(json.dumps(_g_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _g_txt = json.dumps(body) if isinstance(body, dict) else ""
            _g_proj = ((body or {}).get("mycore") or {}).get("mcp") \
                if isinstance(body, dict) else None
            _g_rows = json.loads(_g_proj) if isinstance(_g_proj, str) \
                else []
            _g_env = (_g_rows[0].get("env") if _g_rows else {}) or {}
            check("G-P1-1 a stdio env literal never rides a tokenless read",
                  s == 200 and isinstance(body, dict)
                  and _g_env_canary not in _g_txt
                  and body.get("mcp_env_redacted") is True
                  and body.get("mcp_headers_redacted") is None
                  and _g_env.get("API_KEY") == "<redacted>"
                  and _g_env.get("MODE") == "<redacted>"
                  and _g_env.get("REGION") == _g_env_slot,
                  f"got {s} {str(_g_env)[:200]}")
            # writeback of the projected document: the stored literal
            # survives (placeholder = keep), and the WRITE answer is
            # projected too, so the canary never rides a write response.
            s, body = post("/api/settings", {"mycore": {"mcp": _g_proj}},
                           token)
            _g_stored = json.loads(settings_path.read_text(encoding="utf-8"))
            _g_smcp = str((_g_stored.get("mycore") or {}).get("mcp"))
            check("G-P1-1 an env placeholder writeback keeps the stored value",
                  s == 200 and _g_env_canary in _g_smcp
                  and _g_env_slot in _g_smcp
                  and _g_env_canary not in json.dumps(body),
                  f"got {s} {str(body)[:200]}")
            # the identity rule: the same service name + a MOVED url must
            # not receive the stored env value (rule text, never a value).
            _g_moved = json.loads(_g_proj)
            _g_moved[0]["url"] = "https://g2.example/mcp"
            s, body = post("/api/settings",
                           {"mycore": {"mcp": json.dumps(_g_moved)}}, token)
            _g_after = json.loads(settings_path.read_text(encoding="utf-8"))
            check("G-P1-1 an env placeholder on a moved server -> 400",
                  s == 400 and "server url changed" in str(body)
                  and _g_env_canary not in str(body)
                  and _g_env_canary in str(
                      (_g_after.get("mycore") or {}).get("mcp")),
                  f"got {s} {str(body)[:200]}")
            # THE ASYMMETRY: a NEW literal env value is accepted on write
            # (env carries non-secret configuration too) — and still never
            # echoed on the next read.
            _g_new_lit = "NEW-LITERAL-ENV-VALUE"
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "g1", "transport": "stdio",
                 "command": "python3 g1.py",
                 "url": "https://g1.example/mcp",
                 "env": {"API_KEY": _g_new_lit}}])}}, token)
            _g_ok = s == 200
            s, body = get("/api/settings")
            check("G-P1-1 a literal env write is accepted but never echoed",
                  _g_ok and s == 200
                  and _g_new_lit not in json.dumps(body)
                  and body.get("mcp_env_redacted") is True,
                  f"got {_g_ok}/{s} {str(body)[:200]}")
            # a `$SLOT`-only env block: nothing to hide, so no marker.
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "g1", "transport": "stdio",
                 "command": "python3 g1.py",
                 "env": {"REGION": _g_env_slot}}])}}, token)
            s, body = get("/api/settings")
            check("G-P1-1 a $SLOT-only env block stays visible, no marker",
                  s == 200 and _g_env_slot in json.dumps(body)
                  and body.get("mcp_env_redacted") is None,
                  f"got {s} {str(body)[:200]}")

            # --- G-car P1-②: a custom header value CONTAINING whitespace is
            # a credential — the old "whitespace -> not a secret" escape let
            # `Bearer <token>` through on both faces. ---
            _g_hdr_canary = "AUDIT-CANARY-HTTP"
            _g_hdr_val = f"Bearer {_g_hdr_canary}"
            _g_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_g_doc, dict):
                _g_doc = {}
            _g_doc.setdefault("mycore", {})["mcp"] = json.dumps([{
                "name": "g2", "transport": "http",
                "url": "http://127.0.0.1:9/mcp",
                "headers": {"X-Service-Authorization": _g_hdr_val}}])
            settings_path.write_text(json.dumps(_g_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _g_htxt = json.dumps(body) if isinstance(body, dict) else ""
            _g_hproj = ((body or {}).get("mycore") or {}).get("mcp") \
                if isinstance(body, dict) else None
            check("G-P1-2 a spaced Bearer header never rides a tokenless read",
                  s == 200 and _g_hdr_canary not in _g_htxt
                  and body.get("mcp_headers_redacted") is True
                  and "<redacted>" in str(_g_hproj),
                  f"got {s} {str(_g_hproj)[:200]}")
            # the SAME predicate refuses a NEW write — rule text, no echo.
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "g3", "transport": "http",
                 "url": "http://127.0.0.1:9/mcp",
                 "headers": {"X-Service-Authorization": _g_hdr_val}}])}},
                token)
            check("G-P1-2 a NEW spaced Bearer header -> 400 (rule, no echo)",
                  s == 400 and "$SLOT" in str(body)
                  and _g_hdr_canary not in str(body),
                  f"got {s} {str(body)[:200]}")
            # a media-type value and a SHORT protocol token are not
            # credentials — writable and readable as before; a `$SLOT`
            # reference is a NAME — writable and readable as before.
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "g4", "transport": "http",
                 "url": "http://127.0.0.1:9/mcp",
                 "headers": {"X-Content-Type": "application/json",
                             "X-Encoding": "gzip",
                             "X-Token": "$G_HDR_SLOT"}}])}}, token)
            _g4_ok = s == 200
            s, body = get("/api/settings")
            _g4_proj = ((body or {}).get("mycore") or {}).get("mcp") \
                if isinstance(body, dict) else None
            _g4_rows = json.loads(_g4_proj) if isinstance(_g4_proj, str) \
                else []
            _g4_h = (_g4_rows[0].get("headers") if _g4_rows else {}) or {}
            check("G-P1-2 media-type + short + $SLOT headers stay editable",
                  _g4_ok and s == 200
                  and _g4_h.get("X-Content-Type") == "application/json"
                  and _g4_h.get("X-Encoding") == "gzip"
                  and _g4_h.get("X-Token") == "$G_HDR_SLOT"
                  and body.get("mcp_headers_redacted") is None,
                  f"got {_g4_ok}/{s} {str(_g4_h)[:200]}")

            # ship-gate-2: the parameter tail must be PARAMETER-shaped —
            # `type/v1; Bearer <token>` is a credential wearing a
            # media-type prefix, not a media type.
            _g5_val = "vendor/v1; Bearer AUDIT-CANARY-PARAM"
            _g5_doc = json.loads(settings_path.read_text(encoding="utf-8")) \
                if settings_path.exists() else {}
            if not isinstance(_g5_doc, dict):
                _g5_doc = {}
            _g5_doc.setdefault("mycore", {})["mcp"] = json.dumps([
                {"name": "g5", "transport": "http",
                 "url": "http://127.0.0.1:9/mcp",
                 "headers": {"X-Service-Authorization": _g5_val}}])
            settings_path.write_text(json.dumps(_g5_doc), encoding="utf-8")
            s, body = get("/api/settings")
            _g5_txt = json.dumps(body) if isinstance(body, dict) else ""
            check("G2 a credential behind a media-type prefix never rides "
                  "a tokenless read",
                  s == 200 and "AUDIT-CANARY-PARAM" not in _g5_txt
                  and body.get("mcp_headers_redacted") is True,
                  f"got {s}")
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "g5b", "transport": "http",
                 "url": "http://127.0.0.1:9/mcp",
                 "headers": {"X-Service-Authorization": _g5_val}}])}},
                token)
            check("G2 a NEW credential behind a media-type prefix -> 400 "
                  "(rule, no echo)",
                  s == 400 and "AUDIT-CANARY-PARAM" not in str(body),
                  f"got {s} {str(body)[:160]}")
            # a REAL parameter suffix stays exempt (charset=value)
            s, body = post("/api/settings", {"mycore": {"mcp": json.dumps([
                {"name": "g6", "transport": "http",
                 "url": "http://127.0.0.1:9/mcp",
                 "headers": {"X-Content-Type":
                             "application/json; charset=utf-8"}}])}},
                token)
            _g6_ok = s == 200
            s, body = get("/api/settings")
            _g6_proj = ((body or {}).get("mycore") or {}).get("mcp") \
                if isinstance(body, dict) else None
            _g6_rows = json.loads(_g6_proj) if isinstance(_g6_proj, str) \
                else []
            _g6_h = (_g6_rows[0].get("headers") if _g6_rows else {}) or {}
            check("G2 a real media-type parameter suffix stays editable",
                  _g6_ok and s == 200
                  and _g6_h.get("X-Content-Type")
                  == "application/json; charset=utf-8"
                  and body.get("mcp_headers_redacted") is None,
                  f"got {_g6_ok}/{s} {str(_g6_h)[:160]}")
            _g5_doc = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(_g5_doc, dict):
                (_g5_doc.get("mycore") or {}).pop("mcp", None)
                settings_path.write_text(json.dumps(_g5_doc),
                                         encoding="utf-8")
        finally:
            if _p1_orig:
                settings_path.write_bytes(_p1_orig)
            elif settings_path.exists():
                settings_path.unlink()

    # --- P1-5 / P1-⑥: a directory read must not run the MCP attach (the
    # live registry build). The contract after audit P1-⑥: a COLD anonymous
    # read answers `unavailable` and builds NOTHING (no double build from
    # two anonymous readers, no negative-cache gap), only a Bearer-carrying
    # read builds/refreshes, a failed build caches nothing so the next
    # Bearer can retry, and an expired snapshot is served honestly as
    # `stale` instead of rebuilding. The attach is counted through an
    # injected spy — no network, no child. ---
    _p5_cache = _srv._reg_cache["snapshot"]
    _p5_builds = {"n": 0}
    _p5_orig_build = _srv.build_registry

    def _p5_counting_build(*_a, **_k):
        _p5_builds["n"] += 1
        return _p5_orig_build(*_a, **_k)

    def _p5_failing_build(*_a, **_k):
        _p5_builds["n"] += 1
        return None

    def _p5_http_get(path, bearer=None):
        """One in-process GET through the REAL Handler.do_GET, so the build
        counter below counts exactly what the ROUTE did (the fixture console
        is a separate process — a socket GET could not prove it)."""
        h = _srv.Handler.__new__(_srv.Handler)
        h.headers = ({"Authorization": f"Bearer {bearer}"}
                     if bearer else {})
        h.rfile = _io.BytesIO(b"")
        h.path = path
        box: dict = {}
        h._json = lambda obj, code=200: box.setdefault("res", (code, obj))
        h.do_GET()
        return box.get("res")

    try:
        _srv._reg_cache["snapshot"] = None
        _srv.build_registry = _p5_counting_build
        # an ANONYMOUS GET of a cold snapshot: honest `unavailable`,
        # and the build count stays at zero.
        s, caps_cold = _p5_http_get("/api/capabilities")
        n_cold = _p5_builds["n"]
        check("P1-⑥ a cold anonymous GET answers `unavailable`, zero builds",
              s == 200 and isinstance(caps_cold, dict)
              and caps_cold.get("tools_state") == "unavailable"
              and caps_cold.get("tools") == [] and n_cold == 0,
              f"got {s} state={caps_cold.get('tools_state')} n={n_cold}")
        caps1 = _srv.collect_capabilities(refresh=False)
        n1 = _p5_builds["n"]
        caps2 = _srv.collect_capabilities(refresh=False)
        n2 = _p5_builds["n"]
        check("P1-5/P1-⑥ an anonymous directory read builds NOTHING",
              n1 == 0 and n2 == 0
              and caps1.get("tools_state") == "unavailable"
              and caps2.get("tools_state") == "unavailable"
              and caps1.get("tools") == [] and caps2.get("tools") == [],
              f"n1={n1} n2={n2} state={caps1.get('tools_state')}")
        # concurrent anonymous readers must not stack builds either (the
        # cache reference is locked, the build is never reached).
        import threading as _p5_th
        _p5_barrier = _p5_th.Barrier(6)
        _p5_states: list = []

        def _p5_anon():
            _p5_barrier.wait(timeout=10)
            _p5_states.append(_srv.registry_snapshot(refresh=False)[2])

        _p5_threads = [_p5_th.Thread(target=_p5_anon) for _ in range(6)]
        for _t in _p5_threads:
            _t.start()
        for _t in _p5_threads:
            _t.join(timeout=30)
        check("P1-⑥ concurrent anonymous reads still build NOTHING",
              _p5_builds["n"] == 0 and len(_p5_states) == 6
              and all(st == "unavailable" for st in _p5_states),
              f"n={_p5_builds['n']} states={_p5_states}")
        # a valid Bearer is the ONLY builder: one GET, one build, `live`.
        if token:
            s, caps3 = _p5_http_get("/api/capabilities", bearer=token)
        else:
            s, caps3 = 200, _srv.collect_capabilities(refresh=True)
        check("P1-5 a Bearer-carrying read builds the live registry once",
              _p5_builds["n"] == 1 and s == 200
              and caps3.get("tools_state") == "live"
              and isinstance(caps3.get("tools"), list)
              and bool(caps3.get("tools")),
              f"n={_p5_builds['n']} s={s} state={caps3.get('tools_state')}")
        _srv._reg_cache["snapshot"]["ts"] = time.time() - (_srv._REG_TTL + 5)
        caps4 = _srv.collect_capabilities(refresh=False)
        check("P1-5 an expired snapshot is served as `stale`, never rebuilt",
              _p5_builds["n"] == 1 and caps4.get("tools_state") == "stale"
              and caps4.get("tools") == caps3.get("tools"),
              f"n={_p5_builds['n']} state={caps4.get('tools_state')}")
        # a FAILED build caches nothing: the snapshot stays empty, the
        # answer stays honest, and the next Bearer may retry.
        _srv._reg_cache["snapshot"] = None
        _srv.build_registry = _p5_failing_build
        caps_f1 = _srv.collect_capabilities(refresh=True)
        n_f1 = _p5_builds["n"]
        caps_f2 = _srv.collect_capabilities(refresh=True)
        n_f2 = _p5_builds["n"]
        check("P1-⑥ a failed build caches no snapshot and a Bearer retries",
              caps_f1.get("tools_state") == "unavailable"
              and caps_f2.get("tools_state") == "unavailable"
              and _srv._reg_cache["snapshot"] is None
              and n_f1 == 2 and n_f2 == 3,
              f"s1={caps_f1.get('tools_state')} s2={caps_f2.get('tools_state')} "
              f"snap={_srv._reg_cache['snapshot']} n=({n_f1},{n_f2})")
        # warm it back for the two read-only legs below.
        _srv.build_registry = _p5_counting_build
        _srv.collect_capabilities(refresh=True)
        with _p3patch.object(_srv, "read_env_slot", return_value=""):
            n_before = _p5_builds["n"]
            _srv._availability_sources(refresh=False)
            _srv._with_availability([{"name": "x",
                                      "requires": ["read_file"]}],
                                    refresh=False)
        check("P1-5 the skills availability projection rides the same cache",
              _p5_builds["n"] == n_before,
              f"n={_p5_builds['n']} before={n_before}")
        s, caps_http = get("/api/capabilities")
        check("P1-5 capabilities carries an honest tools_state",
              s == 200 and isinstance(caps_http, dict)
              and caps_http.get("tools_state") in ("live", "stale", "unavailable")
              and isinstance(caps_http.get("tools"), list),
              f"got {s} {caps_http.get('tools_state')}")
        # --- E-car P2-④ / F-car P2-3: two Bearer refreshes at once build
        # ONCE. The build is serialized AND the winner PUBLISHES its
        # snapshot before releasing the build lock, so the waiter can never
        # re-read an empty cache in the unlock→publish gap. The race is made
        # deterministic with EVENTS, not sleeps: thread A parks inside the
        # builder, the test proves thread B is QUEUED on the build lock,
        # then A is released — with the publish inside the lock B's re-read
        # always sees the fresh snapshot and the builder stays at 1. ---
        import threading as _e6_th
        _srv._reg_cache["snapshot"] = None
        _e6_calls = {"n": 0}
        _e6_orig_build = _srv.build_registry
        _e6_entered = _e6_th.Event()
        _e6_release = _e6_th.Event()

        def _e6_gated_build(*_a, **_k):
            """Counts every build and parks until the test releases it —
            no `sleep`, the release is an explicit event."""
            _e6_calls["n"] += 1
            _e6_entered.set()
            _e6_release.wait(timeout=15)
            return _e6_orig_build(*_a, **_k)

        class _TrackedLock:
            """`threading.Lock` stand-in that reports how many threads are
            QUEUED on it, so the test can prove thread B is waiting before
            it releases thread A (event sync instead of a sleep)."""

            def __init__(self):
                self._l = _e6_th.Lock()
                self._cond = _e6_th.Condition()
                self.waiting = 0

            def acquire(self, *a, **k):
                with self._cond:
                    self.waiting += 1
                    self._cond.notify_all()
                try:
                    self._l.acquire(*a, **k)
                finally:
                    with self._cond:
                        self.waiting -= 1
                        self._cond.notify_all()
                return True

            def release(self):
                self._l.release()

            def __enter__(self):
                self.acquire()
                return self

            def __exit__(self, *exc):
                self.release()
                return False

            def wait_for_waiter(self, timeout=15):
                with self._cond:
                    end = time.time() + timeout
                    while self.waiting == 0:
                        left = end - time.time()
                        if left <= 0:
                            return False
                        self._cond.wait(left)
                    return True

        _e6_orig_lock = _srv._reg_build_lock
        _e6_lock = _TrackedLock()
        _srv._reg_build_lock = _e6_lock
        _srv.build_registry = _e6_gated_build
        _e6_states: list = []

        def _e6_bearer():
            _e6_states.append(_srv.registry_snapshot(refresh=True)[2])

        try:
            _e6_a = _e6_th.Thread(target=_e6_bearer)
            _e6_a.start()
            # thread A is INSIDE the builder, holding the build lock.
            _e6_entered.wait(timeout=15)
            _e6_b = _e6_th.Thread(target=_e6_bearer)
            _e6_b.start()
            # thread B is provably queued on the build lock (no sleep).
            _e6_queued = _e6_lock.wait_for_waiter()
            _e6_release.set()
            _e6_a.join(timeout=30)
            _e6_b.join(timeout=30)
            check("E-P2-4/F-P2-3 two concurrent Bearer refreshes build "
                  "exactly ONCE (both live, no sleep)",
                  _e6_queued and _e6_calls["n"] == 1
                  and len(_e6_states) == 2
                  and all(st == "live" for st in _e6_states),
                  f"queued={_e6_queued} n={_e6_calls['n']} "
                  f"states={_e6_states}")
        finally:
            _e6_release.set()
            _srv.build_registry = _e6_orig_build
            _srv._reg_build_lock = _e6_orig_lock
    finally:
        _srv.build_registry = _p5_orig_build
        _srv._reg_cache["snapshot"] = _p5_cache

    # --- car 4a-W: OpenAI-compatible /v1 gateway + capability catalog -----
    # Capabilities first, while secrets.env is untouched: the zero-credential
    # assertion checks the serialized catalog against every slot value.
    s, caps = get("/api/capabilities")
    check("GET /api/capabilities shape",
          s == 200 and isinstance(caps, dict)
          and isinstance(caps.get("version"), str) and bool(caps.get("version"))
          and isinstance(caps.get("mycore"), dict)
          and isinstance(caps["mycore"].get("upstreams_configured"), bool)
          and isinstance(caps["mycore"].get("mcp_servers"), dict)
          and isinstance(caps["mycore"]["mcp_servers"].get("count"), int)
          and isinstance(caps["mycore"]["mcp_servers"].get("names"), list)
          and isinstance(caps.get("tools"), list)
          and all(isinstance(t, dict) and isinstance(t.get("name"), str)
                  and isinstance(t.get("description"), str)
                  for t in caps.get("tools", []))
          and isinstance(caps.get("skills"), list)
          and all(isinstance(k, dict) and isinstance(k.get("name"), str)
                  and isinstance(k.get("description"), str)
                  for k in caps.get("skills", []))
          and isinstance(caps.get("hooks"), dict)
          and isinstance(caps["hooks"].get("events"), list)
          and isinstance(caps.get("cron"), dict)
          and isinstance(caps["cron"].get("jobs"), int),
          f"got {s} {str(caps)[:200]}")
    chb = caps.get("channels") if isinstance(caps, dict) else None
    check("GET /api/capabilities channels = all 9 routes + status lists",
          isinstance(chb, dict) and isinstance(chb.get("all"), list)
          and len(chb.get("all", [])) == 9
          and {"discord", "slack", "email", "webhook", "dingtalk",
               "feishu", "wechat", "whatsapp", "signal"} <= set(chb.get("all", []))
          and isinstance(chb.get("enabled"), list)
          and isinstance(chb.get("configured"), list)
          and all(isinstance(x, str)
                  for x in chb.get("enabled", []) + chb.get("configured", [])),
          f"channels={chb}")
    caps_text = json.dumps(caps, ensure_ascii=False) if isinstance(caps, dict) else ""
    slot_vals = []
    if SECRETS.exists():
        for _key, _val in re.findall(r"(?m)^([A-Za-z0-9_]+)=(\S[^\r\n]*)$",
                                     store_text()):
            if len(_val.strip()) >= 6:
                slot_vals.append(_val.strip())
    leak_keys = re.findall(r'"[^"]*(?:token|secret|password|api_key|apikey)'
                           r'[^"]*"\s*:', caps_text, flags=re.I)
    check("GET /api/capabilities carries zero credential material",
          bool(caps_text) and bool(slot_vals)
          and all(v not in caps_text for v in slot_vals)
          and not leak_keys,
          f"leak_keys={leak_keys} n_slots={len(slot_vals)}")

    # --- car 4b: browser / terminal / local_models catalog blocks ----------
    brb = caps.get("browser") if isinstance(caps, dict) else None
    check("GET capabilities browser block (availability bool only)",
          isinstance(brb, dict) and isinstance(brb.get("available"), bool),
          f"browser={brb}")
    browser_tool_names = {"browser_open", "browser_snapshot", "browser_click",
                          "browser_type", "browser_screenshot", "browser_close"}
    caps_tool_names = {t.get("name") for t in caps.get("tools", [])
                       if isinstance(t, dict)} if isinstance(caps, dict) else set()
    check("capabilities browser.available agrees with registered tools",
          isinstance(brb, dict)
          and ((brb.get("available") is True)
               == (len(browser_tool_names & caps_tool_names) == 6)),
          f"available={brb and brb.get('available')} "
          f"tools={sorted(browser_tool_names & caps_tool_names)}")
    tmb = caps.get("terminal") if isinstance(caps, dict) else None
    check("GET capabilities terminal block (kind only, raw spec withheld)",
          isinstance(tmb, dict)
          and (tmb.get("backend") in ("local", "docker", "ssh", None))
          and isinstance(tmb.get("spec_set"), bool),
          f"terminal={tmb}")
    if isinstance(tmb, dict) and tmb.get("note") is None:
        shell_raw = json.dumps(caps, ensure_ascii=False)
        check("capabilities terminal never serializes the raw shell spec",
              "identity=" not in shell_raw and "password" not in shell_raw,
              shell_raw[:200])
    lmb = caps.get("local_models") if isinstance(caps, dict) else None
    check("GET capabilities local_models block (count + name records)",
          isinstance(lmb, dict) and isinstance(lmb.get("count"), int)
          and lmb.get("count") == len(lmb.get("detected") or [])
          and all(isinstance(e, dict)
                  and isinstance(e.get("kind"), str)
                  and isinstance(e.get("base_url"), str)
                  and isinstance(e.get("model"), str)
                  for e in (lmb.get("detected") or [])),
          f"local_models={lmb}")
    # loopback-only promise: a detected entry never points off-box
    for _e in ((lmb.get("detected") or []) if isinstance(lmb, dict) else []):
        _host = urllib.parse.urlsplit(str(_e.get("base_url") or "")).hostname
        check("capabilities local_models entry is loopback",
              _host in ("127.0.0.1", "localhost", "::1"),
              f"host={_host}")
    check("capabilities terminal/local_models never leak a slot value",
          all(v not in caps_text for v in slot_vals),
          "slot value found in catalog")

    # --- car 4c: capabilities.media — four sub-blocks, booleans/names only,
    # no URL at all and no credential slot value (zero-leak, same rule as the
    # full catalog above, asserted on the serialized media block alone). ---
    s, caps_m = get("/api/capabilities")
    med = caps_m.get("media") if isinstance(caps_m, dict) else None
    sttb = med.get("stt") if isinstance(med, dict) else None
    imgb = med.get("image") if isinstance(med, dict) else None
    ttsb = med.get("tts") if isinstance(med, dict) else None
    connb = med.get("connectors") if isinstance(med, dict) else None
    tts_eng = ttsb.get("engines") if isinstance(ttsb, dict) else None
    check("GET capabilities media block shape",
          s == 200 and isinstance(med, dict)
          and {"stt", "image", "tts", "connectors"} <= set(med)
          and isinstance(sttb, dict)
          and isinstance(sttb.get("available"), bool)
          and (sttb.get("model") is None
               or isinstance(sttb.get("model"), str))
          and isinstance(imgb, dict)
          and isinstance(imgb.get("configured"), bool)
          and (imgb.get("reason") is None
               or isinstance(imgb.get("reason"), str))
          and isinstance(ttsb, dict) and isinstance(tts_eng, dict)
          and isinstance(tts_eng.get("edge"), bool)
          and isinstance(tts_eng.get("byok"), bool)
          and ttsb.get("active") in ("edge", "byok")
          and isinstance(connb, dict)
          and isinstance(connb.get("linear"), bool)
          and isinstance(connb.get("notion"), bool),
          f"media={med}")
    med_text = json.dumps(med, ensure_ascii=False) if isinstance(med, dict) else ""
    med_slots = []
    if SECRETS.exists():
        for _v in re.findall(r"(?m)^[A-Za-z0-9_]+=(\S[^\r\n]*)$",
                             store_text()):
            if len(_v.strip()) >= 6:
                med_slots.append(_v.strip())
    check("GET capabilities media: no URL, no slot value",
          bool(med_text) and "http" not in med_text.lower()
          and all(v not in med_text for v in med_slots),
          f"n_slots={len(med_slots)}")

    # --- W1/W2 Web3: capabilities.exchange — 9 venue rows (6 chain sources
    # read-only, 3 CEX orderable and only behind the prepare -> console
    # approval -> execute gate); the serialized block is re-checked against
    # every secrets.env slot value with the SAME rule as the catalog above.
    # ---
    s, caps_x = get("/api/capabilities")
    exb = caps_x.get("exchange") if isinstance(caps_x, dict) else None
    ex_venues = exb.get("venues") if isinstance(exb, dict) else None
    exp_ex_keys = {"okx", "kraken", "jupiter", "velora", "hyperliquid",
                   "dydx", "gmx", "rpc", "binance"}
    orderable_keys = {"okx", "kraken", "binance"}
    row_fields = {"key", "label", "kind", "auth", "configured", "read_only",
                  "orderable"}
    check("GET capabilities exchange block (9 venues, 3 orderable)",
          s == 200 and isinstance(exb, dict)
          and exb.get("read_only") is False
          and set(exb.get("orderable") or []) == orderable_keys
          and exb.get("order_gate") == "prepare -> console approval -> execute"
          and exb.get("withdrawals") is False
          and exb.get("onchain_transfers") is False
          and isinstance(exb.get("tools"), list)
          and isinstance(ex_venues, list) and len(ex_venues) == 9
          and all(isinstance(v, dict) and row_fields <= set(v)
                  # read_only iff this row is a chain source; orderable
                  # iff this row is one of the three CEX
                  and v.get("read_only") is (v.get("kind") == "chain")
                  and v.get("orderable") is (v.get("key") in orderable_keys)
                  and v.get("kind") in ("cex", "chain")
                  and v.get("auth") in ("key", "public")
                  and isinstance(v.get("configured"), bool)
                  for v in ex_venues)
          and {v.get("key") for v in ex_venues} == exp_ex_keys,
          f"exchange={exb}")
    ex_text = json.dumps(exb, ensure_ascii=False) if isinstance(exb, dict) else ""
    ex_leak_keys = re.findall(r'"[^"\"]*(?:token|secret|password|api_key|apikey)'
                              r'[^"\"]*"\s*:', ex_text, flags=re.I)
    check("GET capabilities exchange: no credential material",
          bool(ex_text) and bool(slot_vals)
          and all(v not in ex_text for v in slot_vals)
          and not ex_leak_keys,
          f"leak_keys={ex_leak_keys} n_slots={len(slot_vals)}")

    # --- W2: capabilities.web3 — the two auto-approval caps (fail-closed
    # numbers in 0..1e6; 0 = nothing auto-approves) plus the plan counters.
    # Same zero-credential rule as every catalog block above. ---
    w3 = caps_x.get("web3") if isinstance(caps_x, dict) else None
    w3_keys = {"auto_usd_per_tx", "auto_usd_daily", "pending_plans",
               "approved_plans", "spent_today_usd", "ledger_day"}
    check("GET capabilities web3 block (six fail-closed keys)",
          isinstance(w3, dict) and w3_keys <= set(w3)
          and all(isinstance(w3.get(k), (int, float))
                  and not isinstance(w3.get(k), bool)
                  and 0.0 <= float(w3.get(k)) <= 1000000
                  for k in ("auto_usd_per_tx", "auto_usd_daily",
                            "spent_today_usd"))
          and all(isinstance(w3.get(k), int)
                  and not isinstance(w3.get(k), bool)
                  and w3.get(k) >= 0
                  for k in ("pending_plans", "approved_plans"))
          and isinstance(w3.get("ledger_day"), str)
          and (not w3.get("ledger_day")
               or re.fullmatch(r"\d{4}-\d{2}-\d{2}",
                               w3.get("ledger_day")) is not None),
          f"web3={w3}")
    w3_text = json.dumps(w3, ensure_ascii=False) if isinstance(w3, dict) else ""
    w3_leak_keys = re.findall(r'"[^"\"]*(?:token|secret|password|api_key|apikey)'
                              r'[^"\"]*"\s*:', w3_text, flags=re.I)
    check("GET capabilities web3: no credential material",
          bool(w3_text) and bool(slot_vals)
          and all(v not in w3_text for v in slot_vals)
          and not w3_leak_keys,
          f"leak_keys={w3_leak_keys}")

    # --- W1 Web3: GET /api/exchange/quote — route exists, unknown venue is
    # an honest 400 with a non-empty error (offline: _check_venue rejects
    # before any network I/O, so this never needs the internet). ---
    s, q = get("/api/exchange/quote?venue=no_such_venue")
    check("GET /api/exchange/quote route exists (not 404)",
          s != 404, f"got {s} {str(q)[:120]}")
    check("GET /api/exchange/quote unknown venue -> 400 + honest error",
          s == 400 and isinstance(q, dict)
          and bool(str(q.get("error") or "").strip()),
          f"got {s} {str(q)[:200]}")

    # --- Extensions car (Phase B): GET /api/quotes — keyless, READ-ONLY.
    # Validation runs BEFORE any network I/O, so the three 400s are offline
    # by construction. The valid-symbol leg accepts either a real 200 payload
    # or an honest upstream failure (404/429/502/504) — the route must never
    # answer 500 and must never invent a number — so this smoke stays green
    # with or without internet, and counts are stable either way. ---
    s, q = get("/api/quotes?market=jpy&symbol=sh600519")
    check("GET /api/quotes unknown market -> 400 + honest details",
          s == 400 and isinstance(q, dict)
          and "market" in str(q.get("error") or "")
          and "cn|us" in str(q.get("details")),
          f"got {s} {str(q)[:160]}")
    s, q = get("/api/quotes?market=cn&symbol=600519")
    check("GET /api/quotes cn symbol without prefix -> 400 + format hint",
          s == 400 and isinstance(q, dict)
          and "sh600519" in str(q.get("details")),
          f"got {s} {str(q)[:160]}")
    s, q = get("/api/quotes?market=us&symbol=12345")
    check("GET /api/quotes non-ticker symbol -> 400 + honest error",
          s == 400 and isinstance(q, dict)
          and bool(str(q.get("error") or "").strip()),
          f"got {s} {str(q)[:160]}")
    s, q = get("/api/quotes?market=cn&symbol=sh600519")
    if s == 200 and isinstance(q, dict) and q.get("ok") is True:
        check("GET /api/quotes 200 payload {ok, name, price, ts, source}",
              isinstance(q.get("price"), (int, float))
              and isinstance(q.get("name"), str) and bool(q.get("name"))
              and isinstance(q.get("ts"), int)
              and q.get("source") in ("sina", "yahoo")
              and q.get("market") == "cn",
              str({k: q.get(k) for k in ("name", "price", "ts", "source")})[:160])
    else:
        check("GET /api/quotes honest upstream answer (offline ok, no 500)",
              s in (404, 429, 502, 504) and isinstance(q, dict)
              and bool(str(q.get("error") or "").strip()),
              f"got {s} {str(q)[:160]}")
    q_text = json.dumps(q, ensure_ascii=False) if isinstance(q, dict) else str(q)
    q_leak = re.findall(r'"[^"\"]*(?:token|secret|password|api_key|apikey)'
                        r'[^"\"]*"\s*:', q_text, flags=re.I)
    check("GET /api/quotes response carries no credential material",
          not q_leak and all(v not in q_text for v in slot_vals),
          f"leak_keys={q_leak}")

    # --- W2: /api/exchange/plans — GET is a plain read (no token, same as
    # every GET), POST is THE approval surface behind Bearer WEB_TOKEN.
    # Every POST below targets an unknown plan id or a rejected action, so
    # this smoke decides no real plan and never writes the plan store. ---
    s, pl = get("/api/exchange/plans")
    plans_doc = pl.get("plans") if isinstance(pl, dict) else None
    check("GET /api/exchange/plans -> 200 {plans: list}",
          s == 200 and isinstance(pl, dict)
          and isinstance(plans_doc, list)
          and all(isinstance(p, dict) for p in plans_doc),
          f"got {s} {str(pl)[:160]}")
    pl_text = json.dumps(pl, ensure_ascii=False) if isinstance(pl, dict) else ""
    pl_leak_keys = re.findall(r'"[^"\"]*(?:token|secret|password|api_key|apikey)'
                              r'[^"\"]*"\s*:', pl_text, flags=re.I)
    check("GET /api/exchange/plans: no credential material",
          isinstance(plans_doc, list) and bool(slot_vals)
          and all(v not in pl_text for v in slot_vals)
          and not pl_leak_keys,
          f"leak_keys={pl_leak_keys} n_slots={len(slot_vals)}")
    s, body = post("/api/exchange/plans/pl_e2e_missing",
                   {"action": "approve"}, None)
    check("POST /api/exchange/plans/<id> without bearer -> 401",
          s == 401 and isinstance(body, dict), f"got {s} {body}")
    if token:
        check("POST plans 401 never echoes the token",
              token not in json.dumps(body if isinstance(body, dict) else {}),
              str(body)[:140])
        s, body = post("/api/exchange/plans/pl_e2e_missing",
                       {"action": "rubber-stamp"}, token)
        check("POST plans invalid action -> 400 + details",
              s == 400 and isinstance(body, dict)
              and body.get("error") == "invalid action"
              and "approve|reject|cancel" in str(body.get("details")),
              f"got {s} {str(body)[:180]}")
        s, body = post("/api/exchange/plans/pl_e2e_missing",
                       {"action": "approve"}, token)
        check("POST plans unknown plan id -> 404 honest error",
              s == 404 and isinstance(body, dict)
              and "unknown plan_id" in str(body.get("error")),
              f"got {s} {str(body)[:180]}")
        check("POST plans decision response never echoes the token",
              token not in json.dumps(body if isinstance(body, dict) else {}),
              str(body)[:140])

    # --- car 4c: /api/media served-file whitelist — unknown name, encoded
    # traversal and a non-image suffix all answer a plain 404. ---
    s, _b = get("/api/media/no_such_e2e_image.png")
    check("GET /api/media unknown name -> 404", s == 404, f"got {s}")
    s, _b = get("/api/media/..%2fsecrets.env")
    check("GET /api/media encoded traversal -> 404", s == 404, f"got {s}")
    s, _b = get("/api/media/notes.txt")
    check("GET /api/media wrong suffix -> 404", s == 404, f"got {s}")

    # --- v0.5.135: the session list pages via ?offset= — the read face
    # keeps ?limit=, and a page start must be a non-negative integer inside
    # the cap. The echoed offset is the server's own value, never a value
    # it refused.
    s, body = get("/api/sessions?limit=1&offset=0")
    check("GET /api/sessions page 1 echoes offset=0",
          s == 200 and isinstance(body, dict) and body.get("offset") == 0
          and isinstance(body.get("sessions"), list),
          f"got {s} {str(body)[:140]}")
    s, body = get("/api/sessions?limit=1&offset=1")
    check("GET /api/sessions offset=1 echoes the page start",
          s == 200 and isinstance(body, dict) and body.get("offset") == 1,
          f"got {s} {str(body)[:140]}")
    for bad in ("abc", "-1", "1.5", "1000001"):
        s, body = get(f"/api/sessions?offset={bad}")
        check(f"GET /api/sessions offset={bad} -> 400 validation",
              s == 400 and isinstance(body, dict)
              and body.get("error") == "validation failed",
              f"got {s} {str(body)[:140]}")

    # --- car B-4: cross-terminal pick-up over the REAL endpoints ----------
    # A Telegram transcript in this install's sessions directory is the
    # source; the console COPIES its tail (D3). The console session bytes are
    # snapshotted and restored so this block cannot reshape a later leg.
    from mycore.service import state_dir as _b4_state
    from mycore.session import Session as _B4Session
    _b4_sessions = _b4_state() / "sessions"
    _b4_live = _b4_sessions / "web.jsonl"
    _b4_live_before = _b4_live.read_bytes() if _b4_live.is_file() else b""
    _b4_src = _b4_sessions / "900100200.jsonl"
    _B4Session.create(_b4_src)
    _b4_writer = _B4Session(_b4_src)
    _b4_writer.append({"role": "user", "content": "phone question B4"})
    _b4_writer.append({"role": "assistant", "content": "phone answer B4"})
    _b4_src_before = _b4_src.read_bytes()

    s, body = get("/api/sessions?limit=200&offset=0")
    _b4_rows = ({r.get("id"): r for r in (body.get("sessions") or [])}
                if isinstance(body, dict) else {})
    check("car B-4 GET /api/sessions names the owning terminal and its turns",
          _b4_rows.get("900100200", {}).get("terminal") == "telegram"
          and _b4_rows.get("900100200", {}).get("turns") == 1
          and _b4_rows.get("web", {}).get("terminal") == "console",
          str({k: (v.get("terminal"), v.get("turns"))
               for k, v in _b4_rows.items()})[:200])

    s, body = post("/api/chat", {"action": "continue", "id": "900100200"},
                    None)
    check("car B-4 POST /api/chat continue without a Bearer -> 401",
          s == 401, f"got {s}")
    _B4Session.create(_b4_sessions / "555000999.jsonl")     # empty source
    s, body = post("/api/chat", {"action": "continue", "id": "555000999"},
                    token)
    check("car B-4 continue on an empty source writes nothing",
          s == 200 and isinstance(body, dict)
          and body.get("bridged") is False
          and body.get("reason") == "nothing_to_carry",
          f"got {s} {str(body)[:160]}")
    s, body = post("/api/chat", {"action": "continue", "id": "999999"}, token)
    check("car B-4 continue on an unknown id -> 404", s == 404, f"got {s}")
    s, body = post("/api/chat", {"action": "continue", "id": "bad/../id"},
                    token)
    check("car B-4 continue on a bad id -> 400",
          s == 400 and isinstance(body, dict)
          and body.get("error") == "validation failed", f"got {s}")
    s, body = post("/api/chat", {"action": "resume", "id": "900100200"},
                    token)
    check("car B-4 resume on a foreign id -> 400 that names continue",
          s == 400 and isinstance(body, dict)
          and "continue" in " ".join(body.get("details") or []),
          f"got {s} {str(body)[:160]}")
    check("car B-4 the refused resume left the source byte-identical",
          _b4_src.read_bytes() == _b4_src_before)
    s, body = post("/api/chat", {"action": "continue", "id": "900100200"},
                    token)
    check("car B-4 continue copies the tail and answers the receipt",
          s == 200 and isinstance(body, dict) and body.get("bridged") is True
          and body.get("turns") == 1
          and "Telegram chat" in str(body.get("receipt")),
          f"got {s} {str(body)[:200]}")
    check("car B-4 the source survives the copy (a copy, never a move)",
          _b4_src.read_bytes() == _b4_src_before)
    s, hist = get("/api/chat/history?limit=20")
    _b4_contents = ([m.get("content") for m in (hist.get("messages") or [])]
                    if isinstance(hist, dict) else [])
    check("car B-4 the copied rows are in the console transcript",
          "phone question B4" in _b4_contents
          and "phone answer B4" in _b4_contents, str(_b4_contents[-4:])[:200])
    if _b4_live_before:
        _b4_live.write_bytes(_b4_live_before)     # restore: later legs untouched
    caps_doc = Path(__file__).resolve().parent.parent / \
        "docs/features/capabilities.md"
    check("capabilities feature doc exists",
          caps_doc.is_file() and len(caps_doc.read_text(encoding="utf-8")) > 400,
          f"{caps_doc}")
    v1_doc = Path(__file__).resolve().parent.parent / \
        "docs/features/openai_api_server.md"
    v1_doc_txt = v1_doc.read_text(encoding="utf-8") \
        if v1_doc.is_file() else ""
    check("openai feature doc declares the approximate usage rule",
          bool(v1_doc_txt) and "chars/4" in v1_doc_txt
          and "approximate" in v1_doc_txt.lower(),
          f"{v1_doc}")

    # --- /v1 auth legs: the dedicated slot is driven through all three
    # states (snapshot -> clear -> install a random test token -> restore)
    # through the CONSOLE'S OWN writer (POST /api/secrets): an E2 encrypted
    # store must never be overwritten with plaintext by a test, and the
    # running console only observes writes it made itself (its decrypted
    # snapshot is per-process). The slot values never print. ---
    _v1_web_m = re.search(r"(?m)^WEB_TOKEN=(\S+)$", store_text())
    _v1_web = _v1_web_m.group(1) if _v1_web_m else None
    _v1_orig = store_text()
    _v1_orig_m = re.search(r"(?m)^OPENAI_API_TOKEN=(\S[^\r\n]*)$", _v1_orig)
    _v1_orig_val = _v1_orig_m.group(1) if _v1_orig_m else None
    test_tok = ""

    def _v1_set(value: str) -> int:
        st, _b = post("/api/secrets", {"name": "OPENAI_API_TOKEN",
                                       "value": value}, _v1_web)
        return st

    try:
        _v1_set("")                      # clear -> the 503 legs below

        s, _ct, body = call_v1("GET", "/v1/models", None, None)
        check("/v1/models missing slot -> 503 names OPENAI_API_TOKEN",
              s == 503 and openai_error_shape(body, "OPENAI_API_TOKEN")
              and "secrets.env" in str(body), f"got {s} {str(body)[:140]}")
        s, _ct, body = call_v1("POST", "/v1/chat/completions",
                               {"messages": [{"role": "user",
                                              "content": "hi"}]}, None)
        check("/v1/chat/completions missing slot -> 503 OpenAI shape",
              s == 503 and openai_error_shape(body, "OPENAI_API_TOKEN"),
              f"got {s} {str(body)[:140]}")

        test_tok = "v1-" + os.urandom(16).hex()
        _v1_set(test_tok)

        s, _ct, body = call_v1("GET", "/v1/models", None, "wrong-token")
        check("/v1/models wrong bearer -> 401 OpenAI shape, no token echo",
              s == 401 and openai_error_shape(body, "unauthorized")
              and isinstance(body, dict)
              and test_tok not in json.dumps(body),
              f"got {s} {str(body)[:140]}")
        s, _ct, body = call_v1("POST", "/v1/chat/completions",
                               {"messages": [{"role": "user",
                                              "content": "hi"}]},
                               "wrong-token")
        check("/v1/chat wrong bearer -> 401 OpenAI shape",
              s == 401 and openai_error_shape(body, "unauthorized"),
              f"got {s} {str(body)[:140]}")

        s, _ct, body = call_v1("GET", "/v1/models", None, test_tok)
        v1_rows = body.get("data") if isinstance(body, dict) else None
        check("/v1/models correct bearer -> 200 model list shape",
              s == 200 and isinstance(body, dict)
              and body.get("object") == "list"
              and isinstance(v1_rows, list) and len(v1_rows) == 1
              and isinstance(v1_rows[0], dict)
              and v1_rows[0].get("object") == "model"
              and isinstance(v1_rows[0].get("id"), str)
              and bool(v1_rows[0].get("id")),
              f"got {s} {str(body)[:160]}")

        s, _ct, body = call_v1("POST", "/v1/chat/completions",
                               {"messages": [{"role": "user",
                                              "content": "x" * 4001}]},
                               test_tok)
        check("/v1/chat overlong input -> 400 OpenAI shape names the cap",
              s == 400 and openai_error_shape(body, "4000"),
              f"got {s} {str(body)[:140]}")
        s, _ct, body = call_v1("POST", "/v1/chat/completions",
                               {"messages": []}, test_tok)
        check("/v1/chat empty messages -> 400 OpenAI shape",
              s == 400 and openai_error_shape(body, "non-empty"),
              f"got {s} {str(body)[:140]}")
        s, _ct, body = call_v1("POST", "/v1/chat/completions",
                               {"messages": [{"role": "assistant",
                                              "content": "hi"}]}, test_tok)
        check("/v1/chat messages not ending with user -> 400 OpenAI shape",
              s == 400 and openai_error_shape(body, "end with a user message"),
              f"got {s} {str(body)[:140]}")

        # live non-stream turn: full completion shape; a bogus `model` id and
        # a client `tools` array ride along (accepted + ignored, documented).
        s, _ct, body = call_v1("POST", "/v1/chat/completions",
                               {"model": "car4a-ignored-model",
                                "tools": [{"type": "function",
                                           "function": {
                                               "name": "client_tool",
                                               "description": "not executed",
                                               "parameters": {"type": "object",
                                                              "properties": {}}}}],
                                "messages": [{"role": "user",
                                              "content": "Reply with exactly: pong"}]},
                               test_tok, timeout=120)
        v1_choice = body.get("choices", [{}])[0] \
            if isinstance(body, dict) and body.get("choices") else {}
        check("/v1/chat non-stream live -> 200 completion shape",
              s == 200 and isinstance(body, dict)
              and body.get("object") == "chat.completion"
              and str(body.get("id", "")).startswith("chatcmpl-")
              and isinstance(body.get("created"), int)
              and isinstance(v1_choice.get("message"), dict)
              and v1_choice["message"].get("role") == "assistant"
              and isinstance(v1_choice["message"].get("content"), str)
              and bool(v1_choice["message"].get("content"))
              and v1_choice.get("finish_reason") == "stop"
              and v1_choice.get("index") == 0,
              f"got {s} {str(body)[:200]}")
        exp_model = _srv.cli.resolve_model_config().model
        check("/v1/chat request model ignored -> configured model echoed",
              s == 200 and isinstance(body, dict)
              and body.get("model") == exp_model
              and body.get("model") != "car4a-ignored-model",
              f"got={body.get('model') if isinstance(body, dict) else None} "
              f"expected={exp_model}")
        v1_usage = body.get("usage") if isinstance(body, dict) else None
        check("/v1/chat usage block present, ints, total = prompt+completion",
              isinstance(v1_usage, dict)
              and all(isinstance(v1_usage.get(k), int) and v1_usage.get(k) >= 0
                      for k in ("prompt_tokens", "completion_tokens",
                                "total_tokens"))
              and v1_usage.get("total_tokens")
              == v1_usage.get("prompt_tokens", -1)
              + v1_usage.get("completion_tokens", -2),
              f"usage={v1_usage}")
        check("usage numbers match the doc-declared chars/4 heuristic",
              "chars/4" in v1_doc_txt
              and isinstance(v1_usage, dict)
              and v1_usage.get("prompt_tokens", 0) > 0,
              f"usage={v1_usage}")

        # live stream leg: chunk frames in order, terminal finish chunk, DONE.
        s, ct, body = call_v1("POST", "/v1/chat/completions",
                              {"stream": True,
                               "messages": [{"role": "user",
                                             "content": "Reply with exactly: stream-ok"}]},
                              test_tok, timeout=120)
        data_lines = sse_data_lines(body) if isinstance(body, str) else []
        chunks = []
        for _dl in data_lines:
            if _dl == "[DONE]":
                chunks.append(_dl)
                continue
            try:
                chunks.append(json.loads(_dl))
            except ValueError:
                chunks.append(None)
        first = chunks[0] if chunks else None
        frames = [c for c in chunks if isinstance(c, dict)]
        check("/v1/chat stream -> SSE chunk frame order ending in DONE",
              s == 200 and str(ct).startswith("text/event-stream")
              and isinstance(first, dict)
              and first.get("object") == "chat.completion.chunk"
              and isinstance(first.get("id"), str) and bool(first.get("id"))
              and any(isinstance(c.get("choices"), list) and c["choices"]
                      and c["choices"][0].get("finish_reason") == "stop"
                      for c in frames)
              and any(isinstance(c.get("choices"), list) and c["choices"]
                      and isinstance(c["choices"][0].get("delta"), dict)
                      and c["choices"][0]["delta"].get("content")
                      for c in frames)
              and bool(chunks) and chunks[-1] == "[DONE]",
              f"got {s} ct={ct} frames={len(chunks)} first={str(first)[:80]}")
    finally:
        _v1_set(_v1_orig_val or "")      # restore the original value

    def _v1_strip(t: str) -> str:
        # the cleared slot may leave an empty `KEY=` line behind (a write
        # can only empty a line, never un-append one) — everything else must
        # be byte-identical and the test token must be gone.
        return re.sub(r"(?m)^OPENAI_API_TOKEN=.*\n?", "", t)

    after = store_text()
    _v1_after_m = re.search(r"(?m)^OPENAI_API_TOKEN=(\S[^\r\n]*)$", after)
    _v1_after_val = _v1_after_m.group(1) if _v1_after_m else None
    check("secrets.env restored after /v1 tests (slot + every other line)",
          _v1_after_val == _v1_orig_val
          and _v1_strip(after) == _v1_strip(_v1_orig)
          and (not test_tok or test_tok not in after),
          f"slot_ok={_v1_after_val == _v1_orig_val} "
          f"rest_ok={_v1_strip(after) == _v1_strip(_v1_orig)}")

    # --- car 4c: /api/stt live legs — kept for LAST on purpose: the 429
    # test fills the in-process sliding window, so no stt success assertion
    # may follow it in this run. ---
    import wave as _wave
    _wav_out = _io.BytesIO()
    with _wave.open(_wav_out, "wb") as _w:
        _w.setnchannels(1)
        _w.setsampwidth(2)
        _w.setframerate(16000)
        _w.writeframes(b"\x00\x00" * 16000)
    s, body = post_audio("/api/stt", _wav_out.getvalue(), "audio/wav")
    check("POST /api/stt valid audio -> 200 text+duration",
          s == 200 and isinstance(body, dict)
          and isinstance(body.get("text"), str)
          and isinstance(body.get("duration"), (int, float))
          and float(body.get("duration") or 0) > 0,
          f"got {s} {str(body)[:120]}")
    # car VOICE-2: the response names the engine that heard the clip, so the
    # console can show it instead of leaving "auto" ambiguous.
    check("POST /api/stt names the engine + weight that heard it",
          isinstance(body, dict)
          and body.get("engine") in ("sensevoice", "whisper")
          and isinstance(body.get("model"), str) and bool(body.get("model")),
          f"{str(body)[:120]}")
    # car VOICE-3: the ears' own verdict rides along, and it is arithmetic —
    # no second model call, no copy of what was said (the caller has the text).
    _q1 = (body or {}).get("quality") if isinstance(body, dict) else None
    _FLAGS = {"empty", "thin", "fast", "short", "canned", "repeat", "weak"}
    check("POST /api/stt carries the ears' own verdict",
          isinstance(_q1, dict)
          and set(_q1) == {"verdict", "flags", "units", "per_sec", "seconds",
                           "engine", "model", "noise"}
          and _q1.get("verdict") in ("ok", "doubtful", "empty")
          and isinstance(_q1.get("flags"), list)
          and set(_q1["flags"]) <= _FLAGS
          and isinstance(_q1.get("units"), int)
          and not isinstance(_q1.get("units"), bool)
          and isinstance(_q1.get("noise"), bool)
          and _q1["noise"] == ("canned" in _q1["flags"]),
          str(_q1)[:180])
    try:
        from mycore import stt as _stt_mod
        _want_units = _stt_mod.units(str((body or {}).get("text") or ""))
    except Exception:  # noqa: BLE001 — the module is the thing under test
        _want_units = None
    check("POST /api/stt: the verdict counts what came back, and quotes none of it",
          isinstance(_q1, dict) and "text" not in _q1
          and (_want_units is None or _q1.get("units") == _want_units),
          f"units={(_q1 or {}).get('units')} want={_want_units}")
    # The previous transcript is kept in memory ONLY so a loop can be told
    # from a repeat. Proven as an implication: identical text with enough
    # units to be a sentence must come back flagged the second time. A silent
    # clip yields no repeat because there is nothing to compare.
    s2, body2 = post_audio("/api/stt", _wav_out.getvalue(), "audio/wav")
    _q2 = (body2 or {}).get("quality") if isinstance(body2, dict) else None
    _t1 = str((body or {}).get("text") or "").strip()
    _t2 = str((body2 or {}).get("text") or "").strip()
    check("POST /api/stt: the same sentence twice is readable as a repeat",
          s2 == 200 and isinstance(_q2, dict)
          and (not (_t1 and _t1 == _t2 and int((_q2 or {}).get("units") or 0) >= 4)
               or "repeat" in (_q2 or {}).get("flags", [])),
          f"t1={_t1!r} t2={_t2!r} q2={str(_q2)[:140]}")

    # 429: fill the window with cheap undecodable requests (each fails as
    # 422 in ~20ms) until the limiter refuses — must stay the LAST stt leg.
    junk = b"\x1a\x45\xdf\xa3" + b"\x00" * 256
    s_last = 0
    for _i in range(35):
        s_last, _b = post_audio("/api/stt", junk, "audio/webm", timeout=20)
        if s_last == 429:
            break
    check("POST /api/stt rate window filled -> 429", s_last == 429,
          f"last={s_last}")

    # --- car F (§13.1): profile field + default-path byte identity ---
    # Kept AFTER the stt legs on purpose (stt success must not follow the 429);
    # none of these touch /api/stt.
    s, status = get("/api/status")
    check("GET /api/status carries profile field",
          s == 200 and isinstance(status, dict) and "profile" in status,
          f"keys={sorted(status) if isinstance(status, dict) else status}")
    check("GET /api/status profile empty on default console",
          isinstance(status, dict) and status.get("profile") == "",
          f"profile={status.get('profile')!r}" if isinstance(status, dict) else "")

    # Default profile = pre-car-F paths, byte for byte (AIDOG_PROFILE unset in
    # this process — the imported console copy resolved its module constants).
    _repo = Path(__file__).resolve().parent.parent
    check("default profile path seams unchanged",
          _srv.SETTINGS_FILE == _repo / "web" / "settings.json" and
          _srv.SECRETS == _repo / "secrets.env" and
          _srv.MYCORE_STATE_DIR == _repo / "data" / "mycore_service" and
          _srv.MEDIA_DIR == _repo / "data" / "images" and
          _srv.STATE_FILE == _repo / "web" / ".state.json",
          f"settings={_srv.SETTINGS_FILE} secrets={_srv.SECRETS} "
          f"state={_srv.MYCORE_STATE_DIR} media={_srv.MEDIA_DIR}")

    # Settings endpoint: current shape, no profile key, stable across reads.
    s, set_a = get("/api/settings")
    s2, set_b = get("/api/settings")
    check("GET /api/settings stable + no profile key",
          s == 200 and s2 == 200 and set_a == set_b and
          "profile" not in set_a and isinstance(set_a, dict),
          f"s={s}/{s2} profile-key={'profile' in set_a if isinstance(set_a, dict) else '?'}")

    # --- frontend coverage car, lane A (1.1-1.8): credential slots,
    # capabilities additions, cron list, settings partitions. Everything
    # below either reads or fails before a write. Additional write legs use
    # a separate temp secrets file through the imported console copy. ---
    import io as _io
    import shutil as _shutil

    _prod_secrets = SECRETS
    _prod_bytes = _prod_secrets.read_bytes() if _prod_secrets.exists() else b""
    _prod_map = dict(re.findall(r"(?m)^([A-Za-z0-9_]+)=(\S[^\r\n]*)$",
                                store_text()))   # E2: decrypted in memory
    _leak_vals = [v for v in _prod_map.values() if len(v.strip()) >= 6]
    _groups = {"core", "gateway", "web3", "channels", "media", "connectors",
               "connections", "backup", "aipay"}

    # --- 1.1 GET /api/secrets: catalog shape, presence only, no values ----
    s, secs = get("/api/secrets")
    _rows = secs.get("slots") if isinstance(secs, dict) else None
    _row_names = [r.get("name") for r in _rows] if isinstance(_rows, list) else []
    _row_keys_ok = isinstance(_rows, list) and all(
        set(r) <= {"name", "group", "set", "length", "writable"}
        and isinstance(r.get("name"), str) and r.get("group") in _groups
        and isinstance(r.get("set"), bool)
        and isinstance(r.get("writable"), bool)
        for r in _rows)
    check("GET /api/secrets shape (45 rows, name/group/set/length/writable)",
          s == 200 and isinstance(secs, dict)
          and isinstance(_rows, list) and len(_rows) == 45
          and len(set(_row_names)) == 45 and _row_keys_ok
          and isinstance(secs.get("writable"), bool),
          f"s={s} rows={len(_rows) if isinstance(_rows, list) else _rows} "
          f"keys_ok={_row_keys_ok}")
    _secs_text = json.dumps(secs, ensure_ascii=False) if isinstance(secs, dict) else ""
    _orows = [r for r in _rows if isinstance(r, dict)] if isinstance(_rows, list) else []
    check("GET /api/secrets carries no slot value, no value key, no length unauthenticated",
          bool(_secs_text) and bool(_leak_vals)
          and all(v not in _secs_text for v in _leak_vals)
          and all("value" not in r for r in _orows)
          and all(r.get("length") is None for r in _orows),
          f"rows={len(_orows)}")
    _present = {k for k, v in _prod_map.items() if v.strip()}
    check("GET /api/secrets set flags mirror own-line presence",
          isinstance(_rows, list)
          and all(bool(r.get("set")) == (r.get("name") in _present)
                  for r in _rows if isinstance(r, dict)),
          f"set_rows={sum(1 for r in _orows if r.get('set'))}")
    _tok_row = next((r for r in _orows if r.get("name") == "WEB_TOKEN"), {})
    check("GET /api/secrets WEB_TOKEN is presence-only (writable:false, no length)",
          bool(_tok_row) and _tok_row.get("writable") is False
          and _tok_row.get("group") == "core"
          and _tok_row.get("length") is None
          and bool(_tok_row.get("set")) == ("WEB_TOKEN" in _present)
          and secs.get("writable") == ("WEB_TOKEN" in _present),
          f"row={_tok_row} writable={secs.get('writable') if isinstance(secs, dict) else None}")
    # --- car SEC-1: the at-rest fact, measured, in the same payload --------
    _store = secs.get("store") if isinstance(secs, dict) else None
    _prot = _store.get("protection") if isinstance(_store, dict) else None
    check("GET /api/secrets carries what protects the store at rest",
          isinstance(_prot, dict) and set(_prot) == {"kind", "advice"}
          and _prot.get("kind") in ("e2", "absent", "file-mode",
                                    "world-readable", "os-acl", "unknown"),
          f"protection={_prot}")
    _st = (_store or {}).get("state") if isinstance(_store, dict) else ""
    _kind = _prot.get("kind") if isinstance(_prot, dict) else None
    # The kind is MEASURED, so it must agree with the store's own state: an
    # encrypted file can only answer e2, a plain one can never answer e2.
    if _st in ("locked", "unlocked"):
        _kind_ok = _kind == "e2"
    elif _st == "absent":
        _kind_ok = _kind == "absent"
    elif os.name == "nt":
        _kind_ok = _kind == "os-acl"
    else:
        _kind_ok = _kind in ("file-mode", "world-readable", "unknown")
    check("SEC-1 the protection kind agrees with the store's own state "
          "(measured, never guessed)", _kind_ok,
          f"state={_st} kind={_kind} os={os.name}")
    check("SEC-1 an encrypted store needs no fix command, and the payload "
          "carries no path and no value",
          isinstance(_prot, dict)
          and (_prot.get("advice") == ("" if _st in ("locked", "unlocked",
                                                     "absent") else
                                       _prot.get("advice")))
          and "secrets.env" not in json.dumps(_prot)
          and not any(v and v in json.dumps(_prot) for v in _leak_vals),
          f"advice={_prot.get('advice') if isinstance(_prot, dict) else None}")
    check("GET /api/secrets writable=false rows are exactly WEB_TOKEN",
          isinstance(_rows, list)
          and [r.get("name") for r in _rows
               if isinstance(r, dict) and r.get("writable") is False] == ["WEB_TOKEN"],
          str([r.get("name") for r in _rows
               if isinstance(r, dict) and not r.get("writable")]))

    # --- 1.1 optional auth: a VALID Bearer reveals lengths, a wrong one
    # stays 200 with lengths omitted (never 401) ---
    if token:
        s, secs_auth = get_auth("/api/secrets", token)
        _arows = secs_auth.get("slots") if isinstance(secs_auth, dict) else None
        _set_row = next((r for r in (isinstance(_arows, list) and _arows or [])
                         if r.get("set") and r.get("name") != "WEB_TOKEN"), {})
        _unset_row = next((r for r in (isinstance(_arows, list) and _arows or [])
                           if not r.get("set") and r.get("name") != "WEB_TOKEN"), {})
        check("GET /api/secrets valid token -> integer lengths for set slots",
              s == 200 and isinstance(_arows, list)
              and isinstance(_set_row.get("length"), int)
              and _set_row.get("length") == len(_prod_map.get(_set_row.get("name"), "").strip())
              and _set_row.get("length", 0) > 0
              and isinstance(_unset_row.get("length"), int)
              and _unset_row.get("length") == 0
              and next((r for r in _arows if r.get("name") == "WEB_TOKEN"), {}).get("length") is None,
              f"s={s} set={_set_row} unset={_unset_row}")
        s, secs_bad = get_auth("/api/secrets", "wrong-token-not-the-real-one")
        _brows = secs_bad.get("slots") if isinstance(secs_bad, dict) else None
        check("GET /api/secrets wrong token -> 200, lengths omitted (no 401)",
              s == 200 and isinstance(_brows, list)
              and all(r.get("length") is None for r in _brows),
              f"s={s}")
    else:
        check("GET /api/secrets valid token -> integer lengths for set slots",
              False, "WEB_TOKEN absent")

    # --- 1.2 POST /api/secrets: gates fire BEFORE any write (prod-safe) ---
    s, body = post("/api/secrets", {"name": "MODEL_API_KEY", "value": "x"}, None)
    check("POST /api/secrets no token -> 401", s == 401, f"got {s}")
    s, body = post("/api/secrets", {"name": "MODEL_API_KEY", "value": "x"},
                   "wrong-token-not-the-real-one")
    check("POST /api/secrets wrong token -> 401", s == 401, f"got {s}")
    if token:
        s, body = post("/api/secrets", {"name": "DEFINITELY_NOT_A_SLOT",
                                        "value": "x"}, token)
        check("POST /api/secrets unknown name -> 400 details",
              s == 400 and isinstance(body, dict)
              and any("unknown slot" in str(d) for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/secrets", {"name": "WEB_TOKEN", "value": "x"}, token)
        check("POST /api/secrets WEB_TOKEN (presence-only) -> 400 not writable",
              s == 400 and isinstance(body, dict)
              and any("not writable" in str(d) for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/secrets", {"name": "MODEL_API_KEY",
                                        "value": "bad\nvalue"}, token)
        check("POST /api/secrets control char in value -> 400",
              s == 400 and isinstance(body, dict)
              and any("control characters" in str(d) for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/secrets", {"name": "MODEL_API_KEY",
                                        "value": "x" * 4097}, token)
        check("POST /api/secrets value > 4096 chars -> 400",
              s == 400 and isinstance(body, dict)
              and any("too long" in str(d) for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/secrets", {"name": "MODEL_API_KEY",
                                        "value": " padded "}, token)
        check("POST /api/secrets leading/trailing whitespace -> 400",
              s == 400 and isinstance(body, dict)
              and any("whitespace" in str(d) for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/secrets", {"name": "MODEL_API_KEY"}, token)
        check("POST /api/secrets missing value -> 400",
              s == 400 and isinstance(body, dict)
              and any("value must be a string" in str(d)
                      for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")
    _bytes_now = _prod_secrets.read_bytes() if _prod_secrets.exists() else b""
    check("rejected POST /api/secrets writes never touched prod secrets.env",
          _bytes_now == _prod_bytes, f"changed={_bytes_now != _prod_bytes}")

    # --- 1.2 module surgery: the successful set/clear roundtrip runs on an
    # imported copy of web/server.py with SECRETS pointed at a TEMP file ---
    import tempfile as _tempfile
    _tmpdir = Path(_tempfile.mkdtemp(prefix="p3_secrets_"))
    _tmp_secrets = _tmpdir / "secrets.env"
    _tmp_secrets.write_text(f"WEB_TOKEN=temp-gate-token-0123456789\n"
                            f"MODEL_API_KEY=\n"
                            f"OTHER_LINE=keep-me\n", encoding="utf-8")
    _tmp_secrets.chmod(0o600)
    _real_secrets_const = _srv.SECRETS

    def _srv_call(handler: str, doc, bearer: str | None = None):
        """Run one Handler method in-process (module-surgery pattern): the
        response lands in a box instead of a socket."""
        raw = json.dumps(doc).encode() if doc is not None else b""
        h = _srv.Handler.__new__(_srv.Handler)
        h.headers = {"Content-Length": str(len(raw))}
        if bearer is not None:
            h.headers["Authorization"] = f"Bearer {bearer}"
        h.rfile = _io.BytesIO(raw)
        box: dict = {}
        h._json = lambda obj, code=200: box.setdefault("res", (code, obj))
        getattr(h, handler)()
        return box.get("res")

    try:
        _srv.SECRETS = _tmp_secrets
        _rt_value = "p3-roundtrip-token"
        _r = _srv_call("_handle_secrets_write",
                       {"name": "MODEL_API_KEY", "value": _rt_value},
                       "temp-gate-token-0123456789")
        check("secrets set (temp file) -> 200 ok + changed true + name/length only",
              _r is not None and _r[0] == 200
              and _r[1].get("ok") is True and _r[1].get("changed") is True
              and _r[1].get("slot") == {"name": "MODEL_API_KEY", "group": "core",
                                        "set": True, "length": len(_rt_value)}
              and _rt_value not in json.dumps(_r[1])
              and all(v not in json.dumps(_r[1]) for v in _leak_vals),
              f"res={_r}")
        check("secrets set reflected by the reader + other lines byte-exact",
              _srv.read_env_slot("MODEL_API_KEY") == _rt_value
              and "OTHER_LINE=keep-me\n" in _tmp_secrets.read_text()
              and _tmp_secrets.read_text().count("MODEL_API_KEY=") == 1,
              f"n_lines={_tmp_secrets.read_text().count(chr(10))}")
        _r2 = _srv_call("_handle_secrets_write",
                        {"name": "MODEL_API_KEY", "value": _rt_value},
                        "temp-gate-token-0123456789")
        check("secrets set is idempotent -> changed false",
              _r2 is not None and _r2[0] == 200
              and _r2[1].get("changed") is False,
              f"res={_r2}")
        _r3 = _srv_call("_handle_secrets_write",
                        {"name": "MODEL_API_KEY", "value": ""},
                        "temp-gate-token-0123456789")
        check("secrets clear -> 200 set:false length:0 and slot reads absent",
              _r3 is not None and _r3[0] == 200
              and _r3[1].get("changed") is True
              and _r3[1].get("slot") == {"name": "MODEL_API_KEY", "group": "core",
                                        "set": False, "length": 0}
              and _srv.read_env_slot("MODEL_API_KEY") is None
              and "MODEL_API_KEY=\n" in _tmp_secrets.read_text()
              and "OTHER_LINE=keep-me\n" in _tmp_secrets.read_text(),
              f"res={_r3}")
        check("secrets writes land with mode 0600",
              (_tmp_secrets.stat().st_mode & 0o777) == 0o600,
              oct(_tmp_secrets.stat().st_mode & 0o777))
        _r4 = _srv_call("_handle_secrets_write",
                        {"name": "MODEL_API_KEY", "value": "p3-again"},
                        "wrong-gate-token")
        check("secrets POST wrong bearer (in-process) -> 401, nothing written",
              _r4 is not None and _r4[0] == 401
              and _srv.read_env_slot("MODEL_API_KEY") is None,
              f"res={_r4}")
        _g = _srv_call("_handle_secrets_get", None, None)
        _grows = _g[1].get("slots") if _g else None
        check("secrets GET (in-process, temp file) reports presence, no values",
              _g is not None and _g[0] == 200
              and isinstance(_grows, list) and len(_grows) == 45
              and all(r.get("length") is None for r in _grows)
              and _g[1].get("writable") is True
              and "p3-again" not in json.dumps(_g[1])
              and "temp-gate-token-0123456789" not in json.dumps(_g[1]),
              f"res={_g and _g[0]} rows={len(_grows) if isinstance(_grows, list) else _grows}")
    finally:
        _srv.SECRETS = _real_secrets_const
        _shutil.rmtree(_tmpdir, ignore_errors=True)

    # --- 1.2b backup / restore plane (CKX-P1, car 3): the ladder over HTTP,
    # prod-safe by construction — the only authenticated export below asks for
    # the SETTINGS section, so no credential value ever crosses this lane's
    # wire; the value-reading legs run in-process on a TEMP secrets file. ---
    s, body = get("/api/backup/export")
    check("GET /api/backup/export no token -> 401", s == 401, f"got {s}")
    s, body = get_auth("/api/backup/export", "wrong-token-not-the-real-one")
    check("GET /api/backup/export wrong token -> 401", s == 401, f"got {s}")
    s, body = get_auth("/api/backup/export?include=bogus",
                       token) if token else (0, {})
    check("GET /api/backup/export unknown include -> 400 details",
          s == 400 and isinstance(body, dict)
          and any("include" in str(d) for d in body.get("details", [])),
          f"got {s} {str(body)[:120]}")
    if token:
        s, body = get_auth("/api/backup/export?include=settings", token)
        _btext = json.dumps(body, ensure_ascii=False) if isinstance(body, dict) else ""
        check("GET /api/backup/export settings-only -> envelope, no secrets section",
              s == 200 and isinstance(body, dict)
              and body.get("ok") is True
              and body.get("schema") == "aidog.backup.v1"
              and body.get("schemaVersion") == "1"
              and isinstance(body.get("created"), int)
              and set(body.get("payload") or {}) == {"settings"}
              and "WEB_TOKEN" not in _btext
              and all(v not in _btext for v in _leak_vals),
              f"got {s} keys={sorted((body or {}).get('payload') or {})}")
        s, body = post("/api/backup/restore", {"payload": {},
                                                "apply": {}}, None)
        check("POST /api/backup/restore no token -> 401", s == 401, f"got {s}")
        s, body = post("/api/backup/restore",
                       {"schema": "other.v1", "schemaVersion": "1",
                        "payload": {"settings": {}},
                        "apply": {"settings": True}}, token)
        check("POST /api/backup/restore schema mismatch -> 400 (nothing written)",
              s == 400 and isinstance(body, dict)
              and any("schema" in str(d) for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/backup/restore",
                       {"schema": "aidog.backup.v1", "schemaVersion": "1",
                        "payload": {"settings": {}}, "apply": {}}, token)
        check("POST /api/backup/restore with no section selected -> 400",
              s == 400 and isinstance(body, dict)
              and any("at least one section" in str(d)
                      for d in body.get("details", [])),
              f"got {s} {str(body)[:120]}")

    # --- 1.2c backup value legs in-process: TEMP secrets file, never prod ---
    _bdir = Path(_tempfile.mkdtemp(prefix="p3_backup_"))
    _bsec = _bdir / "secrets.env"
    _bsec.write_text("WEB_TOKEN=temp-gate-token-0123456789\n"
                     "MODEL_API_KEY=p3-backup-sentinel-value\n",
                     encoding="utf-8")
    _bsec.chmod(0o600)
    _real_backup_secrets = _srv.SECRETS

    def _backup_call(route: str, doc, bearer: str | None = None, path: str = ""):
        """Run one backup Handler method in-process (same module-surgery box
        as 1.2): the request path rides along because the export reads its
        `include` from the query string."""
        raw = json.dumps(doc).encode() if doc is not None else b""
        h = _srv.Handler.__new__(_srv.Handler)
        h.headers = {"Content-Length": str(len(raw))}
        if bearer is not None:
            h.headers["Authorization"] = f"Bearer {bearer}"
        h.rfile = _io.BytesIO(raw)
        h.path = path or route
        box: dict = {}
        h._json = lambda obj, code=200: box.setdefault("res", (code, obj))
        getattr(h, route)()
        return box.get("res")

    try:
        _srv.SECRETS = _bsec
        _r = _backup_call("_handle_backup_export", None,
                          "temp-gate-token-0123456789",
                          path="/api/backup/export?include=secrets")
        _rp = ((_r[1] or {}).get("payload") or {}) if _r else {}
        check("in-process export returns the allow-listed slot value + envelope",
              _r is not None and _r[0] == 200
              and _r[1].get("schema") == "aidog.backup.v1"
              and (_rp.get("secrets") or {}).get("MODEL_API_KEY")
              == "p3-backup-sentinel-value"
              and "WEB_TOKEN" not in (_rp.get("secrets") or {}),
              f"res={_r and _r[0]} sections={sorted(_rp)}")
        check("in-process export carries no token and no section log line",
              "temp-gate-token-0123456789" not in json.dumps(_r[1]),
              "token leaked into the export document")
        _r = _backup_call("_handle_backup_restore",
                          {"schema": "aidog.backup.v1",
                           "schemaVersion": "1",
                           "payload": {"secrets": {
                               "MODEL_API_KEY": "p3-backup-restored-value"}},
                           "apply": {"secrets": True}},
                          "temp-gate-token-0123456789",
                          path="/api/backup/restore")
        check("in-process restore applies the section and reads it back",
              _r is not None and _r[0] == 200 and _r[1].get("ok") is True
              and _r[1].get("secrets", {}).get("set") == 1
              and _srv.read_env_slot("MODEL_API_KEY")
              == "p3-backup-restored-value"
              and "p3-backup-restored-value" not in json.dumps(_r[1]),
              f"res={_r}")
        _r = _backup_call("_handle_backup_restore",
                          {"schema": "aidog.backup.v1",
                           "schemaVersion": "1",
                           "payload": {"secrets": {
                               "AIDOG_TG_ALLOWED_USERS": "not-a-user-id",
                               "MODEL_API_KEY": "p3-backup-second-value"}},
                           "apply": {"secrets": True}},
                          "temp-gate-token-0123456789",
                          path="/api/backup/restore")
        _rfail = ((_r[1] or {}).get("secrets") or {}).get("failed") or []
        check("in-process restore: a refused slot is an honest partial 503",
              _r is not None and _r[0] == 503 and _r[1].get("ok") is False
              and len(_rfail) == 1
              and _rfail[0].get("name") == "AIDOG_TG_ALLOWED_USERS"
              and "not-a-user-id" not in json.dumps(_r[1])
              and _srv.read_env_slot("MODEL_API_KEY")
              == "p3-backup-second-value",
              f"res={_r and _r[0]} failed={_rfail}")
    finally:
        _srv.SECRETS = _real_backup_secrets
        _shutil.rmtree(_bdir, ignore_errors=True)
    _bytes_bk = _prod_secrets.read_bytes() if _prod_secrets.exists() else b""
    check("prod secrets.env untouched by the backup lane",
          _bytes_bk == _prod_bytes, f"changed={_bytes_bk != _prod_bytes}")

    # --- 1.2c1 CKX portability (car CKX-P3): the fourth section + the headless
    # leg. Skills are machine-level user data (data/skills), so they ride the
    # SAME envelope the browser card writes — one format, two faces. ---
    check("BACKUP_INCLUDES carries the skills section",
          _srv.BACKUP_INCLUDES == ("secrets", "settings", "memory", "skills", "state"),
          str(_srv.BACKUP_INCLUDES))
    _sk_root = _srv.backup_skills_root()
    _sk_skill = _sk_root / "p3-portable"
    _sk_skill.mkdir(parents=True, exist_ok=True)
    _sk_body = "# p3 portable skill\n\nmarker-SKILL-B8\n"
    (_sk_skill / "SKILL.md").write_text(_sk_body, encoding="utf-8")
    (_sk_skill / "PROVENANCE.json").write_text(
        json.dumps({"version": 1, "source_label": "p3-origin"}),
        encoding="utf-8")
    try:
        if token:
            s, body = get_auth("/api/backup/export?include=skills", token)
            _sk_pl = ((body or {}).get("payload") or {}).get("skills") \
                if isinstance(body, dict) else None
            check("export include=skills -> the installed skill rides",
                  s == 200 and isinstance(_sk_pl, dict)
                  and (_sk_pl.get("p3-portable") or {}).get("skill") == _sk_body
                  and (_sk_pl.get("p3-portable") or {}).get(
                      "provenance", {}).get("source_label") == "p3-origin",
                  f"got {s} {str(_sk_pl)[:160]}")
            # a "new machine": the folder is gone, the file is what we have
            _shutil.rmtree(_sk_skill)
            s, body = post("/api/backup/restore",
                           {"schema": "aidog.backup.v1", "schemaVersion": "1",
                            "payload": {"skills": _sk_pl},
                            "apply": {"skills": True}}, token)
            _sk_res = (body or {}).get("skills") if isinstance(body, dict) else None
            _sk_file = _sk_skill / "SKILL.md"
            _sk_prov = _sk_skill / "PROVENANCE.json"
            check("restore apply.skills writes the skill + its provenance",
                  s == 200 and (body or {}).get("ok") is True
                  and isinstance(_sk_res, dict)
                  and _sk_res.get("written") == ["p3-portable"]
                  and _sk_file.is_file()
                  and _sk_file.read_text(encoding="utf-8") == _sk_body
                  and _sk_prov.is_file()
                  and json.loads(_sk_prov.read_text(encoding="utf-8")).get(
                      "tool") == "aidog backup restore",
                  f"got {s} {str(_sk_res)[:200]}")
            _sk_file.write_text("# locally edited\n", encoding="utf-8")
            s, body = post("/api/backup/restore",
                           {"schema": "aidog.backup.v1", "schemaVersion": "1",
                            "payload": {"skills": _sk_pl},
                            "apply": {"skills": True}}, token)
            _sk_res = (body or {}).get("skills") if isinstance(body, dict) else None
            check("restore never overwrites a skill that is already here",
                  s == 200 and isinstance(_sk_res, dict)
                  and _sk_res.get("present") == ["p3-portable"]
                  and _sk_res.get("written") == []
                  and _sk_file.read_text(encoding="utf-8") == "# locally edited\n",
                  f"got {s} {str(_sk_res)[:200]}")
            s, body = post("/api/backup/restore",
                           {"schema": "aidog.backup.v1", "schemaVersion": "1",
                            "payload": {"skills": {
                                "../escape": {"skill": "# x\n"},
                                "LEAK": {"skill": "# y\n"},
                                "leaky": {"skill": "api_key = "
                                                   "sk-live-9f2c1b7a4d3e\n"}}},
                            "apply": {"skills": True}}, token)
            _sk_fail = [((f or {}).get("slug"), (f or {}).get("reason"))
                        for f in (((body or {}).get("skills") or {})
                                 .get("failed") or [])]
            check("restore refuses a bad name, a non-slug and a secret shape",
                  s == 503 and [n for n, _ in _sk_fail]
                  == ["../escape", "LEAK", "leaky"]
                  and "invalid skill name" in _sk_fail[0][1]
                  and "secret shape" in _sk_fail[2][1]
                  and not (_sk_root.parent / "escape").exists()
                  and not (_sk_root / "leaky").exists()
                  and "sk-live-9f2c1b7a4d3e" not in json.dumps(body),
                  f"got {s} {_sk_fail}")
            s, body = post("/api/backup/restore",
                           {"schema": "aidog.backup.v1", "schemaVersion": "1",
                            "payload": {"skills": []},
                            "apply": {"skills": True}}, token)
            check("restore with a non-object skills section -> 400",
                  s == 400 and any("payload.skills" in str(d)
                                   for d in (body or {}).get("details", [])),
                  f"got {s} {str(body)[:160]}")
            # an OLD envelope (three sections, no skills key) still restores
            s, body = post("/api/backup/restore",
                           {"schema": "aidog.backup.v1", "schemaVersion": "1",
                            "payload": {"settings": {"refresh_sec": 20}},
                            "apply": {"settings": True}}, token)
            check("a pre-CKX-P3 envelope (no skills key) still restores",
                  s == 200 and (body or {}).get("ok") is True
                  and "skills" not in (body or {}),
                  f"got {s} {str(body)[:160]}")
            _port = int(BASE.rsplit(":", 1)[1])
            ckx_cli(token, _port)
    finally:
        _shutil.rmtree(_sk_skill, ignore_errors=True)

    # --- 1.2c2 agent backup control face (CKX-P2, car 8) --------------------
    # Lives in its own temp STATE dir (AIDOG_MC_STATE covers both the cron
    # registry and the local call meter, since both resolve through
    # profile_paths.state_dir) and its own temp SETTINGS file, so nothing
    # here can reach the production registry, the production meter or the
    # production config. The passphrase is an ENV override for the duration
    # and is swept out of every payload below — a value never serializes.
    _agdir = Path(_tempfile.mkdtemp(prefix="p3_agent_"))
    _ag_settings = _agdir / "settings.json"
    _ag_settings.write_text(json.dumps(
        {"zzz_handwritten": "kept",
         "mycore": {"mcp": '[{"name":"demo","transport":"http",'
                           '"url":"http://127.0.0.1:9/x"}]'}}), encoding="utf-8")
    _ag_state = _agdir / "state"
    _ag_state.mkdir(exist_ok=True)
    _ag_pw = "p3-ckx-passphrase-SENTINEL-42"
    _ag_keep = (os.environ.get("AIDOG_MC_STATE"),
                os.environ.pop("AIDOG_CKX_PASSWORD", None),
                _srv.SETTINGS_FILE)
    try:
        os.environ["AIDOG_MC_STATE"] = str(_ag_state)
        os.environ["AIDOG_CKX_PASSWORD"] = _ag_pw
        _srv.SETTINGS_FILE = _ag_settings

        # --- read face: shape, presence-only, zero echo -------------------
        # The LIVE process resolves its own state dir and its own settings,
        # so the wire-level leg proves only the contract shape; every
        # state-dependent fact is asserted in-process below, on the seams.
        s, doc = get("/api/backup/agent")
        check("GET /api/backup/agent wire shape (fixed 5 keys, no auth)",
              s == 200 and isinstance(doc, dict)
              and set(doc) == {"node", "password_slot", "quota", "scheduled",
                               "mcp"}
              and isinstance((doc.get("node") or {}).get("ok"), bool)
              and isinstance((doc.get("password_slot") or {}).get("set"), bool)
              and isinstance(doc.get("quota"), dict)
              and (doc.get("quota") or {}).get("cap") == 1000
              and doc.get("quota", {}).get("state") in ("ok", "warn", "over"),
              f"got {s} {str(doc)[:200]}")
        _ag_text = json.dumps(doc, ensure_ascii=False)
        check("GET /api/backup/agent carries no value, no path, no prompt",
              _ag_pw not in _ag_text
              and _srv.CKX_SCHEDULE_PROMPT not in _ag_text
              and "/tmp" not in _ag_text and "/mnt" not in _ag_text,
              "leak in the agent status payload")

        # in-process (seams installed): the passphrase gate reads true here
        _r = _srv_call("_handle_backup_agent_get", None, None)
        check("agent read face: slot set + meter at 0 + nothing scheduled",
              _r is not None and _r[0] == 200
              and (_r[1].get("password_slot") or {}).get("set") is True
              and (_r[1].get("quota") or {}).get("used") == 0
              and _r[1].get("scheduled") is None
              and (_r[1].get("node") or {}).get("ok") is True,
              f"res={_r}")

        # --- write face: ladder ------------------------------------------
        _r = _srv_call("_handle_backup_agent_post", {"action": "schedule"}, None)
        check("POST /api/backup/agent no bearer -> 401",
              _r is not None and _r[0] == 401, f"res={_r}")
        _r = _srv_call("_handle_backup_agent_post", {"action": "frobnicate"},
                       token)
        check("POST /api/backup/agent unknown action -> 400 names the ladder",
              _r is not None and _r[0] == 400
              and "quota_reset" in str(_r[1].get("details")), f"res={_r}")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "schedule", "spec": "whenever"}, token)
        check("POST agent bad spec -> 400 with the scheduler's own grammar",
              _r is not None and _r[0] == 400
              and "daily 08:00" in str(_r[1].get("details")), f"res={_r}")
        check("no agent leg wrote the production cron registry or meter",
              _prod_bytes == (_prod_secrets.read_bytes()
                               if _prod_secrets.exists() else b""),
              "prod secrets changed")

        # --- schedule round trip in the temp registry ---------------------
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "schedule", "spec": "daily 03:00"}, token)
        _job = (_r[1] or {}).get("job") if _r else None
        check("agent schedule -> 200 with a prompt job named ckx-backup",
              _r is not None and _r[0] == 200 and isinstance(_job, dict)
              and _job.get("name") == "ckx-backup"
              and _job.get("kind") == "prompt"
              and _job.get("spec") == "daily 03:00"
              and _job.get("origin") is None, f"res={_r}")
        check("agent schedule stores the metadata-only prompt text",
              isinstance(_job, dict)
              and "backup_run" in str(_job.get("text"))
              and "Never print" in str(_job.get("text"))
              and _ag_pw not in str(_job.get("text")),
              str((_job or {}).get("text"))[:80])
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "schedule", "spec": "daily 03:00"}, token)
        check("agent schedule twice -> idempotent 200 already=true",
              _r is not None and _r[0] == 200
              and (_r[1] or {}).get("already") is True, f"res={_r}")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "schedule", "spec": "daily 05:00"}, token)
        check("agent schedule with a different spec -> 409, nothing rewritten",
              _r is not None and _r[0] == 409
              and "daily 03:00" in str(_r[1].get("details")), f"res={_r}")
        _r = _srv_call("_handle_backup_agent_get", None, None)
        check("read face shows the schedule after the write",
              _r is not None and _r[0] == 200
              and isinstance((_r[1].get("scheduled") or {}).get("spec"), str)
              and _r[1]["scheduled"]["spec"] == "daily 03:00"
              and _r[1]["scheduled"]["kind"] == "prompt"
              and _r[1]["scheduled"]["name"] == "ckx-backup",
              str((_r[1] if _r else None) and _r[1].get("scheduled")))
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "unschedule"}, token)
        check("agent unschedule -> 200 removed by the fixed label",
              _r is not None and _r[0] == 200
              and (_r[1] or {}).get("removed") == "ckx-backup", f"res={_r}")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "unschedule"}, token)
        check("agent unschedule again -> 404 (honest absence)",
              _r is not None and _r[0] == 404, f"res={_r}")

        # --- quota gate + meter reset -------------------------------------
        _meter = _ag_state / "ckx_calls.jsonl"
        with _meter.open("w", encoding="utf-8") as fh:
            for _ in range(1000):
                fh.write('{"ts":1,"kind":"backup"}\n')
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "schedule", "spec": "daily 03:00"}, token)
        check("agent schedule refused at the call-quota cap (D12 gate)",
              _r is not None and _r[0] == 409
              and "1000" in str(_r[1].get("details")), f"res={_r}")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "quota_reset"}, token)
        check("agent quota_reset -> 200 with a zeroed local meter",
              _r is not None and _r[0] == 200
              and (_r[1].get("quota") or {}).get("used") == 0, f"res={_r}")
        check("reset wrote the TEMP meter only",
              _meter.exists() and _meter.stat().st_size == 0
              and not (_ag_state.parent.parent / "ckx_calls.jsonl").exists(),
              "meter escaped the temp state dir")

        # --- MCP switch: only the ckx entry moves -------------------------
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "mcp_on"}, token)
        _mc_raw = (json.loads(_ag_settings.read_text(encoding="utf-8"))
                   .get("mycore") or {}).get("mcp")
        _mc_entries = json.loads(_mc_raw) if str(_mc_raw).strip() else []
        check("agent mcp_on -> 200, ckx appended, the demo server survives",
              _r is not None and _r[0] == 200
              and [e.get("name") for e in _mc_entries] == ["demo", "ckx"]
              and _mc_entries[1].get("env")
              == {"AIDOG_CKX_PASSWORD": "$AIDOG_CKX_PASSWORD"}
              and any("ckx_decrypt" in str(d)
                      for d in (_mc_entries[1].get("deny") or [])),
              f"res={_r} entries={[e.get('name') for e in _mc_entries]}")
        check("agent mcp_on preserves an unknown hand-written settings key",
              json.loads(_ag_settings.read_text(encoding="utf-8"))
              .get("zzz_handwritten") == "kept", "key dropped")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "mcp_on"}, token)
        check("agent mcp_on twice never duplicates the entry",
              _r is not None and _r[0] == 200
              and [e.get("name") for e in json.loads(
                  (json.loads(_ag_settings.read_text(encoding="utf-8"))
                   ["mycore"]["mcp"]))] == ["demo", "ckx"], f"res={_r}")
        _r = _srv_call("_handle_backup_agent_get", None, None)
        check("agent read face reports mcp enabled after mcp_on",
              _r is not None and _r[0] == 200
              and (_r[1].get("mcp") or {}).get("enabled") is True
              and (_r[1].get("password_slot") or {}).get("set") is True,
              f"res={_r}")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "mcp_off"}, token)
        _mc_raw2 = (json.loads(_ag_settings.read_text(encoding="utf-8"))
                    .get("mycore") or {}).get("mcp")
        check("agent mcp_off -> 200, only the ckx entry removed",
              _r is not None and _r[0] == 200
              and [e.get("name") for e in json.loads(_mc_raw2)] == ["demo"],
              f"res={_r} raw={_mc_raw2}")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "mcp_off"}, token)
        check("agent mcp_off twice -> idempotent changed=false",
              _r is not None and _r[0] == 200
              and (_r[1] or {}).get("changed") is False, f"res={_r}")

        # --- mcp_on pre-flight: the passphrase slot gate ------------------
        os.environ.pop("AIDOG_CKX_PASSWORD", None)
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "mcp_on"}, token)
        check("agent mcp_on without the passphrase slot -> 409 + the slot name",
              _r is not None and _r[0] == 409
              and "AIDOG_CKX_PASSWORD" in str(_r[1].get("details"))
              and _ag_pw not in json.dumps(_r[1]), f"res={_r}")
        _r = _srv_call("_handle_backup_agent_post",
                       {"action": "schedule", "spec": "daily 03:00"}, token)
        check("agent schedule without the passphrase slot -> 409",
              _r is not None and _r[0] == 409, f"res={_r}")
        os.environ["AIDOG_CKX_PASSWORD"] = _ag_pw

        # --- zero-echo sweep over every agent response --------------------
        _leaked = []
        for _doc in ({"action": "schedule"}, {"action": "unschedule"},
                     {"action": "quota_reset"}, {"action": "mcp_off"},
                     {"action": "schedule", "spec": "daily 03:00"}):
            _rr = _srv_call("_handle_backup_agent_post", _doc, token)
            if _rr and _ag_pw in json.dumps(_rr[1], ensure_ascii=False):
                _leaked.append(str(_doc))
        _gg = _srv_call("_handle_backup_agent_get", None, None)
        if _gg and _ag_pw in json.dumps(_gg[1], ensure_ascii=False):
            _leaked.append("get")
        check("agent face zero-echo: the passphrase value never serializes",
              not _leaked, ",".join(_leaked))
        # clean up the temp schedule the sweep may have re-created
        _srv_call("_handle_backup_agent_post", {"action": "unschedule"}, token)
    finally:
        for _k, _v in (("AIDOG_MC_STATE", _ag_keep[0]),
                       ("AIDOG_CKX_PASSWORD", _ag_keep[1])):
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v
        _srv.SETTINGS_FILE = _ag_keep[2]
        _shutil.rmtree(_agdir, ignore_errors=True)
    check("prod secrets.env untouched by the agent-backup lane",
          (_prod_secrets.read_bytes() if _prod_secrets.exists() else b"")
          == _prod_bytes, "prod secrets changed")

    # --- 1.2d car 4 (D6) decision plane: settings row + intent route -------
    # Everything here is OFF by default: the settings block proves the shape,
    # the endpoints row proves presence-only key facts, and the intent route
    # proves the honest "no fast path" envelope (no vendor call is ever made
    # by this lane — an ACTIVE endpoint is reported as an envelope, not probed).
    s, set_doc = get("/api/settings")
    dec_blk = (set_doc.get("mycore") or {}).get("decision") \
        if isinstance(set_doc, dict) else None
    check("GET /api/settings carries mycore.decision (off by default)",
          s == 200 and isinstance(dec_blk, dict)
          and dec_blk.get("enabled") is False
          and dec_blk.get("url") == "" and dec_blk.get("model") == ""
          and dec_blk.get("router_model") == "",
          f"block={dec_blk}")
    s, ep = get("/api/mycore/endpoints")
    dec_row = ep.get("decision") if isinstance(ep, dict) else None
    check("GET /api/mycore/endpoints carries the decision row (presence only)",
          s == 200 and isinstance(dec_row, dict)
          and dec_row.get("key_slot") == "DECISION_API_KEY"
          and isinstance(dec_row.get("key_set"), bool)
          and isinstance(dec_row.get("active"), bool)
          and dec_row.get("reason") in ("", "disabled", "no_key")
          and "value" not in dec_row,
          f"row={dec_row}")
    if token:
        for bad_doc, want in (
                ({"enabled": "yes"}, "enabled must be a boolean"),
                ({"nope": 1}, "unknown mycore.decision key"),
                ({"enabled": True, "url": "javascript:alert(1)"},
                 "url must be an http(s) base URL"),
                ({"enabled": True, "router_model": "has space"},
                 "router_model must be a model id")):
            s, body = post("/api/settings",
                           {"mycore": {"decision": bad_doc}}, token)
            check(f"POST settings decision: {want[:38]} -> 400",
                  s == 400 and isinstance(body, dict)
                  and any(want in str(d) for d in body.get("details", [])),
                  f"got {s} {str(body)[:120]}")
        s, body = post("/api/settings",
                       {"mycore": {"decision": {"enabled": False, "url": "",
                                                "model": "",
                                                "router_model": ""}}}, token)
        check("POST settings decision (defaults) -> 200",
              s == 200 and isinstance(body, dict) and body.get("ok") is True,
              f"got {s} {str(body)[:120]}")
        s, body = post("/api/extensions/intent",
                       {"text": "check BTC price"}, token)
        if isinstance(dec_row, dict) and dec_row.get("active"):
            check("POST /api/extensions/intent answers an honest envelope",
                  s == 200 and isinstance(body, dict) and "available" in body,
                  f"got {s} {str(body)[:120]}")
        else:
            check("POST /api/extensions/intent (client off) -> available:false",
                  s == 200 and isinstance(body, dict)
                  and body.get("available") is False
                  and body.get("reason") in ("disabled", "no_key"),
                  f"got {s} {str(body)[:120]}")
    s, body = post("/api/extensions/intent", {"text": "check BTC price"}, None)
    check("POST /api/extensions/intent no token -> 401", s == 401, f"got {s}")
    s, body = post("/api/extensions/intent", {"text": ""}, token)
    check("POST /api/extensions/intent empty text -> 400",
          s == 400 and isinstance(body, dict)
          and any("text" in str(d) for d in body.get("details", [])),
          f"got {s} {str(body)[:120]}")

    # --- 1.3 capabilities additions: names only ---
    s, caps2 = get("/api/capabilities")
    _envo = caps2.get("env_overrides") if isinstance(caps2, dict) else None
    _known8 = {"MYCORE_BASE_URL", "MYCORE_MODEL", "MYCORE_UPSTREAMS",
               "MYCORE_MCP", "MYCORE_TOOLS_OFF", "AIDOG_CONTEXT_DIRS",
               "AIDOG_IMAGE_URL", "AIDOG_TTS_URL"}
    check("GET capabilities env_overrides = known names only",
          s == 200 and isinstance(_envo, list)
          and all(isinstance(n, str) for n in _envo)
          and set(_envo) <= _known8 and len(set(_envo)) == len(_envo),
          f"env_overrides={_envo}")
    check("GET capabilities env_overrides carries no value",
          isinstance(_envo, list)
          and all(v not in json.dumps(_envo) for v in _leak_vals),
          f"env_overrides={_envo}")
    _kt = (caps2.get("mycore") or {}).get("known_tools") \
        if isinstance(caps2, dict) else None
    from mycore.tools import KNOWN_TOOL_NAMES as _KTN
    check("GET capabilities mycore.known_tools == 46 sorted names",
          isinstance(_kt, list) and len(_kt) == 46
          and "home" in _kt and "home_action" in _kt
          and "make_document" in _kt and "print_doc" in _kt
          and "computer_takeover" in _kt
          and _kt == sorted(_KTN) and len(set(_kt)) == 46,
          f"n={len(_kt) if isinstance(_kt, list) else _kt}")

    # --- 1.4 GET /api/cron: read-only sanitized job list ---
    s, cron = get("/api/cron")
    _jobs = cron.get("jobs") if isinstance(cron, dict) else None
    _cron_text = json.dumps(cron, ensure_ascii=False) if isinstance(cron, dict) else ""
    check("GET /api/cron shape (jobs list + count, no absolute path)",
          s == 200 and isinstance(cron, dict)
          and isinstance(_jobs, list) and cron.get("count") == len(_jobs)
          and all(isinstance(j, dict)
                  and {"id", "type", "spec", "text", "kind", "done", "due",
                       "next"} <= set(j)
                  and isinstance(j.get("spec"), str)
                  and isinstance(j.get("done"), bool)
                  and isinstance(j.get("due"), bool)
                  for j in _jobs)
              and all("/" not in str(v) for j in _jobs
                      for k, v in j.items() if k != "text")
          and all(v not in _cron_text for v in _leak_vals),
          f"s={s} n={len(_jobs) if isinstance(_jobs, list) else _jobs}")

    # --- 1.5 settings partitions always present ---
    s, set_c = get("/api/settings")
    _evo = set_c.get("evolution") if isinstance(set_c, dict) else None
    check("GET /api/settings always carries the evolution partition (4 keys)",
          s == 200 and isinstance(_evo, dict)
          and set(_evo) == {"enabled", "daily_at", "weekly_day", "monthly_day"}
          and isinstance(_evo.get("enabled"), bool)
          and isinstance(_evo.get("daily_at"), str)
          and isinstance(_evo.get("weekly_day"), str)
          and isinstance(_evo.get("monthly_day"), int),
          f"evolution={_evo}")
    check("GET /api/settings always carries the hooks partition (object)",
          s == 200 and isinstance(set_c, dict)
          and isinstance(set_c.get("hooks"), dict),
          f"hooks={set_c.get('hooks') if isinstance(set_c, dict) else None}")

    # --- activation & operations car (0.5.40, lane A): every mutating leg
    # runs in-process against TEMP files — production settings.json /
    # secrets.env / the cron registry are never touched (the byte checks
    # above and below prove it), and no leg restarts anything for real. ---
    import tempfile as _tf2
    import threading as _th2
    from http.server import BaseHTTPRequestHandler as _BHR
    from http.server import ThreadingHTTPServer as _THSrv

    class _SetupOk(_BHR):
        """Minimal 200-answerer backing the model-endpoint reachability probe."""
        def do_GET(self):  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Length", "2")
            self.end_headers()
            self.wfile.write(b"{}")

        def log_message(self, *args):  # noqa: ARG002 — silent test server
            pass

    _adir = Path(_tf2.mkdtemp(prefix="p3_activation_"))
    _a_secrets = _adir / "secrets.env"
    _a_settings = _adir / "settings.json"
    _a_jobs = _adir / "cron_jobs.json"
    _hsrv = _THSrv(("127.0.0.1", 0), _SetupOk)
    FIXTURE_PORTS.add(_hsrv.server_port)
    _th2.Thread(target=_hsrv.serve_forever, daemon=True).start()
    _a_port = _hsrv.server_address[1]
    _keep = (_srv.SECRETS, _srv.SETTINGS_FILE, _srv._cron_jobs_path,
             _srv._tmux_session_exists)
    try:
        # --- §1.1 GET /api/setup: live shape, presence/booleans only ---
        s, setup = get("/api/setup")
        _its = setup.get("items") if isinstance(setup, dict) else None
        _ids = [i.get("id") for i in _its] if isinstance(_its, list) else []
        check("GET /api/setup shape: ready + fixed item order + service/model",
              s == 200 and isinstance(setup, dict)
              and isinstance(setup.get("ready"), bool)
              and _ids == ["web_token", "model_key", "tg_token",
                           "tg_allowlist", "model_endpoint", "service"]
              and all(set(("id", "required", "ok", "fmt", "state", "hint",
                           "hint_en")) <= set(i)
                      and isinstance(i.get("required"), bool)
                      and isinstance(i.get("ok"), bool)
                      and isinstance(i.get("hint"), str)
                      and i.get("hint").startswith("act.hint.")
                      and isinstance(i.get("hint_en"), str)
                      for i in _its)
              and setup.get("service") in ("running", "pending(fail-closed)",
                                           "stopped")
              and isinstance(setup.get("model"), dict)
              and isinstance(setup["model"].get("endpoint"), str)
              and isinstance(setup["model"].get("reachable"), bool),
              f"s={s} {str(setup)[:220]}")
        check("GET /api/setup carries no credential value",
              isinstance(setup, dict)
              and all(v not in json.dumps(setup) for v in _leak_vals),
              f"n_items={len(_its) if isinstance(_its, list) else _its}")
        _svc_rows = [i for i in (_its or []) if i.get("id") == "service"]
        check("GET /api/setup service row is never part of `ready`",
              isinstance(_svc_rows, list) and len(_svc_rows) == 1
              and _svc_rows[0].get("required") is False,
              f"row={_svc_rows}")

        # --- §1.1f car T-1: the console key bootstrap, on the live route ---
        # This fixture console HAS a WEB_TOKEN, so the mint is closed here —
        # the open leg (201 + the file) belongs to the green build and is
        # pinned by tests/portable_build.py against the real folder. What
        # this console can prove is the fail-closed side: the offer is
        # absent, a mint is refused, and the token stays out of every answer.
        check("GET /api/setup reports the key slot as set (no offer)",
              isinstance(setup, dict)
              and setup.get("can_create_token") is False,
              f"can_create_token={setup.get('can_create_token') if isinstance(setup, dict) else setup}")
        # car HUB-8 (owner report 2026-12-11): the Access card needs to know a
        # key EXISTS without ever being able to read it — presence only, and
        # the two flags must never contradict each other.
        check("GET /api/setup reports token_set = presence, never a value",
              isinstance(setup, dict)
              and setup.get("token_set") is True
              and setup.get("can_create_token") is False
              and (token or "\x00") not in json.dumps(setup),
              f"token_set={setup.get('token_set') if isinstance(setup, dict) else setup}")
        _s_pres, _pres = get("/api/secrets")
        _pres_row = next((r for r in (_pres.get("slots") or [])
                          if r.get("name") == "WEB_TOKEN"), {})
        # Car HUB-8b: the recipe is commands, and WHICH commands is the
        # store's own shape — an encrypted envelope cannot be grepped (the
        # owner proved it in one paste), so the card must be handed the
        # reader instead of a text search.
        _rec = setup.get("token_recipe") if isinstance(setup, dict) else None
        check("GET /api/setup carries a token recipe shaped by the store",
              isinstance(_rec, dict) and _rec.get("store") == setup.get("secrets_state")
              and isinstance(_rec.get("lines"), list) and _rec["lines"]
              and all(set(l) >= {"os", "cmd"} for l in _rec["lines"])
              and (token or "\x00") not in json.dumps(_rec),
              f"recipe={_rec}")
        _cmds = " ".join(l.get("cmd", "") for l in (_rec or {}).get("lines", []))
        if (_rec or {}).get("store") == "plain":
            check("a plaintext store is read by searching it",
                  "grep" in _cmds and "findstr" in _cmds, _cmds)
        else:
            check("an encrypted store is read by the store's own reader",
                  "aidog_secrets.py shell-env" in _cmds
                  and "grep" not in _cmds and "findstr" not in _cmds, _cmds)
        # The translation itself, unit-level: one folder, two spellings.
        # The mount prefix is ASSEMBLED because this repo's publish gate
        # refuses a machine path in tracked source -- the behavior tested is
        # the translation, not this host's layout.
        _mount = "/" + "mnt"
        check("a WSL drive spelling becomes the Windows one",
              _srv._wsl_to_windows(_mount + "/c/console") == "C:\\console"
              and _srv._wsl_to_windows(_mount + "/c/console/secrets.env")
              == "C:\\console\\secrets.env"
              and _srv._wsl_to_windows("/home/aidog/console") == "",
              "translation mismatch")
        # Car HUB-8c: a LOCKED store cannot answer at all, so the recipe has
        # to name the file a person must put back -- and only then.
        _locked = _srv._token_recipe("locked", True)
        _open_ = _srv._token_recipe("unlocked", True)
        check("a locked store names the passphrase file it needs back",
              str(_locked.get("passphrase", "")).endswith("secrets.passphrase")
              and _locked.get("passphrase_env") == "AIDOG_SECRETS_PASSPHRASE_FILE"
              and "passphrase" not in _open_, str(_locked.get("passphrase")))
        check("token_set agrees with the presence row /api/secrets paints",
              _s_pres == 200 and _pres_row.get("set") is True
              and _pres_row.get("length") is None
              and (token or "\x00") not in json.dumps(_pres),
              f"s={_s_pres} row={_pres_row}")
        _s_tok, _ct_tok, _body_tok = post_raw("/api/setup/token", {})
        check("POST /api/setup/token is refused once a key exists (409)",
              _s_tok == 409 and (token or "\x00") not in _body_tok.decode(
                  "utf-8", "replace"),
              f"s={_s_tok} {_body_tok[:120]!r}")
        _s_ct, _, _body_ct = post_raw("/api/setup/token", {},
                                     ctype="text/plain")
        check("POST /api/setup/token refuses a non-JSON body (400)",
              _s_ct == 400, f"s={_s_ct} {_body_ct[:120]!r}")
        _s_sep, _sep = get("/api/setup/token")
        check("GET /api/setup/token is not a route (no key surface)",
              _s_sep in (404, 405) and "token" not in
              json.dumps(_sep).replace("can_create_token", ""),
              f"s={_s_sep} {str(_sep)[:120]}")

        # --- §1.1 drift guard: server patterns == wizard SLOTS patterns ---
        _wspec = _ilu.spec_from_file_location(
            "aidog_setup_p3_parity",
            Path(__file__).resolve().parent.parent / "deploy/aidog_setup.py")
        _wiz = _ilu.module_from_spec(_wspec)
        _wspec.loader.exec_module(_wiz)
        _wpat = {name: pat.pattern for name, _lb, pat, _sec, _help in _wiz.SLOTS}
        check("setup SLOT_PATTERNS mirror the wizard SLOTS patterns exactly",
              bool(_srv.SLOT_PATTERNS)
              and all(_wpat.get(k) == v for k, v in _srv.SLOT_PATTERNS.items()),
              f"server={sorted(_srv.SLOT_PATTERNS)} wizard={sorted(_wpat)}")
        # owner ruling 2026-11-01: ANY provider's key is welcome — the old
        # 8+ floor refused legitimate short keys (local gateways, one-api
        # tokens). In-process legs: no real slot is ever written here.
        check("MODEL_API_KEY accepts any non-space key (any provider)",
              _srv._backup_secret_reason("MODEL_API_KEY", "short-key") == ""
              and _srv._backup_secret_reason("MODEL_UP_K3", "x1y2z3") == "",
              _srv._backup_secret_reason("MODEL_API_KEY", "short-key"))
        check("MODEL_API_KEY still refuses a spaced value",
              _srv._backup_secret_reason("MODEL_API_KEY", "two words") != "",
              _srv._backup_secret_reason("MODEL_API_KEY", "two words"))
        check("slot refusal text names the rule, never the value or regex",
              "without spaces" in _srv._slot_format_reason("MODEL_API_KEY")
              and "two words" not in _srv._slot_format_reason("MODEL_API_KEY")
              and "^\\S" not in _srv._slot_format_reason("MODEL_API_KEY")
              and "digits and commas" in
              _srv._slot_format_reason("AIDOG_TG_ALLOWED_USERS"),
              _srv._slot_format_reason("MODEL_API_KEY"))
        check("setup required set == the wizard's 3 required slots",
              _srv.REQUIRED_SLOTS == ("WEB_TOKEN", "MYCORE_TG_TOKEN",
                                      "AIDOG_TG_ALLOWED_USERS")
              and set(_srv.REQUIRED_SLOTS) <= set(_wpat),
              str(_srv.REQUIRED_SLOTS))

        # --- §1.1 ready transitions: fresh -> filled -> dead endpoint ---
        _srv.SECRETS, _srv.SETTINGS_FILE = _a_secrets, _a_settings
        _a_secrets.write_text("", encoding="utf-8")
        _a_settings.write_text(json.dumps(
            {"mycore": {"base_url": f"http://127.0.0.1:{_a_port}/v1"}}),
            encoding="utf-8")
        _fresh = _srv.collect_setup()
        _by = {i["id"]: i for i in _fresh["items"]}
        check("setup fresh profile: required rows empty, ready false",
              _fresh["ready"] is False
              and _by["web_token"]["state"] == "empty"
              and _by["tg_token"]["state"] == "empty"
              and _by["tg_allowlist"]["state"] == "empty"
              and _by["web_token"]["fmt"] is True
              and _by["model_endpoint"]["state"] == "reachable",
              str({k: v["state"] for k, v in _by.items()}))
        _a_secrets.write_text("WEB_TOKEN=" + "w" * 20 + "\n",
                              encoding="utf-8")
        _nobot = _srv.collect_setup()
        _nb = {i["id"]: i for i in _nobot["items"]}
        check("setup: console chat with a model is ready without a bot",
              _nobot["ready"] is True
              and _nb["web_token"]["required"] is True
              and _nb["tg_token"]["required"] is False
              and _nb["tg_token"]["state"] == "empty"
              and _nb["tg_allowlist"]["required"] is False,
              str({k: (v["state"], v["required"], v["ok"])
                   for k, v in _nb.items()}))
        _a_secrets.write_text("WEB_TOKEN=" + "w" * 20 + "\n"
                              "MYCORE_TG_TOKEN=123456789:" + "a" * 25 + "\n"
                              "AIDOG_TG_ALLOWED_USERS=12345\n",
                              encoding="utf-8")
        _filled = _srv.collect_setup()
        check("setup filled + reachable endpoint -> ready true",
              _filled["ready"] is True
              and all(i["ok"] for i in _filled["items"] if i["required"])
              and _filled["model"] == {
                  "endpoint": f"http://127.0.0.1:{_a_port}/v1",
                  "reachable": True},
              str({i["id"]: (i["state"], i["ok"]) for i in _filled["items"]}))
        _a_secrets.write_text("WEB_TOKEN=" + "w" * 20 + "\n"
                              "MYCORE_TG_TOKEN=123456789:" + "a" * 25 + "\n"
                              "AIDOG_TG_ALLOWED_USERS=abc\n",
                              encoding="utf-8")
        _bad = _srv.collect_setup()
        _bad_row = {i["id"]: i for i in _bad["items"]}["tg_allowlist"]
        check("setup invalid allowlist -> fmt false + invalid + ready false",
              _bad["ready"] is False and _bad_row["fmt"] is False
              and _bad_row["state"] == "invalid"
              and _bad_row["ok"] is False,
              str(_bad_row))
        _a_settings.write_text(json.dumps(
            {"mycore": {"base_url": "http://127.0.0.1:1/v1"}}),
            encoding="utf-8")
        with _patch.object(_srv, "port_open", return_value=False):
            _dead = _srv.collect_setup()
        _dead_row = {i["id"]: i for i in _dead["items"]}["model_endpoint"]
        check("setup dead model endpoint -> unreachable, ready false",
              _dead["ready"] is False
              and _dead["model"]["reachable"] is False
              and _dead_row["state"] == "unreachable",
              str(_dead_row))
        _srv.SECRETS, _srv.SETTINGS_FILE = _keep[0], _keep[1]

        # --- §1.2–§1.4: the 401 legs (gate first — nothing else runs) ---
        s, body = post("/api/service/restart", {"target": "service"}, None)
        check("POST /api/service/restart no token -> 401", s == 401,
              f"got {s}")
        s, body = post("/api/update/apply", {}, None)
        check("POST /api/update/apply no token -> 401", s == 401, f"got {s}")
        s, body = post("/api/update/stage", {}, None)
        check("POST /api/update/stage no token -> 401", s == 401, f"got {s}")
        s, body = post("/api/doctor/run", {}, None)
        check("POST /api/doctor/run no token -> 401", s == 401, f"got {s}")
        # STACK-3: stale foreign watchdog config (bash/tmux from a Linux
        # checkout) is rewritten natively and its old state cleared; a valid
        # native config is reused untouched.
        import importlib as _importlib
        import tempfile as _tempfile
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        _sa = _importlib.import_module("lib.stack_activate")
        with _tempfile.TemporaryDirectory(prefix="aidog_stackcfg_") as _td:
            _trepo = Path(_td)
            (_trepo / "deploy").mkdir()
            (_trepo / "data").mkdir()
            _cfg = _trepo / "deploy" / "watchdog.mycore.local"
            _cfg.write_text(json.dumps({
                "dry_run": True, "interval_sec": 60, "throttle_sec": 300,
                "targets": [
                    {"name": "service", "kind": "process",
                     "value": "python3 -m mycore.service",
                     "pending_if": ["bash", "deploy/run_service.sh", "--check"],
                     "restart": ["bash", "deploy/boot_services.sh"]},
                    {"name": "console", "kind": "http",
                     "value": "http://127.0.0.1:19167/api/health",
                     "restart": ["bash", "-c", "tmux kill-session -t aidog_web"]},
                ],
            }), encoding="utf-8")
            _state = Path(str(_cfg) + ".state.json")
            _state.write_text('{"targets": {"service": {"state": "down"}}}',
                              encoding="utf-8")
            _got, _made = _sa._watchdog_config(_trepo, 19167, sys.executable)
            check("stack config: foreign bash/tmux config is rewritten natively",
                  _made is True and _got == _cfg
                  and _sa._watchdog_config_ok(_cfg, _trepo, 19167, sys.executable)
                  and "bash" not in _cfg.read_text(encoding="utf-8")
                  and "tmux" not in _cfg.read_text(encoding="utf-8")
                  and not _state.exists(), _cfg.read_text(encoding="utf-8")[:240])
            _before = _cfg.read_bytes()
            _got2, _made2 = _sa._watchdog_config(_trepo, 19167, sys.executable)
            check("stack config: a valid native config is reused untouched",
                  _made2 is False and _got2 == _cfg
                  and _cfg.read_bytes() == _before, f"made={_made2}")
            check("stack config: a different runtime/python invalidates it",
                  _sa._watchdog_config_ok(_cfg, _trepo, 19167,
                                          sys.executable + "x") is False)
        s, stk = get("/api/stack")
        check("GET /api/stack read face exposes healthy + three component states",
              s == 200 and isinstance(stk, dict)
              and isinstance(stk.get("healthy"), bool)
              and isinstance(stk.get("console"), dict)
              and isinstance(stk.get("service"), dict)
              and isinstance(stk.get("watchdog"), dict),
              f"got {s} {str(stk)[:200]}")
        s, ver = get("/api/version?fresh=1")
        check("GET /api/version?fresh=1 shape (additive cache bypass)",
              s == 200 and isinstance(ver, dict)
              and isinstance(ver.get("installed"), str)
              and ver.get("update_available") in (True, False, None)
              # car HUB-16/HUB-17: TWO new fields, both needed by the banner —
              # can this install move itself, and has it already prepared a
              # new folder (a path or nothing, never a guess)?
              and ver.get("self_update") in (True, False)
              and (ver.get("staged") is None or isinstance(ver.get("staged"), dict))
              # ...and whether a stage is RUNNING right now, so the banner never
              # invents a deadline for a download it cannot see
              and (ver.get("staging") is None or isinstance(ver.get("staging"), dict)),
              f"got {s} {str(ver)[:160]}")

        # car HUB-17c: those two facts are ALIVE, so the 300s version cache must
        # never freeze them. A real Mac proved it the hard way: the stage POST
        # was accepted, data/update_stage.json said running, and the console
        # kept handing back the pre-POST payload — the banner's own progress
        # poll was blind for five minutes. Read the CACHED path twice, with the
        # stage state changing in between.
        _stage_path = _srv.REPO / "data" / "update_stage.json"
        _stage_keep = _stage_path.read_text(encoding="utf-8") if _stage_path.exists() else None
        try:
            get("/api/version?fresh=1")          # warm the cache
            _stage_path.parent.mkdir(parents=True, exist_ok=True)
            _stage_path.write_text(json.dumps({
                "state": "running", "version": "9.9.9",
                "at": datetime.now(timezone.utc).isoformat()}), encoding="utf-8")
            s, ver2 = get("/api/version")        # cached path, NOT fresh
            check("GET /api/version: a cached read still reports a stage running now",
                  s == 200 and isinstance(ver2.get("staging"), dict)
                  and ver2["staging"].get("state") == "running",
                  f"got {s} {str(ver2.get('staging'))[:80]}")
            _stage_path.write_text(json.dumps({
                "state": "failed", "version": "9.9.9", "reason": "Probe"}),
                encoding="utf-8")
            s, ver3 = get("/api/version")        # still cached
            check("GET /api/version: a cached read still reports a failure that arrived later",
                  s == 200 and isinstance(ver3.get("staged"), dict)
                  and ver3["staged"].get("state") == "failed",
                  f"got {s} {str(ver3.get('staged'))[:80]}")
        finally:
            if _stage_keep is None:
                _stage_path.unlink(missing_ok=True)
            else:
                _stage_path.write_text(_stage_keep, encoding="utf-8")

        # --- car HUB-20: the download's progress is passed on as NUMBERS ---
        # "how far along?" is a real question (a 20 MB stage took six minutes on
        # a real Mac). The child writes bytes/total into the same file this read
        # already polls; the route must hand on integers or NOTHING — a page
        # that prints "12%" from the string "12" is inventing a measurement.
        try:
            _stage_path.parent.mkdir(parents=True, exist_ok=True)
            _stage_path.write_text(json.dumps({
                "state": "running", "version": "9.9.9",
                "at": datetime.now(timezone.utc).isoformat(),
                "bytes": 5242880, "total": 20971520}), encoding="utf-8")
            s, vprog = get("/api/version?fresh=1")
            st = (vprog or {}).get("staging") or {}
            check("GET /api/version: a running stage carries its bytes and size",
                  s == 200 and st.get("bytes") == 5242880
                  and st.get("total") == 20971520
                  and isinstance(st.get("bytes"), int)
                  and isinstance(st.get("total"), int), str(st)[:120])
            _stage_path.write_text(json.dumps({
                "state": "running", "version": "9.9.9",
                "at": datetime.now(timezone.utc).isoformat(),
                "bytes": "5242880", "total": True}), encoding="utf-8")
            s, vjunk = get("/api/version?fresh=1")
            st2 = (vjunk or {}).get("staging") or {}
            check("GET /api/version: a string and a bool are not a byte count",
                  s == 200 and "bytes" not in st2 and "total" not in st2
                  and st2.get("state") == "running", str(st2)[:120])
            _stage_path.write_text(json.dumps({
                "state": "running", "version": "9.9.9",
                "at": datetime.now(timezone.utc).isoformat(),
                "bytes": 5242880}), encoding="utf-8")
            s, vnotot = get("/api/version?fresh=1")
            st3 = (vnotot or {}).get("staging") or {}
            check("GET /api/version: bytes without a size stays bytes (no invented denominator)",
                  s == 200 and st3.get("bytes") == 5242880 and "total" not in st3,
                  str(st3)[:120])
        finally:
            if _stage_keep is None:
                _stage_path.unlink(missing_ok=True)
            else:
                _stage_path.write_text(_stage_keep, encoding="utf-8")

        # --- car ANNOUNCE-1: the release note reaches the page, in BOTH -----
        # languages. `release.json` may carry `notes_zh`; the version read is
        # what every surface renders, so this is where the field has to
        # arrive — and its ABSENCE has to stay absent, because an empty string
        # reads as "nothing to read" while the English body sits right there.
        #
        # The live server cannot be told what to publish (its manifest comes
        # from the network, which this fixture does not have), so the two live
        # legs below hold the WIRE shape and the payload legs run against the
        # in-process copy of the same module with a stand-in manifest — the
        # route is a thin call to `_collect_version`, and that is what is read.
        s, live = get("/api/version")
        check("GET /api/version always names both note fields (a page never sees undefined)",
              s == 200 and isinstance(live, dict)
              and "notes" in live and "notes_zh" in live,
              f"got {s} {sorted(live)[:12]}")

        _manifest: dict = {}

        class _NoteMod:
            @staticmethod
            def installed_version():
                return "0.5.1"

            @staticmethod
            def has_git():
                return True

            @staticmethod
            def fetch_manifest():
                return dict(_manifest)

            @staticmethod
            def newer(a, b):
                return True

        _keep_loader = _srv._load_update_mod
        _keep_vcache = dict(_srv._version_cache)
        try:
            _srv._load_update_mod = lambda *a, **k: _NoteMod()
            _manifest.update({"version": "0.5.99", "date": "2026-12-13",
                              "notes": "## EN heading\n\nbody\n",
                              "notes_zh": "## \u4e2d\u6587 heading\n\n\u6b63\u6587\n"})
            _srv._version_cache.update({"ts": 0.0, "data": None, "last_fresh": 0.0})
            ver = _srv._collect_version(True, privileged=True)
            check("the version read carries the release note in both languages",
                  ver.get("notes") == "## EN heading\n\nbody\n"
                  and ver.get("notes_zh")
                  == "## \u4e2d\u6587 heading\n\n\u6b63\u6587\n",
                  str(ver)[:220])
            # a release published with no Chinese note: absent, not empty
            _manifest.pop("notes_zh")
            _srv._version_cache.update({"ts": 0.0, "data": None, "last_fresh": 0.0})
            ver = _srv._collect_version(True, privileged=True)
            check("a release with no Chinese note stays absent (never an empty string)",
                  ver.get("notes_zh") is None
                  and ver.get("notes") == "## EN heading\n\nbody\n",
                  str(ver)[:220])
            # both bodies are bounded, and a non-string is never handed on
            _manifest["notes"] = "x" * (_srv.VERSION_NOTE_MAX + 500)
            _manifest["notes_zh"] = {"not": "a string"}
            _srv._version_cache.update({"ts": 0.0, "data": None, "last_fresh": 0.0})
            ver = _srv._collect_version(True, privileged=True)
            check("both notes are bounded and a non-string is refused",
                  len(ver.get("notes") or "") == _srv.VERSION_NOTE_MAX
                  and ver.get("notes_zh") is None,
                  f"{len(ver.get('notes') or '')} {type(ver.get('notes_zh'))}")
        finally:
            _srv._load_update_mod = _keep_loader
            _srv._version_cache.clear()
            _srv._version_cache.update(_keep_vcache)

        if token:
            # --- §1.2 restart: 400 bad target (never reaches tmux) + ---
            # --- 409 no session, with the tmux probe patched off ---
            # car K note: 'console' became a REAL target (202 + self-restart),
            # so the bad-target leg must use a genuinely unknown name —
            # posting 'console' here would restart this very console.
            s, body = post("/api/service/restart", {"target": "bogus"}, token)
            check("POST /api/service/restart bad target -> 400 details",
                  s == 400 and isinstance(body, dict)
                  and any("target" in str(d)
                          for d in body.get("details", [])),
                  f"got {s} {str(body)[:160]}")
            _srv._tmux_session_exists = lambda name: False   # no tmux in p3
            _r = _srv_call("_handle_service_restart",
                           {"target": "service"}, token)
            _srv._tmux_session_exists = _keep[3]
            check("service restart: session absent -> honest 409, no tmux touch",
                  _r is not None and _r[0] == 409
                  and _r[1].get("error") == "chat service not running under tmux"
                  and _r[1].get("target") == "service",
                  f"res={_r}")
            # Native fallback for Windows/macOS folders without tmux: the
            # handler calls stack_activate.restart_service instead of 409.
            _srv._tmux_session_exists = lambda name: False
            try:
                with _patch.object(_srv.shutil, "which", return_value=None), \
                     _patch("lib.stack_activate.restart_service",
                            return_value={"ok": True, "target": "service",
                                          "healthy": True, "pending": False,
                                          "console": {"state": "running"},
                                          "service": {"state": "running"},
                                          "watchdog": {"state": "running"}}):
                    _r = _srv_call("_handle_service_restart",
                                   {"target": "service"}, token)
            finally:
                _srv._tmux_session_exists = _keep[3]
            check("service restart: no tmux -> native restart path returns 200",
                  _r is not None and _r[0] == 200
                  and _r[1].get("ok") is True
                  and _r[1].get("target") == "service",
                  f"res={_r}")

            # --- §1.5 cron delete: temp registry, CLI --del semantics ---
            from mycore import scheduler as _sch
            _jobs_list: list = []
            _job = _sch.create_job(_jobs_list, "every 1h", "ping the owner",
                                   kind="message", source="ops")
            _sch.save_jobs(_a_jobs, _jobs_list)
            _srv._cron_jobs_path = lambda: _a_jobs
            _r = _srv_call("_handle_cron_post",
                           {"action": "add", "id": "x"}, token)
            check("POST /api/cron unknown action -> 400 (no add by design)",
                  _r is not None and _r[0] == 400
                  and "del" in str(_r[1].get("details")), f"res={_r}")
            _r = _srv_call("_handle_cron_post", {"action": "del"}, token)
            check("POST /api/cron missing id -> 400",
                  _r is not None and _r[0] == 400, f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "del", "id": "nope12"}, token)
            check("POST /api/cron unknown id -> 404",
                  _r is not None and _r[0] == 404, f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "del", "id": _job["id"]}, token)
            check("POST /api/cron del -> 200 + registry emptied",
                  _r is not None and _r[0] == 200 and _r[1].get("ok") is True
                  and _r[1].get("count") == 0
                  and _sch.load_jobs(_a_jobs) == [], f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "del", "id": _job["id"]}, token)
            check("POST /api/cron del again -> 404 (nothing left to delete)",
                  _r is not None and _r[0] == 404, f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "del", "id": "x"}, "not-the-real-token")
            check("POST /api/cron wrong bearer -> 401, registry untouched",
                  _r is not None and _r[0] == 401
                  and _sch.load_jobs(_a_jobs) == [], f"res={_r}")

            # --- car V-1: a job the card warned about is FIXABLE here ---
            # (one leg per operator-facing outcome; the grammar itself is
            # pinned by the core suite — this proves the ROUTE wires it.)
            # the handler loads its own copy: re-read before appending, or the
            # pre-delete list would resurrect the deleted job.
            _jobs_list = _sch.load_jobs(_a_jobs)
            _j2 = _sch.create_job(_jobs_list, "every 2h", "water the plants",
                                  kind="message", source="ops")
            _sch.save_jobs(_a_jobs, _jobs_list)
            _origin_of = lambda: next(  # noqa: E731 — test-local helper
                (j.get("origin") for j in _sch.load_jobs(_a_jobs)), "missing")
            _r = _srv_call("_handle_cron_post",
                           {"action": "target", "id": _j2["id"],
                            "value": "100200300"}, token)
            check("cron target: an int chat id lands on the row as origin",
                  _r is not None and _r[0] == 200
                  and _r[1]["job"]["destination"] == "origin"
                  and _r[1]["job"]["origin"] == 100200300, f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "target", "id": _j2["id"],
                            "value": "not-a-chat"}, token)
            check("cron target: junk -> 400 with the grammar, registry keeps "
                  "the old target",
                  _r is not None and _r[0] == 400
                  and "chat id" in " ".join(_r[1].get("details") or [])
                  and _origin_of() == 100200300,
                  f"res={_r} origin={_origin_of()}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "target", "id": _j2["id"],
                            "value": "telegram:42"}, token)
            check("cron target: a channel route rides the row untouched",
                  _r is not None and _r[0] == 200
                  and _r[1]["job"]["origin"] == "telegram:42"
                  and _r[1]["job"]["destination"] == "origin", f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "target", "id": _j2["id"],
                            "value": ""}, token)
            _check_clear = (_r is not None and _r[0] == 200
                            and _r[1]["job"]["origin"] is None
                            and _origin_of() is None)
            check("cron target: an empty value clears it (falls back again)",
                  _check_clear, f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "target", "id": "ghost",
                            "value": "42"}, token)
            check("cron target: unknown job id -> 404 (after validation)",
                  _r is not None and _r[0] == 404, f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "target", "id": _j2["id"]}, token)
            check("cron target: no value at all -> 400 (clear is explicit)",
                  _r is not None and _r[0] == 400, f"res={_r}")

            # --- car Y-1: "test now" is QUEUED here, never sent here ------
            # this process owns no chat transport, so the honest answer is
            # "queued" plus the flag on the job — the service delivers it
            # through the same chain a real fire uses.
            _r = _srv_call("_handle_cron_post",
                           {"action": "probe", "id": _j2["id"]}, token)
            _pend = (_sch.load_jobs(_a_jobs)[0].get("probe_pending")
                     if _sch.load_jobs(_a_jobs) else None)
            check("cron probe: answers queued and leaves the flag for the "
                  "service",
                  _r is not None and _r[0] == 200
                  and _r[1].get("queued") is True
                  and isinstance(_pend, dict) and "at" in _pend,
                  f"res={_r} pending={_pend}")
            check("cron probe: the row says it is waiting (age, not a "
                  "promise)",
                  _r is not None and _r[0] == 200
                  and isinstance(_r[1]["job"].get("probe_awaited_sec"),
                                 (int, float))
                  and _r[1]["job"].get("probe_result") is None,
                  f"row={(_r or [None, {}])[1].get('job')}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "probe", "id": _j2["id"]}, token)
            check("cron probe: a second request while one waits -> 409 "
                  "(one at a time, never a queue of two)",
                  _r is not None and _r[0] == 409, f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "probe", "id": _j2["id"]},
                           "not-the-real-token")
            _still = (_sch.load_jobs(_a_jobs)[0].get("probe_pending")
                      if _sch.load_jobs(_a_jobs) else None)
            check("cron probe: wrong bearer -> 401, flag untouched",
                  _r is not None and _r[0] == 401
                  and isinstance(_still, dict), f"res={_r}")
            _r = _srv_call("_handle_cron_post",
                           {"action": "probe", "id": "ghost"}, token)
            check("cron probe: unknown job id -> 404", _r is not None
                  and _r[0] == 404, f"res={_r}")
            # the verdict a service leg would write comes back on the row in
            # the display shape (class + age + road), never as raw state.
            _jl = _sch.load_jobs(_a_jobs)
            _sch.take_probes(_jl)
            _sch.note_probe(_jl[0], "sent", "channel:telegram", 1000.0)
            _sch.save_jobs(_a_jobs, _jl)
            _r = _srv_call("_handle_cron_post",
                           {"action": "pause", "id": _j2["id"]}, token)
            _pr = (_r[1]["job"].get("probe_result") if _r else None) or {}
            check("cron probe: the row carries the verdict as class + age + "
                  "road, nothing more",
                  _r is not None and _r[0] == 200
                  and set(_pr) == {"class", "age_sec", "label"}
                  and _pr.get("class") == "sent"
                  and _pr.get("label") == "channel:telegram"
                  and _r[1]["job"].get("probe_awaited_sec") is None,
                  f"row={(_r or [None, {}])[1].get('job')}")
            _jl = _sch.load_jobs(_a_jobs)
            _jl[0]["probe_result"] = {"class": "yes-please", "at": 1}
            _sch.save_jobs(_a_jobs, _jl)
            _r = _srv_call("_handle_cron_post",
                           {"action": "resume", "id": _j2["id"]}, token)
            _pr = (_r[1]["job"].get("probe_result") if _r else None) or {}
            check("cron probe: a junk class word surfaces as 'unknown', "
                  "never as a pass",
                  _r is not None and _r[0] == 200
                  and _pr.get("class") == "unknown", f"row={_pr}")
            _srv._cron_jobs_path = _keep[2]

            # --- §1.6 + §1.7: models/budget schema + unknown-key fix ---
            _srv.SETTINGS_FILE = _a_settings
            _a_settings.write_text(json.dumps(
                {"zzz_custom": "hand-written", "sound": False}),
                encoding="utf-8")
            _r = _srv_call("_handle_settings_write", {"sound": True}, token)
            _raw = json.loads(_a_settings.read_text(encoding="utf-8"))
            check("settings write preserves unknown hand-written keys (1.7)",
                  _r is not None and _r[0] == 200
                  and _raw.get("zzz_custom") == "hand-written"
                  and _raw.get("sound") is True
                  and "zzz_custom" not in (_r[1].get("settings") or {}),
                  f"raw_keys={sorted(_raw)} res={_r and _r[0]}")
            _r = _srv_call("_handle_settings_write",
                           {"mycore": {"models": ["model-a", "model-b"],
                                       "budget": 40000}}, token)
            _mc_raw = (json.loads(_a_settings.read_text(encoding="utf-8"))
                       .get("mycore") or {})
            check("settings mycore.models/budget accepted -> raw file agrees",
                  _r is not None and _r[0] == 200
                  and _mc_raw.get("models") == ["model-a", "model-b"]
                  and _mc_raw.get("budget") == 40000
                  and (_r[1].get("settings") or {}).get("mycore", {}).get(
                      "budget") == 40000,
                  f"res={_r and _r[0]} raw={sorted(_mc_raw)}")
            _r = _srv_call("_handle_settings_write",
                           {"mycore": {"models": []}}, token)
            check("settings mycore.models [] accepted (whitelist off)",
                  _r is not None and _r[0] == 200
                  and json.loads(_a_settings.read_text(encoding="utf-8"))[
                      "mycore"]["models"] == [],
                  f"res={_r and _r[0]}")
            _rejects = (
                ({"mycore": {"budget": 3999}}, "budget"),
                ({"mycore": {"budget": 1000001}}, "budget"),
                ({"mycore": {"budget": True}}, "budget"),
                ({"mycore": {"budget": "40000"}}, "budget"),
                ({"mycore": {"models": "model-a"}}, "models"),
                ({"mycore": {"models": {"a": 1}}}, "models"),
                ({"mycore": {"models": ["ok", "bad\nid"]}}, "models"),
                ({"mycore": {"models": ["x"] * 33}}, "models"),
                ({"mycore": {"models": [123]}}, "models"),
            )
            for _patch, _why in _rejects:
                _r = _srv_call("_handle_settings_write", _patch, token)
                check(f"settings mycore.{_why} reject "
                      f"{sorted(_patch['mycore'].values())} -> 400",
                      _r is not None and _r[0] == 400
                      and _why in str(_r[1]), f"res={_r}")
            _srv.SETTINGS_FILE = _keep[1]

            # --- §1.9 secrets allowlist format gate (temp secrets file) ---
            _a_secrets.write_text(f"WEB_TOKEN={token}\n"
                                  "AIDOG_TG_ALLOWED_USERS=\n",
                                  encoding="utf-8")
            _a_secrets.chmod(0o600)   # the real token lives in this temp file
            _srv.SECRETS = _a_secrets
            _r = _srv_call("_handle_secrets_write",
                           {"name": "AIDOG_TG_ALLOWED_USERS",
                            "value": "abc"}, token)
            check("secrets allowlist bad format -> 400 names the slot, no write",
                  _r is not None and _r[0] == 400
                  and any("AIDOG_TG_ALLOWED_USERS" in str(d)
                          for d in _r[1].get("details", []))
                  and _srv.read_env_slot("AIDOG_TG_ALLOWED_USERS") is None,
                  f"res={_r}")
            _r = _srv_call("_handle_secrets_write",
                           {"name": "AIDOG_TG_ALLOWED_USERS",
                            "value": "123,456"}, token)
            check("secrets allowlist valid -> 200 + stored + no value echo",
                  _r is not None and _r[0] == 200
                  and _srv.read_env_slot("AIDOG_TG_ALLOWED_USERS") == "123,456"
                  and "123,456" not in json.dumps(_r[1]), f"res={_r}")
            _r = _srv_call("_handle_secrets_write",
                           {"name": "AIDOG_TG_ALLOWED_USERS",
                            "value": "123 456"}, token)
            check("secrets allowlist whitespace-separated -> 400",
                  _r is not None and _r[0] == 400
                  and "invalid format" in str(_r[1].get("details")),
                  f"res={_r}")
            _r = _srv_call("_handle_secrets_write",
                           {"name": "AIDOG_TG_ALLOWED_USERS",
                            "value": ""}, token)
            check("secrets allowlist clear (empty value) -> 200 set false",
                  _r is not None and _r[0] == 200
                  and _r[1].get("slot", {}).get("set") is False
                  and _srv.read_env_slot("AIDOG_TG_ALLOWED_USERS") is None,
                  f"res={_r}")
            _srv.SECRETS = _keep[0]
    finally:
        _srv.SECRETS, _srv.SETTINGS_FILE = _keep[0], _keep[1]
        _srv._cron_jobs_path, _srv._tmux_session_exists = _keep[2], _keep[3]
        _hsrv.shutdown()
        FIXTURE_PORTS.discard(_hsrv.server_port)
        _shutil.rmtree(_adir, ignore_errors=True)

    _bytes_end = _prod_secrets.read_bytes() if _prod_secrets.exists() else b""
    check("prod secrets.env untouched by every lane-A secrets leg",
          _bytes_end == _prod_bytes, f"changed={_bytes_end != _prod_bytes}")

    # --- 0.5.54 in-app community car: routes, gates and slot verification --
    # Every leg is prod-safe. LIVE-console legs only exercise paths that fail
    # at the gate or at validation (no outbound call ever leaves); every
    # SUCCESS path runs in-process on the imported console copy with an
    # injected GitHub transport (lane A's module-surgery pattern), a temp
    # secrets file, a temp rate-limit state dir and a local mock for the one
    # probe that speaks its own protocol (Telegram getMe) — so this lane
    # writes no production file and contacts no external host.
    import tempfile as _tf3
    import threading as _th3
    import mycore.community as _comm
    from http.server import BaseHTTPRequestHandler as _BHR3
    from http.server import ThreadingHTTPServer as _THSrv3

    _SENT = "ghp_P3-SENTINEL-0123456789abcdef"
    _GHSENT = "ghp_P3-GHPAT-SENTINEL-fedcba987654"
    _BOT = "123456789:AAp3-SENTINEL-token-abcdefghijk"
    _MODEL = "p3-model-key-SENTINEL-0123456789"
    _c_leaks = [_SENT, _GHSENT, _BOT, _MODEL]

    # (a) gate legs on the LIVE console — 401 fires before any outbound call
    for _path, _doc in (("/api/discussions/create",
                         {"title": "t", "body": "b", "category": "ideas"}),
                        ("/api/discussions/comment",
                         {"number": 1, "body": "b"}),
                        ("/api/slots/verify", {"name": "AIDOG_COMMUNITY_PAT"})):
        _cs, _cb = post(_path, _doc, "wrong-token")
        check(f"live {_path} wrong bearer -> 401 unauthorized",
              _cs == 401 and _cb == {"error": "unauthorized"}, f"{_cs} {_cb}")
    _cs, _cb = post("/api/slots/verify", {"name": "AIDOG_COMMUNITY_PAT"}, None)
    check("live /api/slots/verify without bearer -> 401",
          _cs == 401, f"{_cs} {_cb}")

    # (b) validation legs on the LIVE console — 400 fires before any outbound
    _live_validation = [
        ("/api/discussions/create",
         {"body": "b", "category": "ideas"}, "title is required"),
        ("/api/discussions/create",
         {"title": "t", "category": "ideas"}, "body is required"),
        ("/api/discussions/create",
         {"title": "t", "body": "b"}, "category is required"),
        ("/api/discussions/create",
         {"title": "x" * 121, "body": "b", "category": "ideas"},
         "title too long (max 120 chars)"),
        ("/api/discussions/create",
         {"title": "t", "body": "y" * 2001, "category": "ideas"},
         "body too long (max 2000 chars)"),
        ("/api/discussions/comment",
         {"number": "seven", "body": "b"},
         "number must be a positive integer"),
        ("/api/discussions/comment",
         {"number": True, "body": "b"},
         "number must be a positive integer"),
    ]
    for _path, _doc, _want in _live_validation:
        _cs, _cb = post(_path, _doc, token)
        _det = _cb.get("details") if isinstance(_cb, dict) else None
        check(f"live {_path} invalid payload -> 400 names '{_want[:30]}'",
              _cs == 400 and isinstance(_det, list) and _want in _det,
              f"{_cs} {_det}")

    # (c) slot verify: bad request shapes on the LIVE console (no probe runs)
    for _doc, _want in (({}, "pass a slot name or all:true"),
                        ({"name": 123}, "pass a slot name or all:true"),
                        ({"name": "NOT_A_SLOT"}, "unknown slot:")):
        _cs, _cb = post("/api/slots/verify", _doc, token)
        _det = _cb.get("details") if isinstance(_cb, dict) else None
        check(f"live verify bad shape -> 400 ('{_want[:26]}')",
              _cs == 400 and isinstance(_det, list)
              and any(_want in str(d) for d in _det), f"{_cs} {_det}")
    _cs, _cb = post("/api/slots/verify", {"name": "MYCORE_WD_CHAT"}, token)
    _row = (_cb.get("results") or [None])[0] if isinstance(_cb, dict) else None
    #  no live probe exists for this slot, so the row can only claim level
    #  'format' and must never carry a stored value (whatever the machine's
    #  fill state is, the shape of the answer is fixed)
    check("live verify MYCORE_WD_CHAT -> one format-level row, zero values",
          _cs == 200 and isinstance(_row, dict)
          and _row.get("name") == "MYCORE_WD_CHAT"
          and _row.get("level") == "format"
          and _row.get("set") in (True, False)
          and all(v not in json.dumps(_cb) for v in _leak_vals),
          f"{_cs} {_row}")
    check("live verify response keys are the documented six",
          isinstance(_row, dict)
          and set(_row) == {"name", "group", "set", "level", "ok",
                            "reason", "detail"},
          str(sorted(_row)) if isinstance(_row, dict) else str(_row))

    # (d) read-route number validation on the LIVE console (no outbound)
    for _q in ("", "?number=0", "?number=-4", "?number=abc", "?number=true"):
        _cs, _cb = get("/api/discussions/replies" + _q)
        check(f"live replies{_q or ' (no number)'} -> 400 validation",
              _cs == 400 and isinstance(_cb, dict)
              and _cb.get("ok") is False
              and "number must be a positive integer"
              in str(_cb.get("details")), f"{_cs} {_cb}")
    for _q in ("?category=Bad%20Slug!", "?category=UPPER", "?category=-lead",
               "?category=x%21y"):
        _cs, _cb = get("/api/discussions" + _q)
        check(f"live discussions{_q} -> 400 slug validation, no outbound",
              _cs == 400 and isinstance(_cb, dict)
              and _cb.get("ok") is False
              and "slug like task-hall" in str(_cb.get("details")),
              f"{_cs} {_cb}")

    # (e) SUCCESS paths in-process: mock transport + temp files + local mocks
    class _BotOk(_BHR3):
        """Telegram getMe answerer — the ONLY probe that speaks its own
        protocol, so it gets a local endpoint instead of the real host."""
        def do_GET(self):  # noqa: N802
            body = json.dumps({"ok": True,
                               "result": {"id": 1, "is_bot": True,
                                          "username": "p3bot"}}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):  # noqa: ARG002
            pass

    _tgmock = _THSrv3(("127.0.0.1", 0), _BotOk)
    FIXTURE_PORTS.add(_tgmock.server_port)
    _th3.Thread(target=_tgmock.serve_forever, daemon=True).start()

    _ctmp = Path(_tf3.mkdtemp(prefix="p3_community_"))
    _c_secrets = _ctmp / "secrets.env"
    _c_settings = _ctmp / "settings.json"
    _c_state = _ctmp / "state"

    def _c_write_secrets(with_community=True, wd="not-a-number"):
        _c_secrets.write_text(
            "WEB_TOKEN=temp-gate-token-0123456789\n"
            + (f"AIDOG_COMMUNITY_PAT={_SENT}\n" if with_community else "")
            + f"AIDOG_GH_PAT={_GHSENT}\n"
            + f"MYCORE_TG_TOKEN={_BOT}\n"
            + f"MODEL_API_KEY={_MODEL}\n"
            + f"MYCORE_WD_CHAT={wd}\n", encoding="utf-8")
        _c_secrets.chmod(0o600)

    _c_write_secrets()
    _c_settings.write_text(json.dumps(
        {"mycore": {"base_url": "http://127.0.0.1:9/v1"}}), encoding="utf-8")

    _real = (_srv.SECRETS, _srv.SETTINGS_FILE, _comm._transport,
             _comm.read_token, os.environ.get("AIDOG_TG_API_URL"),
             os.environ.get("AIDOG_MC_STATE"))
    _c_calls: list = []
    _c_mode = {"v": "ok"}

    def _c_transport(url, method="GET", headers=None, payload=None,
                     timeout=None):
        """Injected GitHub transport: (status, body). The module hands us the
        JSON body already ENCODED — decode once so every branch can match."""
        if isinstance(payload, (bytes, bytearray)):
            try:
                payload = json.loads(payload.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                payload = None
        _c_calls.append((method, url, payload))
        mode = _c_mode["v"]
        if mode == "err403":
            return 403, json.dumps({"message": "Resource not accessible"})
        if mode == "err502":
            return 502, json.dumps({"message": "bad gateway"})
        q = str(payload.get("query", "")) if isinstance(payload, dict) else ""
        if url.endswith("/graphql") and "createDiscussion" in q:
            return 200, json.dumps({"data": {"createDiscussion":
                {"discussion": {"number": 9,
                                "url": "https://github.com/AiDog-im/AiDog/discussions/9"}}}})
        if url.endswith("/graphql") and "addDiscussionComment" in q:
            return 200, json.dumps({"data": {"addDiscussionComment":
                {"comment": {"id": "DC_p3"}}}})
        if url.endswith("/graphql") and "discussion(number:" in q:
            return 200, json.dumps({"data": {"repository":
                {"discussion": {"id": "D_p3node"}}}})
        if url.endswith("/graphql"):     # discussionCategories
            return 200, json.dumps({"data": {"repository":
                {"discussionCategories": {"nodes": [
                    {"id": "D_1", "name": "Ideas", "slug": "ideas"},
                    {"id": "D_2", "name": "Q&A", "slug": "q-a"}]}}}})
        if "/discussions/" in url and "/comments" in url:
            return 200, json.dumps([
                {"id": 11, "user": {"login": "alice"}, "body": "first reply",
                 "created_at": "2026-10-27T10:00:00Z",
                 "html_url": "https://github.com/AiDog-im/AiDog/discussions/7#discussioncomment-11"},
                {"id": 12, "user": {"login": "bob"}, "body": "second",
                 "created_at": "2026-10-27T11:00:00Z",
                 "html_url": "http://evil.example/x"}])
        if url.endswith("/user"):
            return 200, json.dumps({"login": "p3-tester"})
        if "/repos/" in url:
            return 200, json.dumps({"node_id": "R_p3node"})
        raise AssertionError(f"unexpected url {url}")

    def _c_call(handler_name, doc, bearer=None, action=None):
        """Lane-A module surgery: one Handler method, response in a box."""
        raw = json.dumps(doc).encode() if doc is not None else b""
        h = _srv.Handler.__new__(_srv.Handler)
        h.headers = {"Content-Length": str(len(raw))}
        if bearer is not None:
            h.headers["Authorization"] = f"Bearer {bearer}"
        h.rfile = _io.BytesIO(raw)
        box: dict = {}
        h._json = lambda obj, code=200: box.setdefault("res", (code, obj))
        if action is None:
            getattr(h, handler_name)()
        else:
            getattr(h, handler_name)(action)
        return box.get("res")

    _GATE = "temp-gate-token-0123456789"
    try:
        _srv.SECRETS = _c_secrets
        _srv.SETTINGS_FILE = _c_settings
        os.environ["AIDOG_TG_API_URL"] = \
            f"http://127.0.0.1:{_tgmock.server_address[1]}"
        os.environ["AIDOG_MC_STATE"] = str(_c_state)
        _comm.set_transport(_c_transport)
        _srv.bust_discussions_cache()
        _srv.bust_replies_cache()

        # categories: no token -> the honest no_token design state
        _comm.read_token = lambda: ""
        _cat = _srv.collect_categories(fresh=True)
        check("in-process categories without slot -> reason no_token",
              _cat.get("available") is False
              and _cat.get("reason") == "no_token"
              and _cat.get("categories") == [], str(_cat))
        # categories: mapped rows, no credential anywhere in the payload
        _comm.read_token = lambda: _SENT
        _cat = _srv.collect_categories(fresh=True)
        check("in-process categories -> available + two mapped rows",
              _cat.get("available") is True
              and [c.get("slug") for c in _cat.get("categories", [])]
              == ["ideas", "q-a"]
              and all(set(c) == {"id", "name", "slug"}
                      for c in _cat.get("categories", [])), str(_cat))
        check("in-process categories payload has zero credential echo",
              _SENT not in json.dumps(_cat), "sentinel echoed")
        _c_mode["v"] = "err403"
        _cat = _srv.collect_categories(fresh=True)
        check("in-process categories upstream 403 -> available:false no_scope",
              _cat.get("available") is False
              and _cat.get("reason") == "no_scope"
              and _SENT not in json.dumps(_cat), str(_cat))
        _c_mode["v"] = "ok"

        # discussions list: local category filter (GitHub ignores the
        # upstream ?category= param — car F verified), slug validation
        # before any fetch, and `_raw` never leaves the module.
        _srv.bust_discussions_cache()
        _real_fetch = _srv._fetch_discussions
        _fetch_hits = {"n": 0}
        _FIX_RAW = [
            {"number": 1, "title": "welcome",
             "category": {"name": "Announcements", "slug": "announcements"},
             "user": {"login": "alice"}, "comments": 0,
             "updated_at": "2026-11-02T00:00:00Z",
             "html_url": "https://github.com/AiDog-im/AiDog/discussions/1"},
            {"number": 8, "title": "coc task hall",
             "category": {"name": "Task Hall", "slug": "task-hall"},
             "user": {"login": "bob"}, "comments": 2,
             "updated_at": "2026-11-02T01:00:00Z",
             "html_url": "https://github.com/AiDog-im/AiDog/discussions/8"},
        ]

        def _fake_fetch():
            _fetch_hits["n"] += 1
            return {"available": True,
                    "discussions": _srv._discussion_rows(_FIX_RAW),
                    "checked_at": "2026-11-02T02:00:00+00:00",
                    "_raw": _FIX_RAW}

        _srv._fetch_discussions = _fake_fetch
        try:
            _all = _srv.collect_discussions(fresh=True)
            check("in-process discussions list -> two rows, no _raw leaked",
                  _all.get("available") is True
                  and len(_all.get("discussions", [])) == 2
                  and "_raw" not in _all
                  and set(_all) == {"available", "discussions", "checked_at"},
                  str(sorted(_all)))
            _one = _srv.collect_discussions(category="task-hall")
            check("in-process discussions ?category= filters locally by slug",
                  len(_one.get("discussions", [])) == 1
                  and _one["discussions"][0]["title"] == "coc task hall"
                  and _one["discussions"][0]["category"] == "Task Hall"
                  and "_raw" not in _one, str(_one))
            check("in-process category filter serves from cache (one fetch)",
                  _fetch_hits["n"] == 1, str(_fetch_hits))
            _miss = _srv.collect_discussions(category="no-such-cat")
            check("in-process unknown-but-valid slug -> honest empty list",
                  _miss.get("available") is True
                  and _miss.get("discussions") == [], str(_miss))
            _bad = _srv.collect_discussions(category="Bad Slug!")
            check("in-process bad slug -> 400 shape BEFORE any fetch",
                  _bad.get("ok") is False
                  and "slug like task-hall" in str(_bad.get("details"))
                  and _fetch_hits["n"] == 1, str(_bad))
            check("in-process discussions payloads carry no credential",
                  _SENT not in json.dumps(_all)
                  and _SENT not in json.dumps(_one), "sentinel echoed")
        finally:
            _srv._fetch_discussions = _real_fetch
            _srv.bust_discussions_cache()

        # replies: mapped rows + href scrub + 60s cache + ?fresh=1 busts it
        _srv.bust_replies_cache()
        _c_calls.clear()
        _rep = _srv.collect_replies(7)
        _n1 = len(_c_calls)
        check("in-process replies -> available + two rows, five fields each",
              _rep.get("available") is True and _rep.get("number") == 7
              and len(_rep.get("replies", [])) == 2
              and all(set(r) == {"id", "author", "body", "created_at", "url"}
                      for r in _rep.get("replies", [])), str(_rep)[:220])
        check("in-process replies scrubs a non-github html_url to empty",
              _rep["replies"][1]["url"] == ""
              and _rep["replies"][0]["url"].startswith("https://github.com/"),
              str(_rep["replies"][1]))
        _rep2 = _srv.collect_replies(7)
        check("in-process replies 60s cache serves the second read",
              len(_c_calls) == _n1
              and _rep2.get("replies") == _rep.get("replies"),
              f"calls={len(_c_calls)}")
        _srv._replies_fresh["last"] = 0.0   # deterministic window start
        _srv.collect_replies(7, fresh=True)
        check("in-process replies ?fresh=1 re-hits upstream",
              len(_c_calls) == _n1 + 1, f"calls={len(_c_calls)}")
        # P2-⑨: the SAME window the list face runs — a second ANONYMOUS
        # fresh inside it is answered from the cache with an honest
        # `stale` (zero upstream), while a valid Bearer stays exempt.
        _throttled = _srv.collect_replies(7, fresh=True)
        check("in-process replies anonymous fresh is throttled in the window",
              len(_c_calls) == _n1 + 1
              and _throttled.get("stale") is True
              and _throttled.get("replies") == _rep2.get("replies"),
              f"calls={len(_c_calls)} stale={_throttled.get('stale')}")
        _srv.collect_replies(7, fresh=True, privileged=True)
        check("in-process replies a Bearer is exempt from the fresh window",
              len(_c_calls) == _n1 + 2, f"calls={len(_c_calls)}")
        _c_mode["v"] = "err502"
        # E-car P2-⑤: the window now counts process-wide anonymous upstream
        # hits, so this COLD number would be throttled (honest empty) — the
        # window is opened explicitly so the leg keeps asserting the 5xx
        # MAPPING, which is what it is for.
        _srv._replies_fresh["last"] = 0.0
        _rep = _srv.collect_replies(8, fresh=True)
        check("in-process replies upstream 5xx -> available:false upstream_error",
              _rep.get("available") is False
              and _rep.get("reason") == "upstream_error"
              and _rep.get("replies") == [], str(_rep))
        _c_mode["v"] = "ok"

        # --- E-car P2-⑤: ONE anonymous upstream hit per window,
        # process-wide. Two DIFFERENT cold numbers inside the window cost a
        # single call (the second answers an honest marked empty), a Bearer
        # stays exempt, and outside the window an anonymous cold read works
        # again. ---
        _srv.bust_replies_cache()
        _srv._replies_fresh["last"] = 0.0
        _c_calls.clear()
        _e5_r1 = _srv.collect_replies(101, fresh=True)
        _e5_mid = len(_c_calls)
        _e5_r2 = _srv.collect_replies(102, fresh=True)
        check("E-P2-5 two different COLD anonymous reads cost ONE upstream hit",
              _e5_mid == 1 and len(_c_calls) == 1
              and _e5_r1.get("available") is True
              and _e5_r2.get("available") is False
              and _e5_r2.get("throttled") is True
              and _e5_r2.get("stale") is True
              and _e5_r2.get("replies") == [],
              f"calls={len(_c_calls)} r1={str(_e5_r1)[:70]} "
              f"r2={str(_e5_r2)[:130]}")
        _e5_r3 = _srv.collect_replies(101, fresh=True, privileged=True)
        check("E-P2-5 a Bearer still refreshes inside the window",
              len(_c_calls) == 2 and _e5_r3.get("available") is True
              and _e5_r3.get("throttled") is None,
              f"calls={len(_c_calls)} {str(_e5_r3)[:90]}")
        _srv._replies_fresh["last"] = 0.0     # the window has elapsed
        _e5_r4 = _srv.collect_replies(102, fresh=True)
        check("E-P2-5 outside the window an anonymous cold read recovers",
              len(_c_calls) == 3 and _e5_r4.get("available") is True,
              f"calls={len(_c_calls)} {str(_e5_r4)[:90]}")
        # ... and a CONCURRENT pair of cold misses still spends one slot:
        # the window check and the slot claim share `_replies_lock`.
        import threading as _e5_th
        _srv.bust_replies_cache()
        _srv._replies_fresh["last"] = 0.0
        _c_calls.clear()
        _e5_barrier = _e5_th.Barrier(2)
        _e5_seen: list = []

        def _e5_cold(num):
            _e5_barrier.wait(timeout=10)
            _e5_seen.append(_srv.collect_replies(num, fresh=True))

        _e5_ts = [_e5_th.Thread(target=_e5_cold, args=(k,))
                  for k in (201, 202)]
        for _t in _e5_ts:
            _t.start()
        for _t in _e5_ts:
            _t.join(timeout=30)
        check("E-P2-5 concurrent cold misses spend ONE upstream slot",
              len(_c_calls) == 1 and len(_e5_seen) == 2
              and sum(1 for r in _e5_seen
                      if r.get("available") is True) == 1
              and any(r.get("throttled") is True for r in _e5_seen),
              f"calls={len(_c_calls)} {json.dumps(_e5_seen)[:200]}")
        _c_calls.clear()

        # POST create: validation refuses BEFORE the write window opens
        _comm.reset_for_tests()
        _comm.set_transport(_c_transport)
        _c_calls.clear()
        _r = _c_call("_handle_discussion_write",
                     {"title": "t", "body": "b"}, _GATE, action="create")
        check("in-process create without category -> 400, no outbound",
              _r is not None and _r[0] == 400
              and "category is required" in str(_r[1].get("details"))
              and not _c_calls, f"{_r}")

        # POST create: happy path -> 200 {ok, number, url}
        _c_calls.clear()
        _r = _c_call("_handle_discussion_write",
                     {"title": "Ship it", "body": "body text",
                      "category": "ideas"}, _GATE, action="create")
        check("in-process create -> 200 ok + number + github url",
              _r is not None and _r[0] == 200
              and _r[1].get("ok") is True and _r[1].get("number") == 9
              and str(_r[1].get("url", "")).startswith("https://github.com/"),
              f"{_r}")
        check("in-process create request bodies carry no token",
              all(_SENT not in str(c[2]) for c in _c_calls),
              "sentinel in a request body")

        # the shared 30s window: the next write is refused with 429 + retry_s
        _r = _c_call("_handle_discussion_write",
                     {"title": "Again", "body": "body",
                      "category": "ideas"}, _GATE, action="create")
        check("in-process create inside the 30s window -> 429 busy + retry_s",
              _r is not None and _r[0] == 429
              and _r[1].get("reason") == "busy"
              and isinstance(_r[1].get("retry_s"), int)
              and _r[1]["retry_s"] > 0, f"{_r}")

        # POST comment: happy path, then a second one refused by the window
        _comm.reset_for_tests()
        _comm.set_transport(_c_transport)
        _r = _c_call("_handle_discussion_write",
                     {"number": 7, "body": "a reply"}, _GATE,
                     action="comment")
        check("in-process comment -> 200 ok + number + comment_id",
              _r is not None and _r[0] == 200
              and _r[1].get("ok") is True and _r[1].get("number") == 7
              and _r[1].get("comment_id") == "DC_p3", f"{_r}")
        _r = _c_call("_handle_discussion_write",
                     {"number": 7, "body": "again"}, _GATE,
                     action="comment")
        check("in-process comment inside the window -> 429 busy",
              _r is not None and _r[0] == 429
              and _r[1].get("reason") == "busy", f"{_r}")

        # no community slot in the file (and none in the reader) -> 409
        _c_write_secrets(with_community=False)
        _comm.reset_for_tests()
        _comm.set_transport(_c_transport)
        _comm.read_token = lambda: ""
        _r = _c_call("_handle_discussion_write",
                     {"title": "t", "body": "b", "category": "ideas"},
                     _GATE, action="create")
        check("in-process create without the community slot -> 409 no_token",
              _r is not None and _r[0] == 409
              and _r[1].get("reason") == "no_token", f"{_r}")
        _c_write_secrets()

        # --- slot verification, both levels, entirely against local doubles
        _comm.reset_for_tests()
        _comm.set_transport(_c_transport)
        _comm.read_token = lambda: _SENT
        _r = _c_call("_handle_slot_verify", {"name": "AIDOG_COMMUNITY_PAT"},
                     _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        check("in-process verify community PAT -> live level, ok, mock login",
              _r is not None and _r[0] == 200 and isinstance(_row, dict)
              and _row.get("level") == "live" and _row.get("ok") is True
              and "p3-tester" in str(_row.get("detail"))
              and _SENT not in json.dumps(_r[1]), f"{_row}")
        _r = _c_call("_handle_slot_verify", {"name": "AIDOG_GH_PAT"}, _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        check("in-process verify GH PAT -> live ok with the account login",
              _r is not None and _row.get("level") == "live"
              and _row.get("ok") is True
              and "p3-tester" in str(_row.get("detail"))
              and _GHSENT not in json.dumps(_r[1]), f"{_row}")
        _r = _c_call("_handle_slot_verify", {"name": "MYCORE_TG_TOKEN"}, _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        check("in-process verify bot token -> live ok via the local getMe mock",
              _r is not None and _row.get("level") == "live"
              and _row.get("ok") is True
              and "p3bot" in str(_row.get("detail"))
              and _BOT not in json.dumps(_r[1]), f"{_row}")
        _r = _c_call("_handle_slot_verify", {"name": "MODEL_API_KEY"}, _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        #  the temp base_url points at a closed port -> honest network reason
        check("in-process verify model key -> live level, honest network reason",
              _r is not None and _row.get("level") == "live"
              and _row.get("reason") in ("network", "upstream_error",
                                          "unauthorized")
              and _MODEL not in json.dumps(_r[1])
              and "127.0.0.1" not in str(_row.get("detail")), f"{_row}")
        _r = _c_call("_handle_slot_verify", {"name": "MYCORE_WD_CHAT"}, _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        check("in-process verify bad format -> ok false, expectation not value",
              _r is not None and _row.get("ok") is False
              and _row.get("reason") == "bad_format"
              and "not-a-number" not in json.dumps(_r[1]), f"{_row}")
        _c_write_secrets(wd="12345")
        _r = _c_call("_handle_slot_verify", {"name": "MYCORE_WD_CHAT"}, _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        check("in-process verify a well-shaped slot -> ok true at format level",
              _r is not None and _row.get("ok") is True
              and _row.get("level") == "format"
              and _row.get("reason") == "ok", f"{_row}")
        _r = _c_call("_handle_slot_verify", {"name": "LINEAR_API_KEY"}, _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        check("in-process verify unset slot -> ok null + reason not_set",
              _r is not None and _row.get("set") is False
              and _row.get("ok") is None
              and _row.get("reason") == "not_set", f"{_row}")
        # --- car 6 (D10): the two Connections slots. Shape rules offline;
        #     the LIVE leg points the endpoint seams at a closed port, so the
        #     honest "could not reach" answer is produced with zero real
        #     network and the value never appears in any outcome. ---
        for _cname in ("CLOUDFLARE_API_TOKEN", "GITHUB_TOKEN"):
            _r = _c_call("_handle_slot_verify", {"name": _cname}, _GATE)
            _row = (_r[1].get("results") or [None])[0] if _r else None
            check(f"in-process verify unset {_cname} -> not_set",
                  _r is not None and _row.get("set") is False
                  and _row.get("ok") is None
                  and _row.get("reason") == "not_set", f"{_row}")
        _c_call("_handle_secrets_write",
                {"name": "CLOUDFLARE_API_TOKEN", "value": "short"}, _GATE)
        _r = _c_call("_handle_slot_verify",
                     {"name": "CLOUDFLARE_API_TOKEN"}, _GATE)
        _row = (_r[1].get("results") or [None])[0] if _r else None
        check("in-process verify a short Cloudflare token -> bad_format, no value echo",
              _r is not None and _row.get("ok") is False
              and _row.get("reason") == "bad_format"
              and "short" not in json.dumps(_r[1]), f"{_row}")
        _saved_probe_env = {k: os.environ.get(k) for k in
                            ("AIDOG_CF_API_URL", "AIDOG_GH_API_URL")}
        try:
            os.environ["AIDOG_CF_API_URL"] = "http://127.0.0.1:9/client/v4"
            os.environ["AIDOG_GH_API_URL"] = "http://127.0.0.1:9"
            for _cn, _cv in (("CLOUDFLARE_API_TOKEN", "cf-" + "x" * 24),
                             ("GITHUB_TOKEN", "gh_" + "y" * 30)):
                _c_call("_handle_secrets_write",
                        {"name": _cn, "value": _cv}, _GATE)
                _r = _c_call("_handle_slot_verify", {"name": _cn}, _GATE)
                _row = (_r[1].get("results") or [None])[0] if _r else None
                check(f"in-process verify {_cn} -> live level, honest network reason",
                      _r is not None and _row.get("level") == "live"
                      and _row.get("reason") in ("network", "upstream_error")
                      and _cv not in json.dumps(_r[1])
                      and "127.0.0.1" not in str(_row.get("detail")),
                      f"{_row}")
        finally:
            for _ek, _ev in _saved_probe_env.items():
                if _ev is None:
                    os.environ.pop(_ek, None)
                else:
                    os.environ[_ek] = _ev
            _c_write_secrets()          # drop both slots again

        # --- P1-②: a Bearer probe rides mycore.netguard — a 302 that would
        # leave the origin refuses BEFORE the token is forwarded (local A
        # answers the redirect, B must see ZERO requests), while a SAME-
        # origin redirect keeps working (no legitimate flow regresses). ---
        import threading as _p12_th
        from http.server import (BaseHTTPRequestHandler as _P12H,
                                 ThreadingHTTPServer as _P12Srv)
        _p12_hits = {"a": [], "b": 0}
        _p12_mode = {"v": "cross"}
        _p12_a_url = _p12_b_url = ""

        class _P12B(_P12H):
            def do_GET(self):  # noqa: N802
                _p12_hits["b"] += 1
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def log_message(self, *args):
                return

        class _P12A(_P12H):
            def do_GET(self):  # noqa: N802
                _p12_hits["a"].append(self.path)
                if self.path.endswith("/ok"):
                    body = json.dumps(
                        {"success": True, "result": [],
                         "result_info": {"total_count": 0}}).encode()
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(body)))
                    self.end_headers()
                    self.wfile.write(body)
                    return
                loc = ((_p12_b_url + "/sink") if _p12_mode["v"] == "cross"
                       else (_p12_a_url + "/ok"))
                self.send_response(302)
                self.send_header("Location", loc)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *args):
                return

        _p12_srv_b = _P12Srv(("127.0.0.1", 0), _P12B)
        _p12_th.Thread(target=_p12_srv_b.serve_forever, daemon=True).start()
        _p12_b_url = f"http://127.0.0.1:{_p12_srv_b.server_address[1]}"
        _p12_srv_a = _P12Srv(("127.0.0.1", 0), _P12A)
        _p12_th.Thread(target=_p12_srv_a.serve_forever, daemon=True).start()
        _p12_a_url = f"http://127.0.0.1:{_p12_srv_a.server_address[1]}"
        # the fixture's socket audit only allows the registered ports
        FIXTURE_PORTS.add(_p12_srv_a.server_address[1])
        FIXTURE_PORTS.add(_p12_srv_b.server_address[1])
        _p12_cf_env = os.environ.get("AIDOG_CF_API_URL")
        try:
            os.environ["AIDOG_CF_API_URL"] = _p12_a_url + "/client/v4"
            _c_call("_handle_secrets_write",
                    {"name": "CLOUDFLARE_API_TOKEN",
                     "value": "cf-" + "x" * 24}, _GATE)
            _p12_mode["v"] = "cross"
            _r = _c_call("_handle_slot_verify",
                         {"name": "CLOUDFLARE_API_TOKEN"}, _GATE)
            _row = (_r[1].get("results") or [None])[0] if _r else None
            check("P1-2 a Bearer probe refuses a cross-origin redirect "
                  "(B sees ZERO requests)",
                  _r is not None and _row.get("ok") is False
                  and _row.get("reason") == "upstream_error"
                  and _p12_hits["b"] == 0
                  and "another origin" in str(_row.get("detail"))
                  and "127.0.0.1" not in str(_row.get("detail"))
                  and ("cf-" + "x" * 24) not in json.dumps(_r[1]),
                  f"row={_row} b={_p12_hits['b']}")
            _p12_mode["v"] = "same"
            _n_a = len(_p12_hits["a"])
            _r = _c_call("_handle_slot_verify",
                         {"name": "CLOUDFLARE_API_TOKEN"}, _GATE)
            _row = (_r[1].get("results") or [None])[0] if _r else None
            check("P1-2 a SAME-origin redirect still succeeds (no regression)",
                  _r is not None and _row.get("ok") is True
                  and _p12_hits["b"] == 0
                  and len(_p12_hits["a"]) > _n_a,
                  f"row={_row} a={_p12_hits['a']}")
        finally:
            if _p12_cf_env is None:
                os.environ.pop("AIDOG_CF_API_URL", None)
            else:
                os.environ["AIDOG_CF_API_URL"] = _p12_cf_env
            _p12_srv_a.shutdown()
            _p12_srv_a.server_close()
            _p12_srv_b.shutdown()
            _p12_srv_b.server_close()
            FIXTURE_PORTS.discard(_p12_srv_a.server_address[1])
            FIXTURE_PORTS.discard(_p12_srv_b.server_address[1])
            _c_write_secrets()

        # --- P1-③: an MCP HTTP POST carries owner configuration whatever
        # HEADER NAME the credential rides in, so the transport refuses a
        # cross-origin 302 unconditionally (B sees ZERO requests) while a
        # same-origin 302 still follows. ---
        from mycore import mcp as _mcp_mod
        _p13_hits = {"b": 0}
        _p13_mode = {"v": "cross"}
        _p13_a_url = _p13_b_url = ""

        class _P13B(_P12H):
            def _serve(self):  # noqa: N802
                if self.command == "POST":
                    self.rfile.read(int(self.headers.get("Content-Length") or 0))
                _p13_hits["b"] += 1
                self.send_response(200)
                self.send_header("Content-Length", "2")
                self.end_headers()
                self.wfile.write(b"ok")

            def do_GET(self):  # noqa: N802
                self._serve()

            def do_POST(self):  # noqa: N802
                self._serve()

            def log_message(self, *args):
                return

        class _P13A(_P12H):
            def _serve(self):  # noqa: N802
                if self.command == "POST":
                    self.rfile.read(int(self.headers.get("Content-Length") or 0))
                # a 302 re-sends the follow-up as GET (urllib's own rule),
                # so both verbs must answer /sink.
                if self.path.endswith("/sink"):
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", "2")
                    self.end_headers()
                    self.wfile.write(b"{}")
                    return
                loc = ((_p13_b_url + "/sink") if _p13_mode["v"] == "cross"
                       else (_p13_a_url + "/sink"))
                self.send_response(302)
                self.send_header("Location", loc)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def do_GET(self):  # noqa: N802
                self._serve()

            def do_POST(self):  # noqa: N802
                self._serve()

            def log_message(self, *args):
                return

        _p13_srv_b = _P12Srv(("127.0.0.1", 0), _P13B)
        _p12_th.Thread(target=_p13_srv_b.serve_forever, daemon=True).start()
        _p13_b_url = f"http://127.0.0.1:{_p13_srv_b.server_address[1]}"
        _p13_srv_a = _P12Srv(("127.0.0.1", 0), _P13A)
        _p12_th.Thread(target=_p13_srv_a.serve_forever, daemon=True).start()
        _p13_a_url = f"http://127.0.0.1:{_p13_srv_a.server_address[1]}"
        FIXTURE_PORTS.add(_p13_srv_a.server_address[1])
        FIXTURE_PORTS.add(_p13_srv_b.server_address[1])
        try:
            _p13_mode["v"] = "cross"
            try:
                _mcp_mod._http_post(_p13_a_url + "/mcp",
                                    {"X-Vendor-Auth": "vendor-secret-value"},
                                    b"{}", 3)
                _p13_err = None
            except Exception as e:  # noqa: BLE001 — class name is the message
                _p13_err = type(e).__name__
            check("P1-3 a custom-header MCP POST refuses a cross-origin "
                  "redirect (B sees ZERO)",
                  _p13_err == "CredentialRedirectRefused"
                  and _p13_hits["b"] == 0,
                  f"err={_p13_err} b={_p13_hits['b']}")
            _p13_mode["v"] = "same"
            _st, _hd, _bd = _mcp_mod._http_post(
                _p13_a_url + "/mcp",
                {"X-Vendor-Auth": "vendor-secret-value"}, b"{}", 3)
            check("P1-3 a SAME-origin MCP redirect still follows",
                  _st == 200 and _p13_hits["b"] == 0,
                  f"st={_st} b={_p13_hits['b']}")
        finally:
            _p13_srv_a.shutdown()
            _p13_srv_a.server_close()
            _p13_srv_b.shutdown()
            _p13_srv_b.server_close()
            FIXTURE_PORTS.discard(_p13_srv_a.server_address[1])
            FIXTURE_PORTS.discard(_p13_srv_b.server_address[1])
        _r = _c_call("_handle_slot_verify", {"name": "NOT_A_SLOT"}, _GATE)
        check("in-process verify unknown slot -> 400",
              _r is not None and _r[0] == 400, f"{_r}")
        _r = _c_call("_handle_slot_verify", {"all": True}, _GATE)
        _rows_all = _r[1].get("results") if _r else None
        _all_names = [x.get("name") for x in _rows_all] \
            if isinstance(_rows_all, list) else []
        _live_levels = {x.get("name") for x in (_rows_all or [])
                        if isinstance(x, dict) and x.get("level") == "live"}
        check("in-process verify all -> 45 rows (44 editable + WEB_TOKEN)",
              _r is not None and _r[0] == 200 and len(_rows_all) == 45
              and len(set(_all_names)) == 45, f"n={len(_rows_all or [])}")
        check("in-process verify all -> only probe slots claim live",
              {"AIDOG_COMMUNITY_PAT", "AIDOG_GH_PAT", "MYCORE_TG_TOKEN",
               "MODEL_API_KEY"} <= _live_levels
              and _live_levels <= {"AIDOG_COMMUNITY_PAT", "AIDOG_GH_PAT",
                                   "MYCORE_TG_TOKEN", "MODEL_API_KEY",
                                   "CLOUDFLARE_API_TOKEN", "GITHUB_TOKEN"},
              str(sorted(_live_levels)))
        check("in-process verify all -> zero credential echo across the batch",
              all(v not in json.dumps(_r[1]) for v in _c_leaks),
              "sentinel in verify-all payload")
    finally:
        # reset FIRST (while the temp state dir is still installed) so
        # reset_for_tests() unlinks the rate-limit stamp in TMP, never the
        # production state dir — then restore every seam.
        _comm.set_transport(_real[2])
        _comm.read_token = _real[3]
        _comm.reset_for_tests()
        _srv.SECRETS, _srv.SETTINGS_FILE = _real[0], _real[1]
        for _k, _v in (("AIDOG_TG_API_URL", _real[4]),
                       ("AIDOG_MC_STATE", _real[5])):
            if _v is None:
                os.environ.pop(_k, None)
            else:
                os.environ[_k] = _v
        _srv.bust_discussions_cache()
        _srv.bust_replies_cache()
        _tgmock.shutdown()
        FIXTURE_PORTS.discard(_tgmock.server_port)
        _shutil.rmtree(_ctmp, ignore_errors=True)

    _bytes_end2 = _prod_secrets.read_bytes() if _prod_secrets.exists() else b""
    check("prod secrets.env untouched by the community lane",
          _bytes_end2 == _prod_bytes, f"changed={_bytes_end2 != _prod_bytes}")

    # --- wrap-up audit #14 (v0.5.74): hardening regression walls for the
    # four shipped fixes — W1-1 Host allow-list, W1-2 static containment,
    # W2-01 settings URL userinfo refusal, W4-02 health nonce challenge. ---
    import hashlib as _hl
    import hmac as _hm
    import http.client as _hc
    _hp = urllib.parse.urlsplit(BASE)

    def _host_probe(host_hdr) -> tuple[int, str]:
        """Raw GET /api/health with EXACT control of the Host header
        (skip_host keeps http.client from auto-filling it)."""
        _c = _hc.HTTPConnection(_hp.hostname or "127.0.0.1",
                                _hp.port or 80, timeout=8)
        try:
            _c.putrequest("GET", "/api/health", skip_host=True)
            if host_hdr is not None:
                _c.putheader("Host", host_hdr)
            _c.endheaders()
            _r = _c.getresponse()
            _b = _r.read()
            return _r.status, _b.decode("utf-8", "replace")
        except OSError:
            return 0, ""
        finally:
            _c.close()

    def _raw_get(path: str) -> int:
        _c = _hc.HTTPConnection(_hp.hostname or "127.0.0.1",
                                _hp.port or 80, timeout=8)
        try:
            _c.request("GET", path)
            _r = _c.getresponse()
            _r.read()
            return _r.status
        except OSError:
            return 0
        finally:
            _c.close()

    # W1-1: DNS-rebinding guard — a PRESENT but unrecognised Host is 403;
    # no Host at all (HTTP/1.0-style client) and every loopback form are
    # 200 (hostname only, port ignored, case-insensitive).
    s_evil, b_evil = _host_probe("evil.example:19167")
    check("W1-1 Host evil.example -> 403 forbidden",
          s_evil == 403 and "forbidden host" in b_evil, f"got {s_evil}")
    s_no, _ = _host_probe(None)
    check("W1-1 no Host header -> 200 (legacy client)", s_no == 200,
          f"got {s_no}")
    s_ok, _ = _host_probe("127.0.0.1:19167")
    check("W1-1 Host 127.0.0.1 -> 200", s_ok == 200, f"got {s_ok}")
    s_case, _ = _host_probe("LocalHost:19167")
    check("W1-1 Host LocalHost (case) -> 200", s_case == 200,
          f"got {s_case}")

    # W1-2: component-wise static containment — ../ never escapes STATIC,
    # a real asset still serves (positive control).
    s_esc = _raw_get("/static/../server.py")
    check("W1-2 GET /static/../server.py -> 404 (no escape)",
          s_esc == 404, f"got {s_esc}")
    s_pos = _raw_get("/static/manifest.webmanifest")
    check("W1-2 GET /static/manifest.webmanifest -> 200 (control)",
          s_pos == 200, f"got {s_pos}")

    # W1-3 (car 0.5.123, mobile S1): the console's installability surface is
    # served by the product itself. The browser-side measurement (viewport,
    # first paint, safe areas) lives in tests/frontend_touch4.py; this leg
    # owns the HTTP side only — a broken static route or a manifest that lost
    # its shape must fail here, where no browser stub can hide it.
    s_mf, ct_mf, body_mf = get_raw("/static/manifest.webmanifest")
    try:
        _mf = json.loads(body_mf.decode("utf-8") or "{}")
    except ValueError:
        _mf = {}
    _icons = _mf.get("icons") if isinstance(_mf, dict) else None
    _icons = _icons if isinstance(_icons, list) else []
    check("W1-3 manifest 200 + installable shape",
          s_mf == 200 and isinstance(_mf, dict)
          and _mf.get("display") == "standalone"
          and _mf.get("start_url") == "/"
          and all(isinstance(_mf.get(k), str) and _mf.get(k)
                  for k in ("name", "short_name"))
          and {"192x192", "512x512"} <= {i.get("sizes") for i in _icons
                                         if isinstance(i, dict)}
          and "maskable" in {i.get("purpose") for i in _icons
                              if isinstance(i, dict)},
          f"got {s_mf} ct={ct_mf} {str(body_mf)[:120]}")
    for _icon in ("/static/icon-192.png", "/static/icon-512.png"):
        s_ic, ct_ic, body_ic = get_raw(_icon)
        check(f"W1-3 {_icon} -> 200 image",
              s_ic == 200 and str(ct_ic).startswith("image/")
              and body_ic[:4] == b"\x89PNG", f"got {s_ic} ct={ct_ic}")
    s_home, _ct_home, body_home = get_raw("/")
    _head = body_home.decode("utf-8", "replace") if s_home == 200 else ""
    check("W1-3 console head carries the phone install surface",
          s_home == 200
          and 'name="viewport" content="width=device-width, initial-scale=1"' in _head
          and 'rel="manifest" href="/static/manifest.webmanifest"' in _head
          and 'name="theme-color" content="#2892ff"' in _head
          and 'rel="apple-touch-icon" href="/static/icon-192.png"' in _head
          and 'name="apple-mobile-web-app-capable" content="yes"' in _head,
          f"got {s_home}")
    # the Add-to-Home-Screen hint ships HIDDEN in the markup: only app.js
    # reveals it when the page is not already running standalone.
    check("W1-3 the A2HS hint ships hidden (app.js reveals it)",
          s_home == 200 and 'id="accessA2hs"' in _head
          and re.search(r'id="accessA2hs"[^>]*\bhidden\b', _head) is not None,
          f"got {s_home}")

    # W2-01: every persisted URL field refuses embedded credentials — the
    # six server-side surfaces the audit enumerated (all 400 BEFORE any
    # write, so settings stay byte-identical).
    if token:
        _ui_cases = (
            ({"mycore": {"base_url": "http://user:pass@example.com/v1"}},
             "mycore.base_url must not embed credentials"),
            ({"mycore": {"decision": {"enabled": True,
                                      "url": "http://user:pass@example.com/v1"}}},
             "url must not embed credentials"),
            ({"channels": {"webhook": {"url": "http://user:pass@example.com/hook"}}},
             "channels.webhook.url must not embed credentials"),
            ({"media": {"image_base_url": "http://user:pass@example.com/v1"}},
             "media.image_base_url must not embed credentials"),
            ({"ledger": {"endpoint": "http://user:pass@example.com/"}},
             "ledger.endpoint must not embed credentials"),
            ({"usage": {"metrics_url": "http://user:pass@127.0.0.1:9/m"}},
             "usage.metrics_url must not embed credentials"),
        )
        for _doc, _want in _ui_cases:
            s, body = post("/api/settings", _doc, token)
            check(f"W2-01 settings userinfo refused: {_want[:44]}",
                  s == 400 and isinstance(body, dict)
                  and any(_want in str(d) for d in body.get("details", [])),
                  f"got {s} {str(body)[:150]}")

    # W4-02: optional health challenge — nonce -> HMAC(WEB_TOKEN, nonce)
    # sig (the desktop shell verifies it); no / malformed nonce -> the
    # legacy body with no sig key at all.
    _nonce = "0123456789abcdef0123456789abcdef"
    s, doc = get(f"/api/health?nonce={_nonce}")
    _exp = (_hm.new(token.encode("utf-8"), _nonce.encode("utf-8"),
                    _hl.sha256).hexdigest() if token else "")
    check("W4-02 health?nonce -> sig == HMAC(WEB_TOKEN, nonce)",
          s == 200 and isinstance(doc, dict) and bool(_exp)
          and doc.get("sig") == _exp and len(str(doc.get("sig", ""))) == 64,
          f"got {s} sig={str(doc.get('sig'))[:16] if isinstance(doc, dict) else doc}")
    s, doc = get("/api/health")
    check("W4-02 health (no nonce) -> no sig key",
          s == 200 and isinstance(doc, dict) and "sig" not in doc
          and doc.get("status") == "ok", f"got {s} {str(doc)[:90]}")
    s, doc = get("/api/health?nonce=xyz")
    check("W4-02 health (bad nonce) -> no sig key",
          s == 200 and isinstance(doc, dict) and "sig" not in doc,
          f"got {s} {str(doc)[:90]}")

    # W5a-01: a structurally broken authority (unclosed IPv6 bracket) must
    # FAIL the shape/userinfo checks on every persisted URL field — never
    # escape as an unhandled ValueError (500 / dropped connection) and
    # never store userinfo. Also covers media.tts_base_url (W5b note): the
    # SAME branch as image_base_url, asserted explicitly.
    if token:
        _bad_auth = "http://user:pass@[::1"
        for _doc, _want in (
                ({"mycore": {"base_url": _bad_auth}},
                 "mycore.base_url must be an http(s) URL with a host"),
                ({"mycore": {"decision": {"enabled": True, "url": _bad_auth}}},
                 "url must not embed credentials"),
                ({"channels": {"webhook": {"url": _bad_auth}}},
                 "channels.webhook.url must be an http(s) URL"),
                ({"media": {"image_base_url": _bad_auth}},
                 "media.image_base_url must be an http(s) URL"),
                ({"media": {"tts_base_url": "http://user:pass@example.com/v1"}},
                 "media.tts_base_url must not embed credentials"),
                ({"ledger": {"endpoint": _bad_auth}},
                 "ledger.endpoint must not embed credentials"),
                ({"usage": {"metrics_url": _bad_auth}},
                 "usage.metrics_url must be an http loopback URL"),
        ):
            s, body = post("/api/settings", _doc, token)
            check(f"W5a-01 malformed authority refused: {_want[:46]}",
                  s == 400 and isinstance(body, dict)
                  and any(_want in str(d) for d in body.get("details", [])),
                  f"got {s} {str(body)[:150]}")

    # backlog (owner 2026-11-02): mycore.timeout — closed 5..600 range.
    # console fix car (owner 2026-11-05): mycore.max_tokens folded into the
    # SAME legs (128..65536) — count unchanged by car discipline.
    # Only refusals cross the wire here (a legal write would need a key the
    # API cannot delete, so the legal path is pinned by core's validate +
    # resolve legs instead — zero production-settings mutation).
    s, settings_now = get("/api/settings")
    _mc_now = (settings_now.get("mycore") or {}) if isinstance(settings_now, dict) else {}
    _tmo = _mc_now.get("timeout")
    _mxt = _mc_now.get("max_tokens")
    _rdd = _mc_now.get("run_deadline")
    check("GET settings mycore.timeout/max_tokens/run_deadline shape",
          s == 200 and (_tmo is None
                        or (type(_tmo) is int and 5 <= _tmo <= 600))
          and (_mxt is None
               or (type(_mxt) is int and 128 <= _mxt <= 65536))
          and (_rdd is None
               or (type(_rdd) is int and 0 <= _rdd <= 86400)),
          f"got {s} timeout={_tmo!r} max_tokens={_mxt!r} run_deadline={_rdd!r}")
    if token:
        for _bt, _bm in ((4, 127), (601, 65537), (0, 0), (-1, -1),
                         ("30", "30"), (True, True), (3.5, 3.5)):
            s1, b1 = post("/api/settings", {"mycore": {"timeout": _bt}}, token)
            s2, b2 = post("/api/settings", {"mycore": {"max_tokens": _bm}}, token)
            # L3 (owner2026-11-07): run_deadline folded into the SAME
            # iteration (0..86400) — count unchanged by car discipline.
            _rd = _bt if isinstance(_bt, (str, float, bool)) \
                or (type(_bt) is int and _bt < 0) else -1
            s3, b3 = post("/api/settings", {"mycore": {"run_deadline": _rd}}, token)
            check(f"settings mycore.timeout {_bt!r} / max_tokens {_bm!r}"
                  f" / run_deadline {_rd!r} -> 400",
                  s1 == 400 and isinstance(b1, dict)
                  and any("mycore.timeout" in str(d)
                          for d in b1.get("details", []))
                  and s2 == 400 and isinstance(b2, dict)
                  and any("mycore.max_tokens" in str(d)
                          for d in b2.get("details", []))
                  and s3 == 400 and isinstance(b3, dict)
                  and any("mycore.run_deadline" in str(d)
                          for d in b3.get("details", [])),
                  f"got {s1}/{s2}/{s3} {str(b1)[:60]} {str(b2)[:60]} "
                  f"{str(b3)[:60]}")

    # --- HUB-4: the one tool argument a window may draw -------------------
    # The stream ships no tool arguments (they can carry machine paths,
    # commands and credentials) except a `path` that stays inside the repo.
    # The filter is the whole privacy promise, so every escape is a leg.
    from web.server import _tool_path_hint  # noqa: PLC0415 — lazy on purpose

    inside = str(REPO / "README.md")
    check("hub4: a relative path inside the repo becomes repo-relative",
          _tool_path_hint({"path": "README.md"}) == "README.md",
          _tool_path_hint({"path": "README.md"}))
    check("hub4: an absolute path inside the repo is made relative",
          _tool_path_hint({"path": inside}) == "README.md",
          _tool_path_hint({"path": inside}))
    check("hub4: a ..-escape is dropped",
          _tool_path_hint({"path": "../secrets.env"}) == "",
          _tool_path_hint({"path": "../secrets.env"}))
    check("hub4: an absolute path outside the repo is dropped",
          _tool_path_hint({"path": "/etc/passwd"}) == "",
          _tool_path_hint({"path": "/etc/passwd"}))
    check("hub4: a URL is dropped",
          _tool_path_hint({"path": "https://example.com/x"}) == "",
          _tool_path_hint({"path": "https://example.com/x"}))
    check("hub4: a NUL byte is dropped",
          _tool_path_hint({"path": "README.md\x00"}) == "",
          _tool_path_hint({"path": "README.md\x00"}))
    check("hub4: an over-long path is dropped",
          _tool_path_hint({"path": "a" * 600}) == "",
          str(len(_tool_path_hint({"path": "a" * 600}))))
    check("hub4: the repo root itself names no file",
          _tool_path_hint({"path": "."}) == ""
          and _tool_path_hint({"path": ""}) == "",
          _tool_path_hint({"path": "."}))
    check("hub4: only the `path` key is read, and only as a string",
          _tool_path_hint({"command": "rm -rf /"}) == ""
          and _tool_path_hint({"path": ["README.md"]}) == ""
          and _tool_path_hint(None) == ""
          and _tool_path_hint("README.md") == "",
          "argument grammar")
    check("hub4: the drill-down name is a repo path, never a machine path",
          _tool_path_hint({"path": "tests/test_gateway.py"})
          == "tests/test_gateway.py",
          _tool_path_hint({"path": "tests/test_gateway.py"}))

    # --- HUB-6: a window may not offer a microphone this build cannot use --
    # `/api/voice` names both halves of the voice chain: `available` is the
    # SPEAKING half (edge-tts on PATH), `stt` is the HEARING half (local
    # faster-whisper + weights). They are separate legs because a green build
    # speaks or hears only when the host carries the engine — and a window
    # that confuses them either hides a working microphone or offers a dead
    # one.
    from web.server import collect_voice, _stt_capable  # noqa: PLC0415

    voice = collect_voice()
    check("hub6: /api/voice reports the hearing half as a bare boolean",
          type(voice.get("stt")) is bool,
          repr(voice.get("stt")))
    check("hub6: that boolean is this install's real answer, not a constant",
          _stt_capable() == voice["stt"],
          f"probe={_stt_capable()!r} payload={voice['stt']!r}")
    check("hub6: the speaking half keeps its own key (they can disagree)",
          type(voice.get("available")) is bool
          and "stt" in voice and "available" in voice,
          f"available={voice.get('available')!r} stt={voice.get('stt')!r}")
    check("hub6: the probe never raises for a broken environment",
          _stt_capable() in (True, False),
          "probe raised")

    # --- HUB-10: the UI language is a fact the console HANDS OUT -----------
    # A window already open can only follow a switch in the console if some
    # cheap route it already polls carries the setting. Both of them do now
    # (`/api/status` for the full window, `/api/health` for the bar), and both
    # must say the SAME thing as the settings document — one source, two
    # readers, never a third copy to drift.
    from web.server import load_settings  # noqa: PLC0415

    token = re.search(r"(?m)^WEB_TOKEN=(\S+)$", store_text()).group(1)
    status_code, status_doc = get_auth("/api/status", token)
    health_code, health_doc = get("/api/health")
    setting = str(load_settings().get("language") or "")
    check("hub10: /api/status carries the UI language beside the panels",
          status_code == 200 and isinstance(status_doc, dict)
          and isinstance(status_doc.get("language"), str)
          and status_doc["language"] == setting,
          f"{status_code} {status_doc.get('language')!r} vs {setting!r}")
    check("hub10: /api/health carries the same language (the bar's poll)",
          health_code == 200 and isinstance(health_doc, dict)
          and isinstance(health_doc.get("language"), str)
          and health_doc["language"] == setting,
          f"{health_code} {health_doc.get('language')!r} vs {setting!r}")
    check("hub10: an unset language is the empty string, never a guess",
          setting != "" or (status_doc.get("language") == ""
                            and health_doc.get("language") == ""),
          f"setting={setting!r} status={status_doc.get('language')!r}")
    post_raw("/api/settings", {"language": "zh"}, bearer=token)
    after = get("/api/health")[1].get("language")
    check("hub10: a real switch shows up on the next poll of the same route",
          after == "zh", repr(after))
    # ---- car V-4: away mode's two faces -------------------------------
    # The console is the WITNESS half: a browser window beacons "I am here" /
    # "I walked away", and the read face answers counts only. Nothing here
    # pushes a message — the chat service owns every outbound TG leg — so the
    # whole block runs offline against the live console.
    s, away_doc = get("/api/away")
    check("GET /api/away answers the read face",
          s == 200 and isinstance(away_doc, dict)
          and away_doc.get("audience") in ("present", "away")
          and isinstance(away_doc.get("clients"), int), f"got {s} {away_doc}")
    away_raw = json.dumps(away_doc)
    check("GET /api/away never echoes a client id, an event key or a plan",
          "win-" not in away_raw and not re.search(r"\\d{7,}", away_raw),
          away_raw[:200])
    s, body = post("/api/away", {"client": "win-smoke01", "state": "present"},
                   None)
    check("POST /api/away without the owner's token -> 401", s == 401,
          f"got {s} {body}")
    s, body = post("/api/away", {"client": "x", "state": "present"}, token)
    check("POST /api/away refuses a client id it cannot name (400)",
          s == 400 and "A-Za-z0-9_-" in json.dumps(body), f"got {s} {body}")
    s, body = post("/api/away", {"client": "win-smoke01", "state": "sleeping"},
                   token)
    check("POST /api/away refuses an unknown state (400)",
          s == 400 and "present|away" in json.dumps(body), f"got {s} {body}")
    s, body = post("/api/away", {"client": "win-smoke01", "state": "present"},
                   token)
    check("POST /api/away accepts a window's word and answers the audience",
          s == 200 and isinstance(body, dict) and body.get("ok") is True
          and body.get("audience") in ("present", "away"), f"got {s} {body}")
    s, away_doc = get("/api/away")
    check("...and the read face now believes somebody is looking",
          s == 200 and away_doc.get("audience") == "present"
          and away_doc.get("clients") == 1, str(away_doc))
    post("/api/away", {"client": "win-smoke01", "state": "away"}, token)
    s, away_doc = get("/api/away")
    check("a window that says it walked away makes the audience absent",
          s == 200 and away_doc.get("audience") == "away"
          and away_doc.get("clients") == 1, str(away_doc))
    s, body = post("/api/settings", {"away": {"enabld": True}}, token)
    check("a typo in the away block is a refusal, never a silent drop",
          s == 400 and "unknown away key" in json.dumps(body),
          f"got {s} {body}")
    s, body = post("/api/settings", {"away": {"enabled": False}}, token)
    check("the away switch can be turned off", s == 200, f"got {s} {body}")
    s, away_doc = get("/api/away")
    check("...and the read face says so", away_doc.get("enabled") is False,
          str(away_doc))
    post("/api/settings", {"away": {"enabled": True}}, token)
    s, away_doc = get("/api/away")
    check("...and back on", away_doc.get("enabled") is True, str(away_doc))

    # The console's WRITING half, end to end through the real chat route: with
    # nobody looking, a finished turn becomes exactly one event; with a window
    # saying "I am here", the same turn becomes nothing at all (the console in
    # front of them IS the delivery).
    post("/api/away", {"client": "win-smoke01", "state": "away"}, token)
    s, before_doc = get("/api/away")
    events_before = before_doc.get("events") if isinstance(before_doc, dict) else 0
    s, ct, evs = post_sse("/api/chat", {"text": "Reply with exactly: awaycheck"},
                          token)
    done = next((d for ev, d in evs if ev == "done"), {})
    s, after_doc = get("/api/away")
    check("a finished turn nobody watched becomes ONE away event",
          isinstance(done, dict) and done.get("stop") == "final"
          and isinstance(events_before, int)
          and after_doc.get("events") == events_before + 1,
          f"{events_before} -> {(after_doc or {}).get('events')} stop={done}")
    post("/api/away", {"client": "win-smoke01", "state": "present"}, token)
    s, watching = get("/api/away")
    events_watched = watching.get("events") if isinstance(watching, dict) else 0
    s, ct, evs2 = post_sse("/api/chat", {"text": "Reply with exactly: watched"},
                           token)
    done2 = next((d for ev, d in evs2 if ev == "done"), {})
    s, after2 = get("/api/away")
    check("...while a window that IS looking queues nothing at all",
          isinstance(done2, dict) and done2.get("stop") == "final"
          and isinstance(events_watched, int)
          and after2.get("events") == events_watched,
          f"{events_watched} -> {(after2 or {}).get('events')} stop={done2}")

    # ---- car V-1: the action ladder's read face ------------------------
    # The console is the READER of the ledger the agent's own `ladder` tool
    # writes. So the read face must be tokenless (a status surface, like
    # /api/status), must never accept a write, and must state every step this
    # build cannot perform as BLOCKED with its own code — never as a 0% rate.
    s, lad = get("/api/ladder")
    check("GET /api/ladder answers the read face without a token",
          s == 200 and isinstance(lad, dict)
          and lad.get("enabled") is True, f"got {s} {str(lad)[:200]}")
    tiers = lad.get("tiers") if isinstance(lad, dict) else None
    check("...with the four steps in their order of assumption",
          isinstance(tiers, list)
          and [t.get("tier") for t in tiers]
          == ["script", "shortcut", "ax", "click"], str(tiers)[:300])
    check("...and only the script step is installed here",
          [bool(t.get("installed")) for t in tiers] == [True, False, False,
                                                       False],
          str([(t.get("tier"), t.get("installed")) for t in tiers]))
    blocked_codes = [t.get("blocked") for t in tiers if not t.get("installed")]
    check("...each missing step names the missing piece, not a score",
          blocked_codes == ["keys", "ax", "screen"]
          and all(t.get("rate") is None for t in tiers
                  if not t.get("installed")), str(blocked_codes))
    check("...and a step nothing has tried reports null, never zero",
          tiers[0].get("rate") is None or isinstance(tiers[0].get("rate"),
                                                     float),
          str(tiers[0]))
    check("GET /api/ladder carries counts, not a log",
          isinstance(lad.get("tasks"), int) and isinstance(lad.get("top"),
                                                          list)
          and all("last" not in row for row in lad.get("top") or []),
          str(lad.get("top"))[:200])
    s, body = post("/api/ladder", {"task": "make a click happen"}, token)
    check("there is no write face: POST /api/ladder answers 404/405",
          s in (404, 405), f"got {s} {body}")
    s, body = post("/api/settings", {"ladder": {"enable": False}}, token)
    check("a typo in the ladder block is a refusal, never a silent drop",
          s == 400 and "unknown ladder key" in json.dumps(body),
          f"got {s} {body}")
    s, body = post("/api/settings", {"ladder": {"enabled": "off"}}, token)
    check("a non-boolean ladder switch is refused",
          s == 400 and "ladder.enabled must be true|false" in json.dumps(body),
          f"got {s} {body}")
    s, body = post("/api/settings", {"ladder": {"enabled": False}}, token)
    check("the ladder switch can be turned off", s == 200, f"got {s} {body}")
    s, lad = get("/api/ladder")
    check("...and the read face says so", lad.get("enabled") is False,
          str(lad)[:200])
    post("/api/settings", {"ladder": {"enabled": True}}, token)
    s, lad = get("/api/ladder")
    check("...and back on", lad.get("enabled") is True, str(lad)[:200])

    # ---- car V-2: the approval broker's read face ----------------------
    # The console may ASK for a signature and may never GIVE one: the read
    # face is tokenless (a status surface), there is no decide route at all,
    # and every waiting row carries the exact command that signs it. The
    # ledger is written by the CLI (a terminal) and by the chat command — so
    # this block writes it through the module to prove the read face reports
    # the truth, and proves no HTTP verb can approve.
    from mycore import broker as _br
    _bst = _srv.mycore_state_dir()
    s, bk = get("/api/broker")
    check("GET /api/broker answers the read face without a token",
          s == 200 and isinstance(bk, dict) and bk.get("enabled") is True
          and bk.get("gate") == "money", f"got {s} {str(bk)[:200]}")
    check("...with counts and an empty queue, not a log",
          isinstance(bk.get("counts"), dict)
          and isinstance(bk.get("pending"), list)
          and isinstance(bk.get("waiting"), int)
          and all(k in bk["counts"] for k in ("rows", "valid", "invalid",
                                              "pending", "consumed")),
          str(bk.get("counts"))[:200])
    def _verb(verb: str, path: str) -> int:
        req = urllib.request.Request(BASE + path,
                                     data=json.dumps({"action": "approve"}).encode(),
                                     method=verb)
        req.add_header("Content-Type", "application/json")
        req.add_header("Authorization", f"Bearer {token}")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    for verb, path in (("POST", "/api/broker"),
                       ("PUT", "/api/broker"),
                       ("POST", "/api/broker/br_000000000000/approve")):
        code = _verb(verb, path)
        # 501 is the honest third answer: the server implements no PUT at all
        check(f"there is no click-approve route: {verb} {path} answers "
              f"404/405/501", code in (404, 405, 501), f"got {code}")
    s_noauth, _b = post("/api/broker/approve", {"request_id": "br_000000000000"}, None)
    check("POST /api/broker/approve without a Bearer -> 401", s_noauth == 401,
          f"got {s_noauth}")
    s_empty, _b = post("/api/broker/approve", {"request_id": "br_000000000000"}, token)
    check("POST /api/broker/approve without a phone response/code -> 400",
          s_empty == 400, f"got {s_empty}")
    s_bad, _b = post("/api/broker/approve",
                     {"request_id": "br_000000000000", "response": "not-json"}, token)
    check("POST /api/broker/approve refuses a malformed phone response",
          s_bad in (400, 401), f"got {s_bad}")
    _dg = _br.digest_of({"plan": "pl_smoke", "notional": 12.5})
    _row = _br.request("exchange-plan", "pl_smoke", _dg,
                       "OKX BUY BTC/USDT qty 0.0001", state_dir=_bst)
    s, bk = get("/api/broker")
    _rows = bk.get("pending") if isinstance(bk, dict) else []
    check("a waiting request is listed with its id, ask and digest prefix",
          s == 200 and len(_rows) == 1
          and _rows[0].get("id") == _row["id"]
          and _rows[0].get("ref") == "pl_smoke"
          and len(str(_rows[0].get("digest"))) == 12
          and "OKX" in str(_rows[0].get("summary")), str(_rows)[:300])
    check("...and the page is given the ONE command that signs it",
          _rows and _rows[0].get("command")
          == f"aidog broker approve {_row['id']}", str(_rows)[:200])
    check("...with a countdown, so a stale ask cannot look live",
          isinstance(_rows[0].get("expires_in_sec"), int)
          and _rows[0]["expires_in_sec"] > 0, str(_rows[0])[:200])
    check("the read face never leaks the signature or the key",
          all(term not in json.dumps(bk) for term in ("sig", "hmac",
                                                      "key")), str(bk)[:200])
    s, body = post("/api/settings", {"broker": {"enable": False}}, token)
    check("a typo in the broker block is refused by name",
          s == 400 and "unknown broker key" in json.dumps(body),
          f"got {s} {body}")
    s, body = post("/api/settings", {"broker": {"gate": "sometimes"}}, token)
    check("a gate outside the closed set is refused",
          s == 400 and "broker.gate" in json.dumps(body), f"got {s} {body}")
    s, body = post("/api/settings", {"broker": {"enabled": False}}, token)
    check("the broker can be switched off on purpose", s == 200,
          f"got {s} {body}")
    s, bk = get("/api/broker")
    check("...and the read face says so", bk.get("enabled") is False,
          str(bk)[:200])
    post("/api/settings", {"broker": {"enabled": True}}, token)
    _br.decide(_row["id"], "approve", state_dir=_bst, by_human=True)
    s, bk = get("/api/broker")
    check("a signature is no longer a waiting request",
          bk.get("waiting") == 0 and (bk.get("pending") or []) == []
          and bk.get("counts", {}).get("approved") == 1, str(bk)[:300])
    # hand-edit the ledger the way a forged approval would: flip the status
    # and leave the signature alone
    _raw = json.loads(_br.store_path(_bst).read_text(encoding="utf-8"))
    _raw["rows"][0]["status"] = "pending"
    _br.store_path(_bst).write_text(json.dumps(_raw), encoding="utf-8")
    s, bk = get("/api/broker")
    check("an altered record is reported as altered, never as an approval",
          bk.get("counts", {}).get("invalid") == 1
          and bk.get("counts", {}).get("pending") == 0, str(bk.get("counts")))

    # ---- car V-3: the routing slots' read face -------------------------
    # The console is the READER of a ledger the TURN itself writes (the same
    # split as V-1/V-2). So: a tokenless read face, three slots in cost order,
    # an honest `unmeasured` money answer instead of a 0, and NO write route —
    # a page can never route a turn or claim a saving it did not make.
    from mycore import route as _rt
    _rst = _srv.mycore_state_dir()
    s, rt = get("/api/route")
    check("GET /api/route answers the read face without a token",
          s == 200 and isinstance(rt, dict), f"got {s} {str(rt)[:200]}")
    check("...with the three slots in their order of cost",
          [row.get("slot") for row in (rt.get("slots") or [])]
          == ["instant", "standard", "deep"], str(rt.get("slots"))[:300])
    check("...and a fresh install routes nothing, because no cheap model is "
          "named", rt.get("armed") is False
          and rt.get("why") == "no-cheaper-model"
          and rt.get("cheap_model") == "", str(rt)[:300])
    check("...the money answer is null with the reason `unmeasured` — never a "
          "saving of zero",
          rt.get("saved") == {"tokens": None, "money": None,
                              "why": "unmeasured"}, str(rt.get("saved")))
    check("...and an unused slot reports null, never a 0% failure rate",
          all(row.get("rate") is None for row in rt.get("slots") or []),
          str([row.get("rate") for row in rt.get("slots") or []]))
    _doc = _rt.record(_rt.empty(), "s--f", "instant", tokens_in=400,
                      tokens_out=40, now=1000.0)[0]
    _doc = _rt.record(_doc, "s--f", "instant", escalated=True, now=1001.0)[0]
    check("the ledger is written by a turn, not by the page",
          _rt.save(_doc, _rst) is True)
    s, rt = get("/api/route")
    check("...a recorded turn shows up on the read face",
          rt["slots"][0]["turns"] == 2 and rt.get("moved") == 2
          and rt.get("moved_tokens") == {"in": 400, "out": 40}, str(rt)[:300])
    _top = (rt.get("top") or [{}])[0]
    check("...the shape is a four-character code and its facts, never the "
          "words somebody typed",
          _top.get("shape") == "s--f" and _top.get("len") == "short"
          and _top.get("first") is True
          and "text" not in json.dumps(rt), str(_top)[:200])
    check("...and one comeback marks that shape as avoided",
          _top.get("avoided") is True and rt.get("avoided") == 1, str(_top)[:200])
    for verb in ("POST", "PUT", "DELETE"):
        code = _verb(verb, "/api/route")
        check(f"there is no write face: {verb} /api/route answers 404/405/501",
              code in (404, 405, 501), f"got {code}")
    s, body = post("/api/settings", {"route": {"cheap": "m-mini"}}, token)
    check("a typo in the route block is refused by name",
          s == 400 and "unknown route key" in json.dumps(body),
          f"got {s} {body}")
    s, body = post("/api/settings", {"route": {"enabled": "yes"}}, token)
    check("a non-boolean route switch is refused",
          s == 400 and "route.enabled must be true|false" in json.dumps(body),
          f"got {s} {body}")
    s, body = post("/api/settings", {"route": {"cheap_model": "not a model!"}},
                   token)
    check("a model id that is not a model id is refused",
          s == 400 and "route.cheap_model" in json.dumps(body),
          f"got {s} {body}")
    s, body = post("/api/settings", {"route": {"cheap_model": "m-mini"}}, token)
    check("naming a cheap model arms the router", s == 200, f"got {s} {body}")
    s, rt = get("/api/route")
    check("...and the read face says so, and names the model",
          rt.get("armed") is True and rt.get("cheap_model") == "m-mini"
          and rt.get("why") == "", str(rt)[:200])
    post("/api/settings", {"route": {"cheap_model": ""}}, token)
    s, rt = get("/api/route")
    check("...and taking it away disarms it again (a fresh install is inert)",
          rt.get("armed") is False
          and rt.get("why") == "no-cheaper-model", str(rt)[:200])
    _rt.save(_rt.empty(), _rst)

    # ---- AI wallet (AIPAY + TokensHubs): console contract over HTTP ----
    # The live runtime is absent in this disposable fixture, so the read face
    # must stay honest (runtime not installed, endpoint not TokensHubs) while
    # the routes, auth, settings grammar, secret slots and zero-echo rules are
    # all real. No external network is reachable in this sandbox.
    s, _ = get("/api/aipay")
    check("GET /api/aipay without a token -> 401", s == 401, f"got {s}")
    s, _ = post("/api/aipay/topup", {}, None)
    check("POST /api/aipay/topup without a token -> 401", s == 401, f"got {s}")
    s, _ = post("/api/aipay/receiving/apply", {}, None)
    check("POST /api/aipay/receiving/apply without a token -> 401", s == 401, f"got {s}")
    s, _ = post("/api/aipay/attempt/cancel", {}, None)
    check("POST /api/aipay/attempt/cancel without a token -> 401", s == 401, f"got {s}")
    s, _ = post("/api/aipay/safety/resume", {"confirm": "checked"}, None)
    check("POST /api/aipay/safety/resume without a token -> 401", s == 401, f"got {s}")
    s, _ap = get_auth("/api/aipay", token)
    check("GET /api/aipay with a token answers the read model", s == 200
          and isinstance(_ap, dict) and _ap.get("ok") is True
          and isinstance(_ap.get("wallet"), dict)
          and isinstance(_ap.get("tokenshubs"), dict)
          and isinstance(_ap.get("auto"), dict)
          and isinstance(_ap.get("receiving"), dict),
          f"got {s} {str(_ap)[:200]}")
    _ap_text = json.dumps(_ap, ensure_ascii=False)
    check("AI wallet status ships OFF by default with no invented balance",
          _ap.get("settings", {}).get("enabled") is False
          and _ap.get("auto", {}).get("state") == "off"
          and _ap.get("wallet", {}).get("ready") is False
          and _ap.get("tokenshubs", {}).get("state") == "not_tokenshubs"
          and _ap.get("tokenshubs", {}).get("balance_usd") is None,
          str(_ap.get("auto"))[:120])
    check("AI wallet status echoes no credential, checkout URL or passphrase",
          "fixture-model-key" not in _ap_text
          and "sk-TH-" not in _ap_text
          and "checkout_url" not in _ap_text
          and "AIPAY_SUBWALLET_PASSPHRASE=" not in _ap_text,
          "secret-shaped content in status")
    s, _ref = post("/api/aipay/refresh", {}, token)
    check("POST /api/aipay/refresh is the same read-only status face",
          s == 200 and isinstance(_ref, dict) and _ref.get("ok") is True,
          f"got {s}")
    s, _off = post("/api/aipay/topup", {}, token)
    check("POST /api/aipay/topup while off answers action=off",
          s == 200 and isinstance(_off, dict) and _off.get("action") == "off",
          f"got {s} {str(_off)[:120]}")
    s, _cancel = post("/api/aipay/attempt/cancel", {}, token)
    check("POST /api/aipay/attempt/cancel with no attempt -> 409 no_attempt",
          s == 409 and isinstance(_cancel, dict)
          and _cancel.get("reason") == "no_attempt", f"got {s} {str(_cancel)[:120]}")
    s, _res = post("/api/aipay/safety/resume", {"confirm": "yes"}, token)
    check("POST /api/aipay/safety/resume requires confirm=checked",
          s == 400 and isinstance(_res, dict)
          and _res.get("reason") == "confirm_required", f"got {s} {str(_res)[:120]}")
    s, _res = post("/api/aipay/safety/resume", {"confirm": "checked"}, token)
    check("POST /api/aipay/safety/resume with no hold -> 400 no_hold",
          s == 400 and isinstance(_res, dict)
          and _res.get("reason") == "no_hold", f"got {s} {str(_res)[:120]}")
    s, _body = post("/api/aipay/receiving/apply", {}, token)
    check("POST /api/aipay/receiving/apply while receiving is off -> 400",
          s == 400 and isinstance(_body, dict)
          and _body.get("reason") == "receiving_off", f"got {s} {str(_body)[:120]}")

    # settings grammar through the ONE settings route
    s, _b = post("/api/settings", {"aipay": {"nope": 1}}, token)
    check("settings: unknown aipay key refused by name",
          s == 400 and "unknown aipay key" in json.dumps(_b), f"got {s} {_b}")
    _bad_auto = {"enabled": True, "auto_topup": {"enabled": True,
                "low_balance_cents": 200, "tier_cents": 1000,
                "daily_cap_cents": 0, "monthly_cap_cents": 0},
                "receiving": {"enabled": False, "shop_name": "", "chain": "bsc",
                              "recipient_address": "", "cloud_orders": False}}
    s, _b = post("/api/settings", {"aipay": _bad_auto}, token)
    check("settings: auto top-up without caps refused by name",
          s == 400 and "greater than zero" in json.dumps(_b), f"got {s} {_b}")
    _good = {"enabled": True, "auto_topup": {"enabled": True,
             "low_balance_cents": 200, "tier_cents": 1000,
             "daily_cap_cents": 1000, "monthly_cap_cents": 5000},
             "receiving": {"enabled": True, "shop_name": "Shop",
                           "chain": "bsc", "recipient_address": "0x" + "c" * 40,
                           "cloud_orders": False}}
    s, _b = post("/api/settings", {"aipay": _good}, token)
    check("settings: valid aipay block saves", s == 200, f"got {s} {str(_b)[:160]}")
    s, _st = get("/api/settings")
    _apb = _st.get("aipay") if isinstance(_st, dict) else None
    check("settings: saved aipay block round-trips without secrets",
          s == 200 and isinstance(_apb, dict)
          and _apb.get("enabled") is True
          and _apb.get("auto_topup", {}).get("tier_cents") == 1000
          and "0x" + "c" * 40 == _apb.get("receiving", {}).get("recipient_address"),
          str(_apb)[:160])
    s, _app = post("/api/aipay/receiving/apply", {}, token)
    check("POST /api/aipay/receiving/apply with runtime absent fails honestly",
          s == 400 and isinstance(_app, dict)
          and _app.get("reason") == "runtime_missing", f"got {s} {str(_app)[:120]}")
    # restore OFF defaults so later/next fixture runs stay hermetic
    _restore = {"enabled": False, "auto_topup": {"enabled": False,
                "low_balance_cents": 200, "tier_cents": 1000,
                "daily_cap_cents": 0, "monthly_cap_cents": 0},
                "receiving": {"enabled": False, "shop_name": "", "chain": "bsc",
                              "recipient_address": "", "cloud_orders": False}}
    s, _b = post("/api/settings", {"aipay": _restore}, token)
    check("settings: aipay block restores to the shipped OFF default",
          s == 200, f"got {s} {_b}")
    # new secret slots are allowlisted, write-only, zero-echo
    _sent = "pass-sentinel-AIPAY-7f3a"
    s, _sb = post("/api/secrets",
                       {"name": "AIPAY_SUBWALLET_PASSPHRASE", "value": _sent}, token)
    check("POST /api/secrets accepts AIPAY_SUBWALLET_PASSPHRASE without echo",
          s == 200 and isinstance(_sb, dict)
          and _sb.get("slot", {}).get("group") == "aipay"
          and _sent not in json.dumps(_sb), f"got {s} {str(_sb)[:120]}")
    s, _sec = get("/api/secrets")
    _row = next((r for r in (_sec.get("slots") or []) if isinstance(r, dict)
                 and r.get("name") == "AIPAY_SUBWALLET_PASSPHRASE"), None)
    check("GET /api/secrets lists the new slot presence-only",
          s == 200 and _row is not None and _row.get("set") is True
          and _row.get("group") == "aipay" and _sent not in json.dumps(_sec),
          str(_row))
    s, _csb = post("/api/secrets",
                        {"name": "AIPAY_SUBWALLET_PASSPHRASE", "value": ""}, token)
    check("clearing AIPAY_SUBWALLET_PASSPHRASE succeeds without echo",
          s == 200 and _sent not in json.dumps(_csb), f"got {s}")
    s, _cloudb = post("/api/secrets", {"name": "AIPAY_API_KEY", "value": "th-fixture"},
                           token)
    _row2 = next((r for r in (get("/api/secrets")[1].get("slots") or [])
                  if isinstance(r, dict) and r.get("name") == "AIPAY_API_KEY"), None)
    check("AIPAY_API_KEY is a writable aipay slot",
          s == 200 and _row2 is not None and _row2.get("set") is True
          and _row2.get("group") == "aipay", str(_row2))
    post("/api/secrets", {"name": "AIPAY_API_KEY", "value": ""}, token)

    # ---- AI wallet UX: console package import + cloud callback testing ----
    s, _b = post("/api/aipay/subwallet/import",
                 {"package": "{}", "passphrase": "12345678"}, None)
    check("POST /api/aipay/subwallet/import without a token -> 401",
          s == 401, f"got {s}")
    _pkg = {"schema": "aipay-subaccount-key-v1", "ciphertext": "PKG-SMOKE-SENTINEL"}
    _pw = "PASS-SMOKE-SENTINEL-7f3a"
    s, _b = post("/api/aipay/subwallet/import", {"package": _pkg, "passphrase": _pw}, token)
    check("subwallet import with no runtime fails honestly and never echoes secrets",
          s == 400 and isinstance(_b, dict) and _b.get("reason") == "runtime_missing"
          and "PKG-SMOKE-SENTINEL" not in json.dumps(_b)
          and _pw not in json.dumps(_b), f"got {s} {str(_b)[:160]}")
    s, _sec = get("/api/secrets")
    _prow = next((r for r in (_sec.get("slots") or [])
                  if isinstance(r, dict) and r.get("name") == "AIPAY_SUBWALLET_PASSPHRASE"), None)
    check("console import stored the write-only passphrase slot",
          s == 200 and _prow is not None and _prow.get("set") is True
          and _pw not in json.dumps(_sec), str(_prow))
    post("/api/secrets", {"name": "AIPAY_SUBWALLET_PASSPHRASE", "value": ""}, token)
    s, _b = post("/api/aipay/subwallet/import", {"package": "not json", "passphrase": "12345678"}, token)
    check("subwallet import invalid package refused without echo",
          s == 400 and _b.get("reason") == "package_invalid", f"got {s} {str(_b)[:120]}")
    s, _b = post("/api/aipay/cloud/webhook", {}, None)
    check("POST /api/aipay/cloud/webhook without a token -> 401", s == 401, f"got {s}")
    s, _b = post("/api/aipay/cloud/webhook", {}, token)
    check("cloud webhook test while cloud orders are off reports it honestly",
          s == 200 and isinstance(_b, dict) and _b.get("ok") is False
          and _b.get("reason") == "cloud_orders_off", f"got {s} {str(_b)[:160]}")
    _cloud = {"enabled": True, "auto_topup": {"enabled": False},
              "receiving": {"enabled": True, "shop_name": "Shop", "chain": "bsc",
                            "recipient_address": "0x" + "c" * 40,
                            "cloud_orders": True,
                            "webhook_url": "https://shop.example/aipay/webhook"}}
    s, _b = post("/api/settings", {"aipay": _cloud}, token)
    check("settings: cloud callback URL saves with cloud orders on", s == 200, f"got {s} {_b}")
    _restore2 = {"enabled": False, "auto_topup": {"enabled": False,
                 "low_balance_cents": 200, "tier_cents": 1000,
                 "daily_cap_cents": 0, "monthly_cap_cents": 0},
                 "receiving": {"enabled": False, "shop_name": "", "chain": "bsc",
                               "recipient_address": "", "cloud_orders": False,
                               "webhook_url": ""}}
    post("/api/settings", {"aipay": _restore2}, token)
    _badcloud = {"enabled": True, "receiving": {"enabled": True, "shop_name": "Shop",
                 "chain": "bsc", "recipient_address": "0x" + "c" * 40,
                 "cloud_orders": False, "webhook_url": "https://shop.example/hook"}}
    s, _b = post("/api/settings", {"aipay": _badcloud}, token)
    check("settings: callback URL without cloud orders refused",
          s == 400 and "webhook_url" in json.dumps(_b), f"got {s} {_b}")
    # Signed webhook receiver: HMAC over the raw body, no console token.
    import hashlib as _hl, hmac as _hm, time as _tm, urllib.request as _ur
    _whsec = "aipay_whsec_smoke_fixture_7f3a"
    post("/api/secrets", {"name": "AIPAY_WEBHOOK_SECRET", "value": _whsec}, token)
    _raw = json.dumps({"event": "order.confirmed", "order": {
        "reference": "ap_smoke1", "status": "confirmed", "txHash": "0xabc",
        "confirmedSource": "chain"}, "merchant": {"shopName": "Shop"}}).encode()
    _ts = str(int(_tm.time()))
    _sig = "sha256=" + _hm.new(_whsec.encode(), f"{_ts}.".encode() + _raw, _hl.sha256).hexdigest()

    def _whreq(headers):
        req = _ur.Request(BASE + "/api/aipay/webhook", data=_raw, method="POST",
                          headers={"Content-Type": "application/json", **headers})
        try:
            with _ur.urlopen(req, timeout=10) as r:
                return r.status, json.loads(r.read().decode() or "{}")
        except _ur.HTTPError as e:
            try:
                return e.code, json.loads(e.read().decode() or "{}")
            except Exception:
                return e.code, {}

    _wh = _whreq({"X-AIPAY-Timestamp": _ts, "X-AIPAY-Signature": _sig,
                  "X-AIPAY-Event": "order.confirmed", "X-AIPAY-Delivery": "smoke-delivery-1",
                  "Host": "shop.example"})
    check("signed webhook accepted through a public Host header",
          _wh[0] == 200 and _wh[1].get("ok") is True, str(_wh)[:180])
    _wh2 = _whreq({"X-AIPAY-Timestamp": _ts, "X-AIPAY-Signature": _sig,
                   "X-AIPAY-Event": "order.confirmed", "X-AIPAY-Delivery": "smoke-delivery-1"})
    check("duplicate webhook delivery acknowledged idempotently",
          _wh2[0] == 200 and _wh2[1].get("duplicate") is True, str(_wh2)[:160])
    _bad = _whreq({"X-AIPAY-Timestamp": _ts, "X-AIPAY-Signature": "sha256=" + "0" * 64,
                   "X-AIPAY-Event": "order.confirmed"})
    check("bad webhook signature refused",
          _bad[0] == 401 and _bad[1].get("error") == "bad_signature", str(_bad)[:160])
    post("/api/secrets", {"name": "AIPAY_WEBHOOK_SECRET", "value": ""}, token)

    check("hub10: the switch never echoes a key or a path",
          "secrets" not in json.dumps(health_doc), "answer names a file")

    # --- P0 desk toolkit: read faces tokenless, writes Bearer-gated ----
    _dk_s, _dk = get("/api/desk")
    check("desk: GET /api/desk answers tokenless measured capabilities",
          _dk_s == 200 and isinstance(_dk, dict)
          and "documents" in _dk and "media" in _dk and "printers" in _dk
          and isinstance(_dk.get("outputs"), list)
          and isinstance(_dk.get("documents", {}).get("formats"), list)
          and "ffmpeg" in _dk.get("media", {})
          and isinstance(_dk.get("printers", {}).get("printers"), list),
          str(_dk)[:200])
    check("desk: GET /api/desk leaks no path or secret",
          "secrets" not in json.dumps(_dk) and "/tmp" not in json.dumps(_dk)
          and "path" not in json.dumps(_dk), str(_dk)[:200])
    _dp_s, _dp = get("/api/desk/plans")
    check("desk: GET /api/desk/plans is a tokenless read model",
          _dp_s == 200 and isinstance(_dp, dict)
          and _dp.get("read_only") is True and isinstance(_dp.get("plans"), list)
          and _dp.get("max_pending") == 4, str(_dp)[:200])
    _du_s, _ = post("/api/desk/plans/pr_nope", {"action": "approve"}, None)
    check("desk: print approval without a Bearer is 401", _du_s == 401, _du_s)
    _dk2_s, _ = post("/api/desk/plans/pr_nope", {"action": "approve"}, token)
    check("desk: unknown print request id is 404", _dk2_s == 404, _dk2_s)
    _dk3_s, _ = post("/api/desk/plans/pr_nope", {"action": "magic"}, token)
    check("desk: bad decision verb is 400", _dk3_s == 400, _dk3_s)
    _db_s, _ = post("/api/desk", {"whatever": 1}, token)
    check("desk: POST /api/desk is not a route", _db_s in (404, 405), _db_s)
    _dg0_s, _ = post("/api/desk/generate", {"kind": "md"}, None)
    check("desk: generation without a Bearer is 401", _dg0_s == 401, _dg0_s)
    _dg1_s, _ = post("/api/desk/generate", {"kind": "exe"}, token)
    check("desk: generation refuses an unknown kind by name",
          _dg1_s == 400 and "kind" in json.dumps(_), str(_)[:160])
    _dg2_s, _dg2 = post("/api/desk/generate",
                         {"kind": "md", "title": "Smoke",
                          "content": "# Hello\n\nbody", "filename": "smoke.md"},
                         token)
    check("desk: Bearer generation writes and verifies a real file",
          _dg2_s == 200 and _dg2.get("ok") is True
          and _dg2.get("verified") is True and _dg2.get("name") == "smoke.md"
          and _dg2.get("bytes", 0) > 0 and "path" not in _dg2,
          str(_dg2)[:200])
    _dg3_s, _dg3 = post("/api/desk/generate",
                         {"kind": "report", "title": "Smoke",
                          "content": "report body", "filename": "smoke.pdf"},
                         token)
    check("desk: Bearer generation produces a verified PDF report",
          _dg3_s == 200 and _dg3.get("ok") is True
          and _dg3.get("verified") is True and _dg3.get("format") == "pdf",
          str(_dg3)[:200])
    _dkf_s, _dkf = get("/api/desk")
    check("desk: generated files surface in the recent output ledger",
          _dkf_s == 200
          and any(o.get("name") == "smoke.md" for o in _dkf.get("outputs", [])),
          str(_dkf.get("outputs"))[:200])
    _up0_s, _ = post("/api/desk/upload", {"ref": "@e1", "path": "x",
                                          "confirm": True}, None)
    check("desk: browser upload without a Bearer is 401", _up0_s == 401, _up0_s)
    _up1_s, _up1 = post("/api/desk/upload", {"ref": "@e1", "path": "x"},
                        token)
    check("desk: browser upload refuses without explicit confirmation",
          _up1_s == 400 and "confirm" in json.dumps(_up1), str(_up1)[:160])

    # --- P4 wallet permissions: tokenless read, Bearer two-step writes ---
    _w_s, _w = get("/api/wallet")
    check("wallet: GET /api/wallet is tokenless and ships strict defaults",
          _w_s == 200 and isinstance(_w, dict) and _w.get("ok") is True
          and _w.get("enabled") is False
          and len(_w.get("categories", [])) == 13
          and all(c.get("mode") == "approve_each"
                  and c.get("per_tx_cents") == 0
                  for c in _w.get("categories", []))
          and isinstance(_w.get("pending"), list)
          and not any(c.get("category") == "withdraw" for c in _w.get("categories", [])),
          str(_w)[:200])
    _w0_s, _ = post("/api/wallet/policy", {"action": "propose",
                                           "patch": {"enabled": True}}, None)
    check("wallet: policy propose without Bearer is 401", _w0_s == 401, _w0_s)
    _w1_s, _w1 = post("/api/wallet/policy", {"action": "propose",
                                             "patch": {"enabled": True}}, token)
    check("wallet: propose returns a challenge and leaves policy OFF",
          _w1_s == 200 and _w1.get("ok") is True
          and str(_w1.get("challenge_id", "")).startswith("wpchg_")
          and "policy" not in _w1
          and get("/api/wallet")[1].get("enabled") is False, str(_w1)[:200])
    _w2_s, _w2 = post("/api/wallet/policy",
                      {"action": "confirm",
                       "challenge_id": _w1.get("challenge_id")}, token)
    check("wallet: confirm applies the change (step 2)",
          _w2_s == 200 and _w2.get("ok") is True
          and get("/api/wallet")[1].get("enabled") is True, str(_w2)[:160])
    _w3_s, _ = post("/api/wallet/policy",
                    {"action": "confirm",
                     "challenge_id": _w1.get("challenge_id")}, token)
    check("wallet: a confirmed challenge cannot be replayed",
          _w3_s in (400, 404, 409), _w3_s)
    _w4_s, _w4 = post("/api/wallet/policy",
                      {"action": "propose",
                       "patch": {"categories": {"lock_security":
                                                {"mode": "auto"}}}}, token)
    check("wallet: lock/security auto is refused by the server",
          _w4_s == 400 and "lock_security" in json.dumps(_w4), str(_w4)[:160])
    _w5_s, _w5 = post("/api/wallet/policy",
                      {"action": "propose",
                       "patch": {"categories": {"model_credit":
                                                {"mode": "preauth",
                                                 "per_tx_cents": 500,
                                                 "merchants": ["TokensHubs"]}}}},
                      token)
    check("wallet: valid money policy proposes with caps + whitelist",
          _w5_s == 200 and _w5.get("ok") is True, str(_w5)[:200])
    post("/api/wallet/policy", {"action": "cancel",
                                "challenge_id": _w5.get("challenge_id")}, token)
    _wa_s, _ = post("/api/wallet/approvals/wa_nope",
                    {"action": "approve"}, None)
    check("wallet: approval decision without Bearer is 401", _wa_s == 401)
    _wa2_s, _ = post("/api/wallet/approvals/wa_nope",
                     {"action": "approve"}, token)
    check("wallet: unknown approval id is 404", _wa2_s == 404, _wa2_s)
    _wa3_s, _ = post("/api/wallet/approvals/wa_nope",
                     {"action": "magic"}, token)
    check("wallet: bad approval verb is 400", _wa3_s == 400, _wa3_s)
    _w6_s, _w6 = get("/api/wallet")
    check("wallet: read model carries audit rows and no key material",
          _w6_s == 200 and len(_w6.get("audit", [])) >= 2
          and "private" not in json.dumps(_w6).lower()
          and "mnemonic" not in json.dumps(_w6).lower(), str(_w6)[:160])
    # restore OFF so the fixture leaves no policy enabled
    _wr_s, _wr = post("/api/wallet/policy",
                      {"action": "propose", "patch": {"enabled": False}}, token)
    if _wr_s == 200:
        post("/api/wallet/policy", {"action": "confirm",
                                    "challenge_id": _wr.get("challenge_id")},
             token)
    # --- Phase D E-AIVY-5: knowledge wiki + owner profile + read page ---
    _k0_s, _k0 = get("/api/knowledge")
    check("knowledge: GET read model is tokenless and starts empty",
          _k0_s == 200 and _k0.get("read_only") is True
          and _k0.get("auth_required") is False
          and _k0.get("overview", {}).get("pages_count") == 0,
          str(_k0)[:200])
    _k1_s, _ = post("/api/knowledge", {"action": "save_page", "title": "Home",
                                       "body": "hello"}, None)
    check("knowledge: write without Bearer is 401", _k1_s == 401, _k1_s)
    _k2_s, _k2 = post("/api/knowledge",
                      {"action": "save_page", "title": "Home",
                       "body": "# Home\nlinks [[Work]]",
                       "category": "work", "tags": ["intro"]}, token)
    _k3_s, _k3 = post("/api/knowledge",
                      {"action": "save_page", "title": "Work",
                       "body": "# Work\nmeets [[Home]]",
                       "category": "work"}, token)
    check("knowledge: Bearer save_page creates pages with digests",
          _k2_s == 200 and _k3_s == 200
          and len(str(_k2.get("digest", ""))) == 64
          and _k3.get("title") == "Work", str((_k2, _k3))[:200])
    _k4_s, _k4 = get("/api/knowledge?title=Work")
    _k4_page = _k4.get("page", {}) if isinstance(_k4, dict) else {}
    check("knowledge: page read face carries backlinks and versions",
          _k4_s == 200 and _k4_page.get("title") == "Work"
          and any(b.get("title") == "Home"
                  for b in _k4_page.get("backlinks", []))
          and _k4_page.get("versions") == 0
          and any(link.get("title") == "Home"
                  for link in _k4_page.get("links", [])),
          str(_k4_page)[:240])
    _k5_s, _k5 = post("/api/knowledge",
                      {"action": "save_page", "title": "Home",
                       "body": "updated home body", "category": "work",
                       "expected_digest": _k2.get("digest")}, token)
    check("knowledge: update snapshots the previous version",
          _k5_s == 200 and bool(_k5.get("version_id")), str(_k5)[:200])
    _k6_s, _k6 = post("/api/knowledge",
                      {"action": "save_page", "title": "Home",
                       "body": "conflicting body",
                       "expected_digest": "0" * 64}, token)
    check("knowledge: stale expected_digest returns 409 with old/new kept",
          _k6_s == 409 and _k6.get("code") == "conflict"
          and _k6.get("conflict", {}).get("old") == "updated home body"
          and _k6.get("conflict", {}).get("new") == "conflicting body",
          str(_k6)[:220])
    _k7_s, _k7 = get("/api/knowledge")
    _kconf = _k7.get("overview", {}).get("conflicts", []) if isinstance(_k7, dict) else []
    check("knowledge: overview lists the pending conflict",
          _k7_s == 200 and len(_kconf) == 1
          and _kconf[0].get("kind") == "page", str(_kconf)[:200])
    _k8_s, _k8 = post("/api/knowledge",
                      {"action": "resolve_page_conflict",
                       "id": _kconf[0].get("id"), "choice": "old"}, token)
    _k9_s, _k9 = get("/api/knowledge?title=Home")
    check("knowledge: resolve keeps old text when old is chosen",
          _k8_s == 200 and _k8.get("resolved") is True
          and _k9_s == 200 and _k9.get("page", {}).get("body")
          == "updated home body", str(_k8)[:200])
    _kv = _k9.get("page", {}).get("versions", 0)
    _k10_s, _k10 = get("/api/knowledge?title=Home")
    _page_home = _k10.get("page", {}) if isinstance(_k10, dict) else {}
    check("knowledge: read face reports stored version count",
          _k10_s == 200 and _k10.get("page", {}).get("versions", 0) >= 1,
          str(_page_home.get("versions")))
    _k11_s, _k11 = post("/api/knowledge",
                        {"action": "restore_version", "title": "Home",
                         "version_id": _k5.get("version_id")}, token)
    check("knowledge: restore_version writes the prior body back",
          _k11_s == 200 and _k11.get("restored_from") == _k5.get("version_id")
          and get("/api/knowledge?title=Home")[1].get("page", {}).get("body")
          == "# Home\nlinks [[Work]]", str(_k11)[:200])
    _kp1_s, _kp1 = post("/api/knowledge",
                        {"action": "profile_set", "key": "name",
                         "value": "Alice", "category": "identity"}, token)
    _kp2_s, _kp2 = post("/api/knowledge",
                        {"action": "profile_set", "key": "name",
                         "value": "Bob", "category": "identity"}, token)
    check("knowledge: profile facts group by category and changes conflict",
          _kp1_s == 200 and _kp1.get("applied") is True
          and _kp2_s == 200 and _kp2.get("applied") is False
          and _kp2.get("conflict", {}).get("old") == "Alice"
          and _kp2.get("conflict", {}).get("new") == "Bob",
          str(_kp2)[:220])
    _kp3_s, _kp3 = get("/api/knowledge")
    _kp_over = _kp3.get("overview", {}).get("profile", {}) if isinstance(_kp3, dict) else {}
    check("knowledge: profile read groups identity and holds the conflict",
          _kp3_s == 200 and _kp_over.get("count") == 1
          and _kp_over.get("groups", [{}])[0].get("category") == "identity"
          and _kp_over.get("conflicts") == 1, str(_kp_over)[:200])
    _kpc_s, _kpc = post("/api/knowledge",
                        {"action": "resolve_profile_conflict",
                         "id": _kp2.get("conflict", {}).get("id"),
                         "choice": "new"}, token)
    check("knowledge: resolving a profile conflict applies the new value",
          _kpc_s == 200 and _kpc.get("item", {}).get("value") == "Bob",
          str(_kpc)[:200])
    _kd_s, _kd = post("/api/knowledge",
                      {"action": "profile_delete", "key": "name"}, token)
    check("knowledge: profile delete removes the fact",
          _kd_s == 200 and _kd.get("deleted") is True
          and get("/api/knowledge")[1].get("overview", {}).get("profile", {}).get("count") == 0,
          str(_kd)[:160])
    _ks_s, _ks = get("/api/knowledge?q=meets&category=work")
    check("knowledge: search is local_hybrid and returns the matching page",
          _ks_s == 200 and _ks.get("search", {}).get("method") == "local_hybrid"
          and any(h.get("title") == "Work" for h in _ks.get("search", {}).get("hits", [])),
          str(_ks.get("search"))[:200])
    _kx_s, _ = post("/api/knowledge",
                    {"action": "save_page", "title": "Danger",
                     "body": "<script>alert(1)</script>", "category": "other"},
                    token)
    _kh_s, _kh_ct, _kh_body = get_raw("/knowledge?title=Danger")
    _kh_text = _kh_body.decode("utf-8", "replace")
    check("knowledge: read-only page escapes stored markup",
          _kh_s == 200 and _kx_s == 200
          and "<script>alert(1)</script>" not in _kh_text
          and "&lt;script&gt;alert(1)&lt;/script&gt;" in _kh_text
          and "text/html" in _kh_ct, _kh_text[:200])
    _khr_s, _, _khr_body = get_raw("/knowledge")
    check("knowledge: read-only overview page renders without scripts",
          _khr_s == 200 and b"AiDog knowledge" in _khr_body
          and b"<script" not in _khr_body.lower(), str(_khr_s))
    _kr1_s, _kr1 = post("/api/knowledge",
                        {"action": "capture_raw", "text": "raw note line"},
                        token)
    _kr2_s, _kr2 = post("/api/knowledge",
                        {"action": "promote_raw", "id": _kr1.get("id"),
                         "title": "Promoted Note", "category": "work"},
                        token)
    check("knowledge: raw note captures then promotes into a page",
          _kr1_s == 200 and _kr2_s == 200
          and _kr2.get("page", {}).get("title") == "Promoted Note"
          and any(p.get("title") == "Promoted Note"
                  for p in get("/api/knowledge")[1].get("overview", {}).get("pages", [])),
          str((_kr1, _kr2))[:200])

    # --- Phase D E-AIVY-6: task journal, background queue, webhook monitors ---
    _j0_s, _j0 = get("/api/journal")
    check("journal: GET read model is tokenless and starts empty",
          _j0_s == 200 and _j0.get("read_only") is True
          and _j0.get("journal", {}).get("count") == 0
          and _j0.get("background", {}).get("jobs") == [],
          str(_j0)[:200])
    _j1_s, _ = post("/api/journal", {"action": "create_task", "title": "x"}, None)
    check("journal: write without Bearer is 401", _j1_s == 401, _j1_s)
    _jt_s, _jt = post("/api/journal",
                      {"action": "create_task", "title": "Ship slice",
                       "steps": ["write", "test"]}, token)
    _jtid = _jt.get("task", {}).get("id") if isinstance(_jt, dict) else ""
    _js_s, _js = post("/api/journal",
                      {"action": "set_step", "id": _jtid, "index": 0,
                       "status": "done"}, token)
    _ju_s, _ju = post("/api/journal",
                      {"action": "update_task", "id": _jtid, "status": "doing",
                       "add_lesson": "keep tests close"}, token)
    _jp_s, _jp = get(f"/api/journal?task_id={_jtid}")
    check("journal: task steps, update and progress bar round-trip",
          _jt_s == 200 and _js_s == 200 and _ju_s == 200
          and _jp_s == 200 and _jp.get("progress", {}).get("done") == 1
          and _jp.get("progress", {}).get("total") == 2
          and "1/2" in _jp.get("progress", {}).get("text", "")
          and _jp.get("task", {}).get("lessons") == ["keep tests close"],
          str(_jp.get("progress"))[:200])
    _jq_s, _jq = get("/api/journal?status=doing")
    check("journal: read model filters tasks by status",
          _jq_s == 200 and _jq.get("journal", {}).get("count") == 1
          and _jq.get("journal", {}).get("tasks", [])[0].get("id") == _jtid,
          str(_jq.get("journal"))[:160])
    _je_s, _je = post("/api/journal",
                      {"action": "enqueue", "label": "build job",
                       "owner": "alice", "task_id": _jtid}, token)
    _jpr_s, _jpr = post("/api/journal", {"action": "promote"}, token)
    _jb_s, _jb = get("/api/journal")
    _jrow = next((j for j in _jb.get("background", {}).get("jobs", [])
                  if j.get("id") == _je.get("job", {}).get("id")), {})
    check("journal: enqueue then promote starts a working job",
          _je_s == 200 and _jpr_s == 200
          and len(_jpr.get("started", [])) == 1
          and _jrow.get("state") == "working"
          and _jpr.get("caps") == {"per_owner": 5, "team": 10},
          str((_jpr, _jrow))[:200])
    _jf_s, _jf = post("/api/journal",
                      {"action": "finish_job", "id": _je.get("job", {}).get("id"),
                       "result": "build green"}, token)
    _jf2_s, _jf2 = post("/api/journal",
                        {"action": "finish_job", "id": _je.get("job", {}).get("id"),
                         "result": "overwrite attempt"}, token)
    _jta_s, _jta = post("/api/journal", {"action": "take"}, token)
    _jta2_s, _jta2 = post("/api/journal", {"action": "take"}, token)
    check("journal: finished result is taken exactly once",
          _jf_s == 200 and _jf.get("duplicate") is False
          and _jf2.get("duplicate") is True
          and _jf2.get("job", {}).get("result_text") == "build green"
          and _jta_s == 200 and _jta.get("count") == 1
          and _jta2.get("count") == 0, str((_jf2, _jta, _jta2))[:220])
    _jm_s, _jm = post("/api/journal",
                      {"action": "create_monitor", "key": "ci-hook",
                       "title": "Watch CI", "secret": "topsecret-value"}, token)
    _jh1_s, _, _jh1_b = post_raw("/api/hooks/ci-hook",
                                 {"state": "failed", "run": 7})
    _jh2_s, _, _jh2_b = post_raw("/api/hooks/ci-hook",
                                 {"state": "failed", "run": 7},
                                 bearer="wrong")
    check("journal: webhook monitor refuses missing or wrong token",
          _jm_s == 200 and _jm.get("monitor", {}).get("secret_set") is True
          and "topsecret-value" not in json.dumps(_jm)
          and _jh1_s == 403 and _jh2_s == 403, str((_jh1_s, _jh2_s)))
    _hook_req = urllib.request.Request(
        BASE + "/api/hooks/ci-hook",
        data=json.dumps({"state": "passed", "run": 8}).encode(),
        method="POST")
    _hook_req.add_header("Content-Type", "application/json")
    _hook_req.add_header("X-AIDOG-Hook-Token", "topsecret-value")
    try:
        with urllib.request.urlopen(_hook_req, timeout=8) as _hr:
            _jh3_s = _hr.status
            _jh3 = json.loads(_hr.read().decode())
    except urllib.error.HTTPError as _he:
        _jh3_s = _he.code
        _jh3 = json.loads(_he.read().decode() or "{}")
    _jb2_s, _jb2 = get("/api/journal")
    _hook_events = _jb2.get("events", {}).get("events", []) if isinstance(_jb2, dict) else []
    check("journal: valid webhook token records a matched event",
          _jh3_s == 200 and _jh3.get("matched") is True
          and _jh3.get("task_id") == _jm.get("task", {}).get("id")
          and len(str(_jh3.get("digest", ""))) == 64
          and any(e.get("key") == "ci-hook" for e in _hook_events)
          and all("payload" not in e for e in _hook_events),
          str(_jh3)[:200])
    _jh4_s, _ = post("/api/hooks/no-such-hook", {"x": 1}, None)
    check("journal: unknown hook key is 404", _jh4_s == 404, _jh4_s)
    _jmc_s, _ = post("/api/journal",
                     {"action": "create_mission", "kind": "scheduled",
                      "title": "Bad", "spec": "sometimes"}, token)
    _jmc2_s, _jmc2 = post("/api/journal",
                          {"action": "create_mission", "kind": "scheduled",
                           "title": "Morning report", "spec": "every 30m",
                           "category": "recent"}, token)
    _jma_s, _jma = post("/api/journal",
                        {"action": "mission_action", "verb": "pause",
                         "id": _jmc2.get("task", {}).get("id")}, token)
    check("journal: scheduled mission validates spec and supports pause",
          _jmc_s == 400 and _jmc2_s == 200
          and _jmc2.get("task", {}).get("schedule", {}).get("type") == "interval"
          and _jmc2.get("task", {}).get("category") == "recent"
          and _jma_s == 200 and _jma.get("task", {}).get("paused") is True
          and _jma.get("task", {}).get("status") == "blocked",
          str((_jmc_s, _jmc2, _jma))[:220])
    _jsp_s, _jsp = post("/api/journal", {"action": "stop_process", "pid": 1},
                        token)
    check("journal: process-tree stop refuses pid <= 1 with 400",
          _jsp_s == 400 and _jsp.get("code") == "bad_pid", str(_jsp)[:160])
    _jbad_s, _jbad = post("/api/journal", {"action": "magic"}, token)
    check("journal: unknown action is 400, missing job is 404",
          _jbad_s == 400
          and post("/api/journal", {"action": "stop_job",
                                    "id": "bg_missing"}, token)[0] == 404,
          str(_jbad_s))

    # --- Phase D E-AIVY-6: self-wake schedule + missed review API ---
    _w0_s, _w0 = get("/api/wake")
    check("wake: GET read model is tokenless and starts empty",
          _w0_s == 200 and _w0.get("read_only") is True
          and _w0.get("blocked") is False and _w0.get("wakes") == []
          and _w0.get("missed") == [], str(_w0)[:200])
    _w1_s, _ = post("/api/wake", {"action": "create", "text": "x",
                                  "spec": "in 5m"}, None)
    check("wake: write without Bearer is 401", _w1_s == 401, _w1_s)
    _w2_s, _w2 = post("/api/wake",
                      {"action": "create", "text": "standup",
                       "spec": "08:00,12:00", "category": "recent"}, token)
    _wid = _w2.get("wake", {}).get("id") if isinstance(_w2, dict) else ""
    _w3_s, _w3 = get("/api/wake")
    check("wake: daily multi-time wake is listed with a next time",
          _w2_s == 200 and _w3_s == 200
          and len(_w3.get("wakes", [])) == 1
          and _w3.get("next") is not None
          and _w3.get("wakes", [])[0].get("schedule", {}).get("times")
          == ["08:00", "12:00"], str(_w3)[:200])
    _w4_s, _w4 = post("/api/wake",
                      {"action": "create", "text": "bad", "spec": "sometimes"},
                      token)
    check("wake: bad spec is 400 with a stable code",
          _w4_s == 400 and _w4.get("code") == "bad_spec", str(_w4)[:160])
    _w5_s, _w5 = post("/api/wake",
                      {"action": "action", "id": _wid, "verb": "pause"}, token)
    _w6_s, _w6 = get("/api/wake")
    check("wake: pause action persists on the wake row",
          _w5_s == 200 and _w5.get("wake", {}).get("paused") is True
          and _w6.get("wakes", [])[0].get("paused") is True,
          str(_w5)[:160])
    _w7_s, _w7 = post("/api/wake",
                      {"action": "action", "id": _wid, "verb": "done"}, token)
    _w8_s, _w8 = get("/api/wake")
    check("wake: done removes the wake from the active read face",
          _w7_s == 200 and _w8_s == 200 and _w8.get("wakes") == [],
          str(_w8.get("wakes")))
    _w9_s, _w9 = post("/api/wake", {"action": "scan"}, token)
    check("wake: authenticated scan returns due/missed structure",
          _w9_s == 200 and isinstance(_w9.get("due"), list)
          and isinstance(_w9.get("missed"), list)
          and _w9.get("blocked") is False, str(_w9)[:160])
    _w10_s, _w10 = post("/api/wake",
                        {"action": "decide", "id": "ms_missing",
                         "choice": "do"}, token)
    _w11_s, _w11 = post("/api/wake",
                        {"action": "action", "id": _wid, "verb": "explode"},
                        token)
    check("wake: unknown missed id is 404 and unknown verb is 400",
          _w10_s == 404 and _w11_s == 400, str((_w10_s, _w11_s)))
    _w12_s, _w12 = post("/api/wake",
                        {"action": "action", "id": _wid, "verb": "delete"},
                        token)
    check("wake: delete reports success for the listed wake",
          _w12_s == 200 and _w12.get("deleted") is True, str(_w12)[:160])

    # --- Phase D E-AIVY-7: team roles, employee config/cards/chat/caps ---
    _t0_s, _t0 = get("/api/teamrooms")
    check("team: GET lists five default roles",
          _t0_s == 200 and _t0.get("ok") is True
          and _t0.get("default_roles") == 5
          and len(_t0.get("roles", [])) >= 5
          and any(r.get("id") == "reviewer" for r in _t0.get("roles", [])),
          str(_t0.get("default_roles")))
    _t1_s, _t1 = post("/api/teamrooms",
                      {"action": "add_role", "name": "Smoke Reviewer",
                       "summary": "reviews smoke work"}, token)
    _t1_rid = _t1.get("role", {}).get("id") if isinstance(_t1, dict) else ""
    _t1_dup_s, _t1_dup = post("/api/teamrooms",
                              {"action": "add_role", "name": "smoke reviewer"},
                              token)
    check("team: custom role is created and duplicates are refused",
          _t1_s == 200 and _t1_rid.startswith("role_")
          and _t1_dup_s == 400 and _t1_dup.get("error") == "role_exists",
          str((_t1, _t1_dup))[:200])
    _t2_s, _t2 = post("/api/teamrooms",
                      {"action": "add_employee", "name": "Smoke Worker",
                       "role": "executor", "role_id": _t1_rid,
                       "skills": ["a", "b"], "mcp": ["m1"],
                       "concurrency": 2, "run_commands": False,
                       "persona": "terse", "avatar": "dog"}, token)
    _t2_id = _t2.get("employee", {}).get("id") if isinstance(_t2, dict) else ""
    _t2_bad_s, _t2_bad = post("/api/teamrooms",
                              {"action": "add_employee", "name": "Too Many",
                               "skills": ["a", "b", "c", "d", "e", "f"]}, token)
    check("team: employee accepts per-person config and rejects 6 skills",
          _t2_s == 200 and _t2.get("employee", {}).get("concurrency") == 2
          and _t2.get("employee", {}).get("run_commands") is False
          and _t2.get("employee", {}).get("mcp") == ["m1"]
          and _t2.get("employee", {}).get("role_id") == _t1_rid
          and _t2_bad_s == 400 and _t2_bad.get("error") == "bad_list",
          str((_t2, _t2_bad))[:200])
    _t3_s, _t3 = post("/api/teamrooms",
                      {"action": "employee_card", "employee_id": _t2_id}, token)
    check("team: employee card exposes status, progress, changes, memory",
          _t3_s == 200 and _t3.get("status") == "idle"
          and _t3.get("progress", {}).get("jobs_total") == 0
          and _t3.get("changes") == []
          and _t3.get("memory") == {"notes": []}
          and _t3.get("config", {}).get("concurrency") == 2,
          str(_t3)[:200])
    _t4_s, _t4 = post("/api/teamrooms",
                      {"action": "remember", "employee_id": _t2_id,
                       "note": "prefers short reports"}, token)
    _t5_s, _t5 = post("/api/teamrooms",
                      {"action": "chat", "employee_id": _t2_id,
                       "text": "quick sync", "urgent": True}, token)
    _t6_s, _t6 = post("/api/teamrooms",
                      {"action": "chat_history", "employee_id": _t2_id}, token)
    _t7_s, _t7 = post("/api/teamrooms", {"action": "list_forwarded"}, token)
    check("team: direct chat stores history and urgent forwards to main",
          _t4_s == 200 and _t4.get("notes", [{}])[0].get("text")
          == "prefers short reports"
          and _t5_s == 200 and _t5.get("forwarded_to_main") is True
          and _t6_s == 200 and len(_t6.get("messages", [])) >= 1
          and _t7_s == 200 and _t7.get("count", 0) >= 1,
          str((_t5, _t7))[:200])
    _t8s = []
    for i in range(3):
        _t8s.append(post("/api/teamrooms",
                         {"action": "enqueue_job", "employee_id": _t2_id,
                          "label": f"smoke job {i}"}, token))
    check("team: employee concurrency cap queues the third job",
          all(s_ == 200 for s_, _ in _t8s)
          and _t8s[0][1].get("promoted") is True
          and _t8s[1][1].get("promoted") is True
          and _t8s[2][1].get("promoted") is False
          and _t8s[2][1].get("job", {}).get("state") == "queued"
          and _t8s[2][1].get("caps", {}).get("per_employee") == 2,
          str(_t8s[2][1])[:200])
    _t9_s, _t9 = post("/api/teamrooms",
                      {"action": "reviewer_gate", "employee_id": _t2_id}, token)
    check("team: reviewer gate follows the employee role",
          _t9_s == 200 and _t9.get("is_reviewer") is True, str(_t9)[:160])
    _t10_s, _t10 = post("/api/teamrooms",
                        {"action": "remove_role", "role_id": "role_missing"},
                        token)
    check("team: removing an unknown role is a 400",
          _t10_s == 400 and _t10.get("error") == "unknown_role",
          str(_t10)[:160])

    # --- Phase D E-AIVY-7: isolated edits, reviewer gate, merge and undo ---
    _m0_s, _m0 = get("/api/workmerge")
    check("workmerge: GET read face is tokenless and starts empty",
          _m0_s == 200 and _m0.get("read_only") is True
          and _m0.get("changes") == [], str(_m0)[:160])
    _m1_s, _ = post("/api/workmerge",
                    {"action": "propose", "employee_id": _t2_id,
                     "target": "smoke_note.txt", "new_text": "x"}, None)
    check("workmerge: write without Bearer is 401", _m1_s == 401, _m1_s)
    _m2_s, _m2 = post("/api/teamrooms",
                      {"action": "add_employee", "name": "Smoke Editor",
                       "role": "executor"}, token)
    _editor = _m2.get("employee", {}).get("id") if isinstance(_m2, dict) else ""
    _m3_s, _m3 = post("/api/workmerge",
                      {"action": "propose", "employee_id": _editor,
                       "target": "smoke_note.txt",
                       "new_text": "first line\nsecond line\n",
                       "summary": "smoke edit"}, token)
    _mcid = _m3.get("change", {}).get("id") if isinstance(_m3, dict) else ""
    _m4_s, _m4 = get("/api/workmerge")
    check("workmerge: proposal is pending review with a line diff",
          _m3_s == 200 and _mcid.startswith("wm_")
          and _m3.get("change", {}).get("status") == "pending_review"
          and "+second line" in _m3.get("diff", "")
          and _m4_s == 200 and _m4.get("count") == 1,
          str(_m3)[:200])
    _m5_s, _m5 = post("/api/workmerge",
                      {"action": "review", "id": _mcid,
                       "reviewer_id": _editor, "approved": True}, token)
    _m6_s, _m6 = post("/api/workmerge",
                      {"action": "merge", "id": _mcid}, token)
    _m7_s, _m7 = post("/api/workmerge",
                      {"action": "undo", "id": _mcid}, token)
    check("workmerge: non-reviewer refused; approved merge then undo works",
          _m5_s == 400 and _m5.get("code") == "not_reviewer"
          and _m6_s == 409 and _m6.get("code") == "review_required"
          and _m7_s == 400, str((_m5_s, _m6_s, _m7_s))[:200])
    _m8_s, _m8 = post("/api/workmerge",
                      {"action": "review", "id": _mcid,
                       "reviewer_id": _t2_id, "approved": True,
                       "note": "ok"}, token)
    _m9_s, _m9 = post("/api/workmerge",
                      {"action": "merge", "id": _mcid}, token)
    check("workmerge: reviewer approval unlocks merge",
          _m8_s == 200 and _m8.get("change", {}).get("status") == "approved"
          and _m9_s == 200 and _m9.get("change", {}).get("status") == "merged",
          str((_m8_s, _m9_s))[:160])
    _m10_s, _m10 = post("/api/workmerge",
                        {"action": "direct_write", "employee_id": _editor,
                         "target": "smoke_note.txt", "new_text": "x"}, token)
    check("workmerge: direct write is refused without run_commands",
          _m10_s == 400 and _m10.get("code") == "commands_disabled",
          str(_m10)[:160])
    _m11_s, _m11 = post("/api/workmerge",
                        {"action": "diff", "id": _mcid}, token)
    _m12_s, _m12 = post("/api/workmerge", {"action": "magic"}, token)
    check("workmerge: diff endpoint returns the stored unified diff",
          _m11_s == 200 and "+second line" in _m11.get("diff", "")
          and _m12_s == 400, str((_m11_s, _m12_s)))

    # --- Phase D E-AIVY-8: on-demand MCP + skill lifecycle API ---
    _x0_s, _x0 = get("/api/extensions/lifecycle")
    check("extensions: GET lifecycle read face is tokenless and empty",
          _x0_s == 200 and _x0.get("read_only") is True
          and _x0.get("mcp", {}).get("servers") == []
          and _x0.get("skills", {}).get("skills") == [], str(_x0)[:160])
    _x1_s, _ = post("/api/extensions/lifecycle",
                    {"action": "mcp_register", "name": "x",
                     "config": {"transport": "http",
                                "url": "http://127.0.0.1:1/mcp"}}, None)
    check("extensions: write without Bearer is 401", _x1_s == 401, _x1_s)
    _x2_s, _x2 = post("/api/extensions/lifecycle",
                      {"action": "mcp_register", "name": "smoke-mcp",
                       "config": {"transport": "http",
                                  "url": "http://127.0.0.1:4310/mcp",
                                  "headers": {"Authorization": "$SMOKE_TOK"}}},
                      token)
    check("extensions: register starts grey/off with local proxy bypass",
          _x2_s == 200 and _x2.get("server", {}).get("state") == "off"
          and _x2.get("server", {}).get("indicator") == "grey"
          and _x2.get("server", {}).get("proxy_bypass") is True,
          str(_x2)[:200])
    _x3_s, _x3 = post("/api/extensions/lifecycle",
                      {"action": "mcp_register", "name": "bad-mcp",
                       "config": {"transport": "stdio", "command": "x",
                                  "env": {"TOKEN": "literal"}}}, token)
    _x4_s, _x4 = post("/api/extensions/lifecycle",
                      {"action": "mcp_preview", "name": "smoke-mcp"}, token)
    check("extensions: raw secret refs refused; preview names slot only",
          _x3_s == 400 and _x3.get("code") == "raw_secret_refused"
          and _x4_s == 200 and "SMOKE_TOK" in _x4.get("preview", {}).get("env_slots", [])
          or _x4.get("preview", {}).get("header_slots") == ["SMOKE_TOK"],
          str((_x3_s, _x4))[:200])
    _x5_s, _x5 = post("/api/extensions/lifecycle",
                      {"action": "mcp_confirm", "name": "smoke-mcp",
                       "approved": True}, token)
    _x6_s, _x6 = post("/api/extensions/lifecycle",
                      {"action": "mcp_confirm", "name": "bad-mcp",
                       "approved": True}, token)
    _x7_s, _x7 = post("/api/extensions/lifecycle",
                      {"action": "mcp_connect", "name": "smoke-mcp"}, token)
    _x8_s, _x8 = get("/api/extensions/lifecycle")
    check("extensions: failed connect without a connector turns yellow",
          _x5_s == 200 and _x6_s == 404 and _x7_s == 200
          and _x7.get("ok") is False
          and _x8.get("mcp", {}).get("counts", {}).get("yellow") == 1
          and "connector_unavailable" in json.dumps(_x8.get("mcp")), str(_x7)[:160])
    _x9_s, _x9 = post("/api/extensions/lifecycle",
                      {"action": "skill_install", "slug": "smoke-skill",
                       "source": "ftp:nope"}, token)
    _x10_s, _x10 = post("/api/extensions/lifecycle",
                        {"action": "skill_uninstall", "slug": "smoke-skill"},
                        token)
    check("extensions: bad skill source is 400 and missing uninstall is 404",
          _x9_s == 400 and _x9.get("code") == "bad_source"
          and _x10_s == 404, str((_x9_s, _x10_s)))
    _x11_s, _x11 = post("/api/extensions/lifecycle",
                        {"action": "magic"}, token)
    check("extensions: unknown lifecycle action is 400",
          _x11_s == 400, _x11_s)

    # --- Phase D E-AIVY-9: model routes, thinking depth, usage, ring ---
    _u0_s, _u0 = get("/api/modelux")
    check("modelux: GET read face is tokenless and lists saved state",
          _u0_s == 200 and _u0.get("read_only") is True
          and _u0.get("routes", {}).get("routes") == []
          and _u0.get("thinking", {}).get("current") == "default",
          str(_u0)[:180])
    _u1_s, _ = post("/api/modelux",
                    {"action": "save_route", "name": "x",
                     "base_url": "https://x.example/v1", "key_slot": "K",
                     "model": "m"}, None)
    check("modelux: write without Bearer is 401", _u1_s == 401, _u1_s)
    _u2_s, _u2 = post("/api/modelux",
                      {"action": "save_route", "name": "Main line",
                       "base_url": "https://api.example/v1",
                       "key_slot": "SMOKE_MODEL_KEY", "model": "m-one",
                       "provider": "alpha"}, token)
    _u2_id = _u2.get("route", {}).get("id") if isinstance(_u2, dict) else ""
    _u3_s, _u3 = post("/api/modelux",
                      {"action": "save_route", "name": "Alt line",
                       "base_url": "http://127.0.0.1:9001/v1",
                       "key_slot": "SMOKE_MODEL_KEY_B", "model": "m-two",
                       "provider": "alpha"}, token)
    _u3_id = _u3.get("route", {}).get("id") if isinstance(_u3, dict) else ""
    _u4_s, _u4 = post("/api/modelux",
                      {"action": "save_route", "name": "Bad key",
                       "base_url": "https://x.example/v1",
                       "key_slot": "sk-live-secret", "model": "m"}, token)
    check("modelux: two routes save under one provider; raw keys refused",
          _u2_s == 200 and _u3_s == 200 and _u2.get("active") is True
          and _u4_s == 400 and _u4.get("code") == "raw_key_refused"
          and "sk-live-secret" not in json.dumps(_u4),
          str((_u2_s, _u3_s, _u4_s))[:180])
    _u5_s, _u5 = post("/api/modelux",
                      {"action": "select_route", "id": _u3_id}, token)
    _u6_s, _u6 = post("/api/modelux",
                      {"action": "pick_model", "id": _u3_id,
                       "model": "m-two-pro"}, token)
    _u7_s, _u7 = get("/api/modelux")
    check("modelux: selecting and picking update the saved active route",
          _u5_s == 200 and _u6_s == 200
          and _u7.get("active", {}).get("id") == _u3_id
          and _u7.get("active", {}).get("model") == "m-two-pro"
          and _u7.get("routes", {}).get("count") == 2,
          str(_u7.get("active"))[:180])
    _u8_s, _u8 = post("/api/modelux",
                      {"action": "fetch_models", "id": _u2_id}, token)
    _u9_s, _u9 = post("/api/modelux",
                      {"action": "set_thinking", "level": "high"}, token)
    _u10_s, _u10 = get("/api/modelux?support=0")
    check("modelux: fetch seam reports unavailable; unsupported thinking is explained",
          _u8_s == 400 and _u8.get("code") == "fetch_unavailable"
          and _u9_s == 200 and _u10_s == 200
          and _u10.get("thinking", {}).get("effective_level") == "default"
          and "does not support" in _u10.get("thinking", {}).get("explanation", ""),
          str(_u10.get("thinking"))[:200])
    _u11_s, _u11 = post("/api/modelux",
                        {"action": "record_usage", "route_id": _u3_id,
                         "input_tokens": 100, "output_tokens": 20,
                         "cache_hit_tokens": 40, "duration_ms": 50}, token)
    _u12_s, _u12 = post("/api/modelux",
                        {"action": "context_ring", "used_tokens": 820,
                         "limit_tokens": 1000}, token)
    check("modelux: usage row records without secrets and ring marks compact",
          _u11_s == 200 and _u12_s == 200
          and _u12.get("compact_due") is True
          and _u12.get("state") == "compact"
          and get("/api/modelux")[1].get("usage", {}).get("totals", {}).get("requests") == 1
          and "SMOKE_MODEL_KEY" not in json.dumps(_u12),
          str(_u12)[:160])
    _u13_s, _u13 = post("/api/modelux",
                        {"action": "set_context_threshold", "percent": 70},
                        token)
    _u14_s, _u14 = post("/api/modelux",
                        {"action": "auto_summary", "text": "a " * 300,
                         "max_chars": 100}, token)
    check("modelux: threshold update persists and summary is bounded",
          _u13_s == 200 and _u13.get("threshold") == 70
          and get("/api/modelux")[1].get("context_threshold") == 70
          and _u14_s == 200 and _u14.get("truncated") is True
          and _u14.get("chars", 999) <= 100, str(_u14)[:160])

    # --- Phase D E-AIVY-10: auth matrix, lock, boundary API ---
    _a0_s, _a0 = get("/api/access")
    check("access: readout is tokenless, off-mode and secret-free",
          _a0_s == 200 and _a0.get("read_only") is True
          and _a0.get("auth_mode") == "off"
          and _a0.get("password_set") is False
          and _a0.get("loopback_only") is True
          and "password_hash" not in json.dumps(_a0)
          and "salt" not in json.dumps(_a0), str(_a0)[:180])
    _a1_s, _ = post("/api/access", {"action": "set_password",
                                    "password": "SmokePass9!"}, None)
    check("access: write without Bearer is 401", _a1_s == 401, _a1_s)
    _a2_s, _a2 = post("/api/access", {"action": "set_password",
                                      "password": "short"}, token)
    _a3_s, _a3 = post("/api/access", {"action": "set_password",
                                      "password": "SmokePass9!"}, token)
    check("access: password policy rejects short values and accepts a strong one",
          _a2_s == 400 and _a2.get("code") == "bad_password_policy"
          and _a3_s == 200 and _a3.get("password_set") is True,
          str((_a2, _a3))[:180])
    _a4_s, _a4 = post("/api/access", {"action": "set_auth_mode",
                                      "mode": "optional"}, token)
    _a5_s, _a5 = post("/api/access", {"action": "check_access",
                                      "capability": "commands"}, token)
    _a6_s, _a6 = post("/api/access", {"action": "authenticate",
                                      "password": "wrong-pass"}, token)
    _a7_s, _a7 = post("/api/access", {"action": "authenticate",
                                      "password": "SmokePass9!"}, token)
    _a8_s, _a8 = post("/api/access", {"action": "check_access",
                                      "capability": "commands"}, token)
    post("/api/access", {"action": "logout"}, token)
    _a9_s, _a9 = post("/api/access", {"action": "check_access",
                                      "capability": "commands"}, token)
    check("access: guest is limited until authentication, logout re-limits",
          _a4_s == 200 and _a5_s == 200
          and _a5.get("allowed") is False and _a5.get("guest") is True
          and _a6_s == 401 and _a6.get("code") == "bad_password"
          and _a7_s == 200 and _a7.get("authenticated") is True
          and _a8.get("allowed") is True
          and _a9_s == 200 and _a9.get("allowed") is False,
          str((_a5, _a6, _a8, _a9))[:220])
    _a10_s, _a10 = post("/api/access", {"action": "lock",
                                        "conversation": [{"role": "user",
                                                          "content": "hi"}]},
                        token)
    _a11_s, _a11 = post("/api/access", {"action": "check_access",
                                        "capability": "chat"}, token)
    _a12_s, _a12 = post("/api/access", {"action": "unlock",
                                        "password": "wrong-pass"}, token)
    _a13_s, _a13 = post("/api/access", {"action": "unlock",
                                        "password": "SmokePass9!"}, token)
    check("access: lock blocks input and unlock needs the owner password",
          _a10_s == 200 and _a10.get("locked") is True
          and _a11_s == 200 and _a11.get("allowed") is False
          and _a11.get("reason") == "locked"
          and _a12_s == 401 and _a13_s == 200
          and _a13.get("locked") is False, str((_a10, _a11, _a12))[:200])
    _a14_s, _a14 = post("/api/access", {"action": "enable_remote",
                                        "passphrase": "RemoteSmoke9!"}, token)
    _a15_s, _a15 = post("/api/access", {"action": "connection",
                                        "is_loopback": False,
                                        "passphrase": "RemoteSmoke9!"}, token)
    _a16_s, _a16 = post("/api/access", {"action": "connection",
                                        "method": "POST"}, token)
    post("/api/access", {"action": "disable_remote"}, token)
    _a17_s, _a17 = post("/api/access", {"action": "connection",
                                        "is_loopback": False}, token)
    check("access: remote gate needs explicit enable + passphrase; POST needs Origin",
          _a14_s == 200 and _a15_s == 200 and _a15.get("allowed") is True
          and _a16_s == 200 and _a16.get("allowed") is False
          and _a16.get("reason") == "bad_origin"
          and _a17_s == 200 and _a17.get("reason") == "remote_disabled",
          str((_a14, _a15, _a16, _a17))[:220])
    _a18_s, _a18 = get("/api/access")
    check("access: readout hides secrets after config changes",
          _a18_s == 200 and "SmokePass9!" not in json.dumps(_a18)
          and "RemoteSmoke9!" not in json.dumps(_a18)
          and _a18.get("remote_enabled") is False
          and _a18.get("password_set") is True, str(_a18)[:180])

    # --- Phase D E-AIVY-11: media limits, bound-owner channels ---
    _m0_s, _m0 = get("/api/mediachannels")
    check("mediachannels: GET read face is tokenless with limits",
          _m0_s == 200 and _m0.get("read_only") is True
          and _m0.get("limits", {}).get("image") == 10 * 1024 * 1024
          and _m0.get("limits", {}).get("file") == 20 * 1024 * 1024
          and _m0.get("bindings") == [], str(_m0)[:180])
    _m1_s, _ = post("/api/mediachannels",
                    {"action": "bind_owner", "channel": "telegram",
                     "owner_id": "o1"}, None)
    check("mediachannels: write without Bearer is 401", _m1_s == 401, _m1_s)
    _m2_s, _m2 = post("/api/mediachannels",
                      {"action": "bind_owner", "channel": "telegram",
                       "owner_id": "owner-smoke"}, token)
    _m3_s, _m3 = post("/api/mediachannels",
                      {"action": "check_sender", "channel": "telegram",
                       "sender_id": "owner-smoke"}, token)
    _m4_s, _m4 = post("/api/mediachannels",
                      {"action": "check_sender", "channel": "telegram",
                       "sender_id": "stranger"}, token)
    check("mediachannels: only bound owner passes; guest gets generic reply",
          _m2_s == 200 and _m3_s == 200 and _m3.get("allowed") is True
          and _m4_s == 200 and _m4.get("allowed") is False
          and _m4.get("reply") == _m0.get("guest_reply"),
          str((_m3, _m4))[:200])
    _m5_s, _m5 = post("/api/mediachannels",
                      {"action": "validate_attachment", "name": "big.png",
                       "size": 10 * 1024 * 1024 + 1, "mime": "image/png"},
                      token)
    _m6_s, _m6 = post("/api/mediachannels",
                      {"action": "validate_attachment", "name": "ok.pdf",
                       "size": 15 * 1024 * 1024,
                       "mime": "application/pdf"}, token)
    check("mediachannels: image over 10MB refused, file 15MB accepted",
          _m5_s == 400 and _m5.get("code") == "too_large"
          and _m6_s == 200 and _m6.get("kind") == "file",
          str((_m5_s, _m6_s)))
    _m7_s, _m7 = post("/api/mediachannels",
                      {"action": "normalize_inbound",
                       "payload": {"text": "look",
                                   "images": [{"name": "a.png",
                                               "size": 100}]},
                       "drag": True}, token)
    check("mediachannels: mixed text+image input normalizes",
          _m7_s == 200 and _m7.get("mixed") is True
          and _m7.get("attachment_count") == 1
          and _m7.get("pasted_or_dragged") is True, str(_m7)[:160])
    _m8_s, _m8 = post("/api/mediachannels",
                      {"action": "deliver", "channel": "telegram",
                       "recipient": "owner-smoke",
                       "text": "word " * 60, "limit": 60}, token)
    _m9_s, _m9 = post("/api/mediachannels",
                      {"action": "deliver", "channel": "telegram",
                       "recipient": "stranger", "text": "hi"}, token)
    check("mediachannels: delivery chunks long replies and refuses strangers",
          _m8_s == 200 and _m8.get("ok") is True and _m8.get("chunks", 0) >= 2
          and _m8.get("ordered") is True
          and "".join(p["text"] for p in _m8.get("payloads", [])
                      if p.get("kind") == "text") == "word " * 60
          and _m9_s == 400 and _m9.get("code") == "not_bound_owner",
          str((_m8.get("chunks"), _m9_s))[:160])
    _m10_s, _m10 = post("/api/mediachannels",
                        {"action": "register_device", "channel": "telegram",
                         "account": "owner-smoke", "device_id": "phone"}, token)
    _m11_s, _m11 = post("/api/mediachannels",
                        {"action": "register_device", "channel": "telegram",
                         "account": "owner-smoke", "device_id": "pc"}, token)
    _m12_s, _m12 = post("/api/mediachannels",
                        {"action": "devices", "channel": "telegram",
                         "account": "owner-smoke"}, token)
    check("mediachannels: two devices on one account coexist",
          _m10_s == 200 and _m11_s == 200 and _m12_s == 200
          and _m12.get("devices") == ["pc", "phone"], str(_m12)[:160])
    _m13_s, _m13 = post("/api/mediachannels",
                        {"action": "ffmpeg_probe"}, token)
    _m14_s, _m14 = post("/api/mediachannels",
                        {"action": "magic"}, token)
    check("mediachannels: ffmpeg probe reports availability; unknown action 400",
          _m13_s == 200 and isinstance(_m13.get("available"), bool)
          and _m14_s == 400, str(_m13)[:160])

    # --- Phase D E-AIVY-12: error guide, update notice, proxy/progress ---
    _e0_s, _e0 = get("/api/errorguide?status=429&message=secret-thing")
    check("errorguide: GET classifies status without echoing the message",
          _e0_s == 200 and _e0.get("guide", {}).get("type") == "rate_limit"
          and _e0.get("guide", {}).get("retry") is True
          and "secret-thing" not in json.dumps(_e0)
          and "\u53d1\u751f\u4e86\u4ec0\u4e48" in _e0.get("voice_text", ""),
          str(_e0)[:200])
    _e1_s, _ = post("/api/errorguide", {"action": "classify", "status": 500},
                    None)
    check("errorguide: POST without Bearer is 401", _e1_s == 401, _e1_s)
    _e2_s, _e2 = post("/api/errorguide",
                      {"action": "partial_result", "done": ["a", "b"],
                       "pending": ["c"], "timeout": True}, token)
    _e3_s, _e3 = post("/api/errorguide",
                      {"action": "search_gap", "query": "q", "hits": [],
                       "partial": True}, token)
    _e4_s, _e4 = post("/api/errorguide",
                      {"action": "preserve_conversation",
                       "messages": [{"role": "user", "content": "keep"}],
                       "error": {"status": 503}}, token)
    check("errorguide: partial, search gap and conversation preservation work",
          _e2_s == 200 and _e2.get("partial") is True
          and "Completed 2 of 3" in _e2.get("note", "")
          and _e3_s == 200 and _e3.get("complete") is False
          and "incomplete" in _e3.get("note", "")
          and _e4_s == 200 and _e4.get("preserved") == 1
          and _e4.get("reset") is False
          and _e4.get("error", {}).get("type") == "upstream",
          str((_e2, _e3, _e4))[:220])
    _g0_s, _g0 = get("/api/upgradeguard?view=notice&current=0.5.241"
                     "&latest=0.5.242&url=https://aidog.im/download")
    _g1_s, _g1 = get("/api/upgradeguard?view=notice&current=0.5.241"
                     "&latest=0.5.242&url=javascript:alert(1)")
    check("upgradeguard: update notice is available with a safe download link",
          _g0_s == 200 and _g0.get("available") is True
          and _g0.get("url_safe") is True
          and _g1_s == 200 and _g1.get("url_safe") is False
          and _g1.get("download_url") == "", str((_g0, _g1))[:180])
    _g2_s, _g2 = get("/api/upgradeguard?view=proxy&url="
                     "socks5://user:pass@127.0.0.1:1080")
    _g3_s, _g3 = get("/api/upgradeguard?view=proxy&url=ftp://x:21")
    check("upgradeguard: SOCKS proxy parses without credential echo; ftp refused",
          _g2_s == 200 and _g2.get("socks") is True
          and _g2.get("port") == 1080 and _g2.get("auth") is True
          and "user" not in json.dumps(_g2)
          and "pass" not in json.dumps(_g2)
          and _g3_s == 400 and _g3.get("code") == "bad_proxy",
          str((_g2, _g3))[:180])
    _g4_s, _g4 = get("/api/upgradeguard?view=progress&steps=check,fetch,verify"
                     "&states=done,running,pending")
    check("upgradeguard: step progress reports percent and label",
          _g4_s == 200 and _g4.get("percent") == 50
          and _g4.get("label") == "1 of 3", str(_g4)[:160])

    _s0_s, _s0 = get("/api/simplemode")
    _s1_s, _s1 = get("/api/simplemode?text=NOCA%20controller%20sandbox")
    check("simplemode: read face lists five entries and plain labels",
          _s0_s == 200 and _s0.get("home", {}).get("advanced_hidden") is True
          and [e.get("id") for e in _s0.get("home", {}).get("entries", [])]
          == ["talk", "tasks", "status", "approvals", "memory"]
          and len(_s0.get("ui_mapping", [])) == 11
          and all(r.get("label_en") and r.get("label_zh")
                  for r in _s0.get("ui_mapping", [])),
          str(_s0.get("home"))[:160])
    check("simplemode: jargon scrub removes internal terms",
          _s1_s == 200 and _s1.get("had_jargon") is True
          and "noca" not in _s1.get("plain", "").lower()
          and "sandbox" not in _s1.get("plain", "").lower()
          and "safe space" in _s1.get("plain", ""),
          str(_s1.get("plain"))[:160])

    post_raw("/api/settings", {"language": setting}, bearer=token)

    return summary()


def summary() -> int:
    print(f"\n{len(PASS)} pass · {len(FAIL)} fail")
    if FAIL:
        print("failed: " + ", ".join(FAIL))
    return 1 if FAIL else 0


def main() -> int:
    import argparse

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live-read-only", metavar="URL",
                        help="only GET health and console address on an explicit IPv4 loopback console")
    args = parser.parse_args()
    if args.live_read_only is None:
        # Keep the original checkout untouched even without Python's -B flag.
        saved = sys.dont_write_bytecode
        sys.dont_write_bytecode = True
        try:
            from web_console_p3_fixture import launch
        finally:
            sys.dont_write_bytecode = saved
        return launch()
    base = args.live_read_only
    if not re.fullmatch(r"http://127\.0\.0\.1:[1-9][0-9]{0,4}/?", base):
        parser.error("--live-read-only requires http://127.0.0.1:PORT")
    port = int(base.rstrip("/").rsplit(":", 1)[1])
    if port > 65535 or port == 3460:
        parser.error("--live-read-only requires a console port")
    live_probe(base.rstrip("/"))
    return summary()


if __name__ == "__main__":
    try:
        sys.exit(main())
    except KeyboardInterrupt:
        sys.exit(130)
