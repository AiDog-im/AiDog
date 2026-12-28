#!/usr/bin/env python3
"""aidog_setup — interactive install/configuration wizard for I'm AiDog.

  aidog setup               # interactive: guide every credential slot, then
                            # (optionally) run doctor/boot at the end
  aidog setup --check       # non-interactive: report slot status, exit 0/2/1
  aidog setup --yes         # non-interactive: run deploy/install.sh (idempotent,
                            # the pre-wizard behavior — provision + boot + verify)
  aidog setup --yes --no-boot  # provision + verify only, never boot

Contract (B3, owner-approved):
  - guides each slot of secrets.env in order — WEB_TOKEN, MYCORE_TG_TOKEN,
    AIDOG_TG_ALLOWED_USERS, MODEL_API_KEY, AIDOG_GH_PAT, MYCORE_WD_CHAT —
    plus the model endpoint (web/settings.json mycore.base_url / model);
  - already-filled slots are REPORTED (name + length) and never overwritten;
  - values are read with hidden input when stdin is a TTY (echo suppressed)
    and are NEVER printed — output carries slot names and lengths only;
  - every write is read back and syntax-checked (own-line KEY=value rule for
    secrets.env, JSON re-parse for settings.json) before the wizard reports ok;
  - invalid input is retried up to 3 times with the reason (never echoing the
    value), then the slot is skipped (left empty) — pending stays fail-closed;
  - finally offers to run deploy/install.sh (doctor + boot + verify) unless
    --no-boot; exit codes follow install.sh: 0 ready / 2 pending / 1 error;
  - feature region (car I, owner #16): the interactive wizard asks ONE
    explicit region question after settings.json exists (ENTER = keep the
    current value, default global; NEVER detected — no locale/geo probing)
    and writes web/settings.json region.code; --check reports the region and
    drops the two Telegram slots from pending under region cn (Q5);
    --yes/--check themselves never prompt.

Input sourcing: interactive prompts read stdin (getpass on a TTY, plain line
read otherwise so scripted/CI runs are testable). EOF ends prompting gracefully
(summary still printed). Secrets are never written to argv or logs.
English output per repo i18n policy.
"""
from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))  # `from mycore import localmodels` (zero-key)
SECRETS = REPO / "secrets.env"
EXAMPLE = REPO / "secrets.env.example"
SETTINGS = REPO / "web" / "settings.json"
SETTINGS_EXAMPLE = REPO / "web" / "settings.example.json"
INSTALL_SH = REPO / "deploy" / "install.sh"

MAX_TRIES = 3

# name, prompt, validator, secret(hidden input), help(where to get it)
SLOTS: list[tuple[str, str, "re.Pattern[str]", bool, str]] = [
    ("WEB_TOKEN",
     "Console write-API token",
     re.compile(r"^\S{16,}$"), True,
     "any long random string you invent (>=16 chars, no spaces)"),
    ("MYCORE_TG_TOKEN",
     "Telegram bot token (@BotFather)",
     re.compile(r"^\d{4,}:[A-Za-z0-9_-]{20,}$"), True,
     "format 123456789:AA... from @BotFather (optional when region is cn)"),
    ("AIDOG_TG_ALLOWED_USERS",
     "Allowed Telegram user ids",
     re.compile(r"^\d+(,\d+)*$"), False,
     "your numeric user id, comma-separated for several (fail-closed while "
     "empty; optional when region is cn)"),
    ("MODEL_API_KEY",
     "Model endpoint API key",
     re.compile(r"^\S+$"), True,
     "leave EMPTY if your endpoint needs no key; ANY provider's key works "
     "(one line, no spaces)"),
    ("AIDOG_GH_PAT",
     "GitHub token for 'aidog update'",
     re.compile(r"^\S{20,}$"), True,
     "PAT with read access to the product repo (optional, >=20 chars)"),
    ("MYCORE_WD_CHAT",
     "Watchdog/cron alert chat id",
     re.compile(r"^-?\d{5,20}$"), False,
     "Telegram chat id for alerts (optional; empty = log-only)"),
]

URL_RE = re.compile(r"^https?://\S+$")
MODEL_RE = re.compile(r"^\S+$")


def _url_ok(value: str) -> bool:
    """URL shape check + no embedded credentials: userinfo (user:pass@host)
    belongs in a secrets slot, never in a URL the wizard stores or prints
    (wrap-up audit W2-01/W4-05 — mirrors web/server.py's URL rules)."""
    if not URL_RE.match(str(value)):
        return False
    rest = str(value).split("://", 1)[1]
    authority = re.split(r"[/?#]", rest, 1)[0]
    return "@" not in authority


def _redact_url(value: str) -> str:
    """Strip userinfo before any print — the wizard never echoes credentials
    (wrap-up audit W4-05)."""
    s = str(value)
    if "://" in s:
        head, rest = s.split("://", 1)
        authority = re.split(r"[/?#]", rest, 1)[0]
        if "@" in authority:
            host = authority.rsplit("@", 1)[1]
            return head + "://***@" + host + rest[len(authority):]
    return s
# Car I (owner #16): the explicit feature-visibility region. Mirrors
# web/server.py REGION_CODES — the wizard never detects a region (no locale
# sniffing, no geo lookup): the operator types it or presses ENTER to keep.
REGION_VALUES = ("global", "cn")
# Car I (Q5): the wizard's required set mirrors web/server.py REQUIRED_SLOTS
# plus the region tier — under cn the two Telegram slots drop out of pending.
REQUIRED_BASE = ("WEB_TOKEN", "MYCORE_TG_TOKEN", "AIDOG_TG_ALLOWED_USERS")


def say(msg: str) -> None:
    print(f"[setup] {msg}")


# ---------------------------------------------------------------- secrets.env

def env_line_value(text: str, key: str) -> str | None:
    """Own-line rule: KEY=VALUE is a value only when it is the line's whole body."""
    m = re.search(rf"(?m)^{re.escape(key)}=(\S+)$", text)
    return m.group(1) if m else None


def _store_text() -> str:
    """The secrets store text through the ONE shared reader (E2): plaintext
    as-is, decrypted in memory when encrypted, "" when locked (fail-closed
    absence — never a ciphertext parse). The mycore import is lazy so the
    wizard stays standalone; if it fails, a NON-encrypted file still reads
    directly (a doctor-broken install keeps diagnosing) while ciphertext
    degrades to "" instead of garbage."""
    try:
        from mycore import secrets_store  # noqa: PLC0415 — REPO on sys.path
        return secrets_store.secrets_text(SECRETS)
    except Exception:  # noqa: BLE001
        try:
            with SECRETS.open("rb") as fh:
                head = fh.read(4)
            return "" if head == b"SAFE" else SECRETS.read_text(
                encoding="utf-8")
        except OSError:
            return ""


def store_locked() -> bool:
    """E2: True only when the store IS encrypted and unreadable here — the
    state where every writer must refuse (rule 3, never a plaintext
    fallback) instead of clobbering the other slots with an empty read."""
    try:
        from mycore import secrets_store  # noqa: PLC0415
        return (secrets_store.detect(SECRETS) == "encrypted"
                and secrets_store.is_locked(SECRETS))
    except Exception:  # noqa: BLE001
        return False


def read_secrets() -> str:
    return _store_text()


def provision_secrets() -> bool:
    """Create secrets.env from the template when missing. Never overwrites."""
    if SECRETS.exists():
        return False
    if not EXAMPLE.is_file():
        say(f"FAIL: {EXAMPLE.name} template missing — cannot provision")
        sys.exit(1)
    shutil.copyfile(EXAMPLE, SECRETS)
    try:
        os.chmod(SECRETS, 0o600)
    except OSError:  # 9p/CIFS mounts reject chmod (harmless, doctor knows)
        pass
    say("created secrets.env from template (mode 0600 best-effort)")
    _encrypt_if_enabled()
    return True


def _encrypt_if_enabled() -> bool:
    """E2: when source A (the out-of-tree passphrase file) exists, a freshly
    provisioned store ends ENCRYPTED too — provisioning must never leave
    plaintext at rest behind an operator who enabled E2. No passphrase file
    = E2 off: the store stays plaintext byte-identical (default-off rule)."""
    try:
        from mycore import secrets_store  # noqa: PLC0415
        if not secrets_store.passphrase_path().is_file():
            return False
        if secrets_store.detect(SECRETS) == "encrypted":
            return False
        raw = SECRETS.read_bytes()
        blob = secrets_store.encrypt_bytes(raw)
        if blob is None:
            say("passphrase file present but unusable — store left "
                "plaintext (run: aidog secrets status)")
            return False
        _atomic_write(SECRETS, blob, chmod=0o600)
        secrets_store.set_text(SECRETS, raw.decode("utf-8"))
        say("secrets.env encrypted at rest (E2 on — passphrase file "
            "present)")
        return True
    except Exception:  # noqa: BLE001 — provisioning never dies on E2
        return False


def format_violations(text: str) -> list[int]:
    """Line numbers (1-based) that are neither blank, comment, nor own-line KEY=value."""
    bad: list[int] = []
    for i, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if not re.match(r"^[A-Za-z_][A-Za-z0-9_]*=\S*$", line):
            bad.append(i)
    return bad


def _atomic_write(path: Path, data: str | bytes, chmod: int | None = None) -> None:
    """Mirror of web/server.py _atomic_write (wrap-up audit W2-02): the old
    fixed `.tmp` name was predictable — a pre-planted symlink got this
    write to follow it. Random sibling name + O_CREAT|O_EXCL (a planted
    entry is EEXIST, never followed). The wizard is standalone, so the
    helper lives here instead of importing the console."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    # W5a-01 hardening (mirror of web/server.py): create the temp file with
    # its FINAL mode when one is given — never briefly readable at the umask
    # default before the post-write chmod (secrets 0600 contract).
    fd = os.open(tmp, flags, 0o666 if chmod is None else chmod)
    try:
        if isinstance(data, bytes):          # E2: ciphertext rides bytes
            with os.fdopen(fd, "wb") as fh:
                fh.write(data)
        else:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(data)
        if chmod is not None:
            os.chmod(tmp, chmod)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def write_slot(key: str, value: str) -> tuple[bool, str]:
    """Replace or append one KEY=value line, keeping every other byte intact.
    Returns (ok, readback_detail). Values are never included in the detail.

    E2: a LOCKED store refuses up front (an empty read would otherwise
    rebuild the file around ONE line and destroy every other slot — rule 3);
    an unlocked encrypted store is edited in memory and re-encrypted before
    the atomic replace (rule 2), then the in-process snapshot is refreshed
    so the read-back below sees THIS write."""
    if store_locked():
        return False, "store locked (E2) — passphrase unavailable"
    text = read_secrets()
    if re.search(rf"(?m)^{re.escape(key)}=\S*$", text):
        # replacement via lambda: user values may contain backslashes
        new = re.sub(rf"(?m)^{re.escape(key)}=\S*$",
                     lambda _m: f"{key}={value}", text)
    else:
        new = text.rstrip("\n") + "\n" if text.strip() else ""
        new += f"{key}={value}\n"
    try:
        try:
            from mycore import secrets_store  # noqa: PLC0415
            encrypted = secrets_store.detect(SECRETS) == "encrypted"
        except Exception:  # noqa: BLE001
            encrypted = False
        payload: str | bytes = new
        if encrypted:
            blob = secrets_store.encrypt_bytes(new.encode("utf-8"))
            if blob is None:
                return False, "store locked (E2) — passphrase unavailable"
            payload = blob
        _atomic_write(SECRETS, payload, chmod=0o600)
        if encrypted:
            secrets_store.set_text(SECRETS, new)
        try:
            os.chmod(SECRETS, 0o600)
        except OSError:
            pass
    except OSError as e:
        return False, f"write failed ({type(e).__name__})"
    back = env_line_value(read_secrets(), key)
    if back != value:
        return False, "read-back mismatch (value not echoed)"
    return True, f"written {key} (len {len(value)}) — read back ok"


# ------------------------------------------------------------------ settings

def read_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def settings_region_code() -> str:
    """The explicit feature-visibility region from web/settings.json —
    absent, invalid or non-string == global. Mirrors web/server.py
    REGION_CODES; never detected (owner ruling 2026-11-03)."""
    try:
        code = (read_settings().get("region") or {}).get("code")
    except AttributeError:
        return "global"
    return code if isinstance(code, str) and code in REGION_VALUES else "global"


def required_slots() -> tuple[str, ...]:
    """The wizard's required set for --check pending semantics — mirrors
    web/server.py REQUIRED_SLOTS with the Car I region tier (Q5): under
    region cn the two Telegram slots drop out, so a Feishu/DingTalk-only
    install reaches rc 0. The base tuple never changes."""
    # Owner ruling 2026-12-28: chat connectors (Telegram bot slots) are
    # optional everywhere — a console chat with a model works without a bot.
    return ("WEB_TOKEN",)


def write_settings(data: dict) -> tuple[bool, str]:
    try:
        _atomic_write(SETTINGS, json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        json.loads(SETTINGS.read_text(encoding="utf-8"))  # syntax re-check
    except (OSError, ValueError) as e:
        return False, f"settings write failed ({type(e).__name__})"
    return True, "web/settings.json written — JSON re-parsed ok"


# ------------------------------------------------------------------ prompting

def read_value(prompt: str, hidden: bool) -> str | None:
    """One answer. None = EOF/abort. Hidden input on a TTY; plain line read
    otherwise (scripted runs)."""
    try:
        if hidden and sys.stdin.isatty():
            return getpass.getpass(prompt + ": ").strip()
        print(f"{prompt}: ", end="", flush=True)
        line = sys.stdin.readline()
        if line == "":
            print()
            return None
        return line.strip()
    except (EOFError, KeyboardInterrupt):
        print()
        return None


def guide_slot(text: str, key: str, label: str, pat: "re.Pattern[str]",
               hidden: bool, help_txt: str) -> tuple[str, str | None]:
    """Prompt one slot. Returns (action, value):
    action = 'kept' | 'skipped' | 'written' | 'failed' | 'aborted'; value only
    for 'written'."""
    current = env_line_value(text, key)
    if current is not None:
        say(f"{key}: set (len {len(current)}) — kept, never overwritten")
        return "kept", None
    say(f"{key}: EMPTY — {label} ({help_txt})")
    for attempt in range(1, MAX_TRIES + 1):
        raw = read_value(f"  {key} [{label}]", hidden)
        if raw is None:
            return "aborted", None
        if raw == "":
            if key in ("MODEL_API_KEY", "AIDOG_GH_PAT", "MYCORE_WD_CHAT"):
                say(f"{key}: left empty (optional — pending is fine)")
                return "skipped", None
            say(f"{key}: required — a value is needed (attempt {attempt}/{MAX_TRIES})")
            continue
        if not pat.match(raw):
            say(f"{key}: invalid format — expected: {help_txt} "
                f"(attempt {attempt}/{MAX_TRIES})")
            continue
        ok, detail = write_slot(key, raw)
        if ok:
            say(detail)
            return "written", raw
        say(f"{key}: {detail}")
        return "failed", None
    say(f"{key}: skipped after {MAX_TRIES} attempts (stays empty — fail-closed)")
    return "skipped", None


# --------------------------------------------------------------- status/check

def slot_report() -> tuple[int, list[str]]:
    """Print slot status (names + lengths only). Returns (pending_required, notes)."""
    if store_locked():
        # E2: presence is unknowable without the passphrase — honest
        # fail-closed pending, never "ABSENT" (the slots may be filled).
        say("secrets.env: LOCKED (E2 encrypted, passphrase unavailable) "
            "— run: aidog secrets status")
        return 2, ["secrets.env locked"]
    text = read_secrets()
    if not text:
        say("secrets.env: ABSENT (run 'aidog setup' to provision)")
        return 2, ["secrets.env absent"]
    pending: list[str] = []
    for key, label, pat, secret, help_txt in SLOTS:
        v = env_line_value(text, key)
        required = key in required_slots()
        if v is None:
            mark = "EMPTY (required)" if required else "empty (optional)"
            if required:
                pending.append(key)
        elif not pat.match(v):
            mark = f"set (len {len(v)}) — INVALID format, fix by hand"
            # any non-empty malformed slot blocks ready (even an optional
            # connector slot must not be left broken)
            pending.append(key)
        else:
            mark = f"set (len {len(v)})"
        say(f"{key:<26} {mark}  [{label}]")
    bad = format_violations(text)
    if bad:
        say(f"secrets.env format: {len(bad)} line(s) violate own-line KEY=value: "
            f"line(s) {', '.join(map(str, bad))} — fix by hand (values not shown)")
        return 1, ["format"]  # broken file is an error, not merely pending
    say("secrets.env format: ok (own-line KEY=value)")
    if SETTINGS.exists():
        try:
            json.loads(SETTINGS.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            say("web/settings.json: INVALID JSON — fix by hand (error)")
            return 1, ["settings.json invalid"]
    mc = read_settings().get("mycore") or {}
    base = mc.get("base_url", "")
    model = mc.get("model", "")
    say(f"settings region: {settings_region_code()} (feature-visibility tier)")
    if not _url_ok(str(base)):
        say(f"settings mycore.base_url: MISSING/invalid — set any http(s):// OpenAI-compatible endpoint")
        pending.append("mycore.base_url")
    else:
        say(f"settings mycore.base_url: {base} (model: {model or 'unset'})")
    if pending:
        say(f"pending: {', '.join(pending)}")
        return 2, pending
    say("all required slots filled")
    return 0, []


# ----------------------------------------------------------------------- main

# --- novice onboarding car (A): the honest closing card -------------------
def console_url() -> str:
    """Where the console actually listens — the SAME resolution order as
    web/server.py `_resolve_web_port` (the authority for the bind): env
    AIDOG_WEB_PORT (must parse as int) > web/port.local (1024..65535) >
    19167. Never a hardcoded number; mirrors deploy/install.sh's card in
    every normal case."""
    env = os.environ.get("AIDOG_WEB_PORT", "").strip()
    if env:
        try:
            return f"http://127.0.0.1:{int(env)}"
        except ValueError:
            pass  # corrupt override: the console ignores it too — fall through
    try:
        pinned = int((REPO / "web" / "port.local").read_text(
            encoding="utf-8").strip())
    except (OSError, ValueError):
        pinned = 0
    if 1024 <= pinned <= 65535:
        return f"http://127.0.0.1:{pinned}"
    return "http://127.0.0.1:19167"


def next_steps(rc: int) -> None:
    """The closing card every wizard path ends with: exact console URL,
    the ONE thing to do first, where a bot is configured, how to check
    status. Prints only — never writes, never echoes a value. `rc` steers
    the first line so it never promises a console that is not up yet."""
    say("— next steps —")
    say(f"console:   {console_url()}")
    if rc == 0:
        say("first:     open the console and send one message in Chat")
    else:
        say("first:     resolve the items above, then open the console and send one message in Chat")
    say("bot:       Settings -> Telegram (token + allowlist) — or run:  aidog setup")
    say("status:    aidog setup --check")


def _open_browser(url: str) -> bool:
    """Best-effort, detached, never raises: a missing or failing opener is
    reported in one line and changes nothing (the exit code is already
    decided by the caller)."""
    for cmd in (("xdg-open", url), ("open", url)):
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return True
        except OSError:
            continue
    return False


def offer_browser() -> None:
    """Interactive TTY only — a pipe, `--check` (report-only) and `--yes`
    (non-interactive contract) print the card and never prompt, so scripted
    runs can never block here."""
    if not sys.stdin.isatty():
        return
    url = console_url()
    answer = read_value(f"open {url} in your browser now? [y/N]", False)
    if answer is None or answer.lower() not in ("y", "yes"):
        say("not opening a browser — visit it any time")
        return
    if _open_browser(url):
        say(f"opening {url} …")
    else:
        say(f"could not open a browser — visit {url} yourself")


def cmd_check() -> int:
    rc, _ = slot_report()
    next_steps(rc)          # --check stays report-only: card, no prompt
    return rc


def detect_local_model() -> dict | None:
    """Zero-key onboarding step (car 4b): probe local model servers, offer the
    hits, and return the chosen entry {kind, base_url, model} — or None to fall
    through to the manual base_url/model prompts. Interactive wizard only
    (--check/--yes never reach it); never raises. The miss line is printed only
    when the probe module was actually importable (honesty: never claim probes
    that did not run)."""
    try:
        from mycore import localmodels  # noqa: PLC0415 — REPO is on sys.path
    except Exception:
        return None
    try:
        found = localmodels.probe()
    except Exception:
        found = []
    if not isinstance(found, list) or not found:
        override = os.environ.get("AIDOG_LOCAL_MODEL_PROBES") or ""
        tried = (", ".join(u.strip() for u in override.split(",") if u.strip())
                 if override else
                 "ollama :11434, llama-server :8080, lm-studio :1234")
        say(f"no local model server detected (tried {tried})")
        return None
    say("local model server detected:")
    for i, line in enumerate(localmodels.describe(found), 1):
        say(f"  {i}. {line}")
    raw = read_value(
        f"use which? [enter = 1, 2..{len(found)}, n = manual setup]", False)
    if raw is None:
        return None
    pick = raw.strip() or "1"
    if pick.isdigit() and 1 <= int(pick) <= len(found):
        entry = found[int(pick) - 1]
        if isinstance(entry, dict) and entry.get("base_url") and entry.get("model"):
            return entry
    return None  # 'n' / invalid answer -> manual setup flow


def cmd_wizard(boot: bool) -> int:
    provision_secrets()
    say("I'm AiDog setup wizard — values are hidden while typing and never shown back")
    say("(existing values are never overwritten; edit secrets.env by hand to rotate)")
    text = read_secrets()
    aborted = False
    for key, label, pat, secret, help_txt in SLOTS:
        if aborted:
            cur = env_line_value(text, key)
            if cur is None:
                say(f"{key}: not asked (input ended) — stays empty")
            continue
        action, _val = guide_slot(text, key, label, pat, secret, help_txt)
        text = read_secrets()  # re-read: later slots see earlier writes
        if action == "aborted":
            aborted = True

    # model endpoint (settings.json — non-secret, shown)
    if not SETTINGS.exists() and SETTINGS_EXAMPLE.is_file():
        SETTINGS.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(SETTINGS_EXAMPLE, SETTINGS)
        say("created web/settings.json from template")
    # region (car I, owner #16): ONE explicit prompt — ENTER keeps the
    # current value (default global). NEVER detected: no locale sniffing,
    # no geo lookup (owner ruling 2026-11-03). Interactive only:
    # --check/--yes never reach it, so scripted installs stay identical.
    cur_region = settings_region_code()
    say(f"feature region: {cur_region} (global = every feature shown; "
        f"cn = mainland visibility tier)")
    for attempt in range(1, MAX_TRIES + 1):
        raw = read_value("region [global/cn] (ENTER keeps current)", False)
        if raw is None:
            break
        if raw == "":
            say(f"region: kept {cur_region}")
            break
        if raw in REGION_VALUES:
            data = read_settings()
            data["region"] = {"code": raw}
            ok, detail = write_settings(data)
            say(f"region set to {raw} — {detail}" if ok else f"region: {detail}")
            if not ok:
                return 1
            cur_region = raw
            break
        say(f"region: invalid — expected global or cn "
            f"(attempt {attempt}/{MAX_TRIES})")
    else:
        say("region: kept (invalid answers — 3 attempts)")
    # zero-key onboarding (interactive only): local model server detection,
    # inserted between settings.json creation and the manual base_url prompt
    local_choice = detect_local_model()
    if local_choice is not None and _url_ok(str(local_choice.get("base_url", ""))):
        data = read_settings()
        prev = data.get("mycore")
        prev = prev if isinstance(prev, dict) else {}
        data["mycore"] = {**prev, "base_url": str(local_choice["base_url"]),
                          "model": str(local_choice["model"])}
        ok, detail = write_settings(data)
        say(f"using local model server: {_redact_url(local_choice['base_url'])} "
            f"(model: {local_choice['model']}) — no API key needed")
        say(detail)
        if not ok:
            return 1
    else:
        mc = read_settings().get("mycore")
        if not isinstance(mc, dict):
            mc = {}
        cur_base = str(mc.get("base_url") or "http://127.0.0.1:3460/v1")
        cur_model = str(mc.get("model") or "mimo-v2.6-flash")
        new_base, new_model = cur_base, cur_model
        for attempt in range(1, MAX_TRIES + 1):
            raw = read_value(f"model endpoint base_url [{_redact_url(cur_base)}]", False)
            if raw is None:
                break
            new_base = raw or cur_base
            if _url_ok(new_base):
                break
            say(f"base_url: invalid — expected http(s)://... (attempt {attempt}/{MAX_TRIES})")
            new_base = cur_base
        for attempt in range(1, MAX_TRIES + 1):
            raw = read_value(f"model name [{cur_model}]", False)
            if raw is None:
                break
            new_model = raw or cur_model
            if MODEL_RE.match(new_model):
                break
            say(f"model: invalid — expected a non-empty token (attempt {attempt}/{MAX_TRIES})")
            new_model = cur_model
        if (new_base, new_model) != (cur_base, cur_model):
            data = read_settings()
            data["mycore"] = {**mc, "base_url": new_base, "model": new_model}
            ok, detail = write_settings(data)
            say(detail)
            if not ok:
                return 1

    # summary (names + lengths only) + format check
    say("— summary —")
    rc, _ = slot_report()

    if rc != 0:
        say("pending items remain — the chat service stays fail-closed until filled")
    if boot:
        answer = read_value("run doctor + boot + verify now (deploy/install.sh)? [y/N]",
                            False)
        if answer is not None and answer.lower() in ("y", "yes"):
            say("running deploy/install.sh …")
            # install.sh prints ITS own closing card (+ TTY browser offer);
            # never a second card from here.
            return subprocess.call(["bash", str(INSTALL_SH)], cwd=str(REPO))
        say("skipped boot — run 'aidog setup' again (or bash deploy/install.sh) when ready")
    next_steps(rc)
    offer_browser()          # TTY only; piped/EOF runs print the card and move on
    return rc


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="aidog setup",
        description="Interactive setup/config wizard (fill credential slots, "
                    "validate, optionally boot). --check reports status only; "
                    "--yes runs the idempotent installer without prompts.")
    ap.add_argument("--check", action="store_true",
                    help="report slot status only (exit 0 ready / 2 pending / 1 error)")
    ap.add_argument("--yes", action="store_true",
                    help="non-interactive: run deploy/install.sh (provision + verify)")
    ap.add_argument("--no-boot", action="store_true",
                    help="with --yes: provision + verify only, never boot")
    args = ap.parse_args(argv)

    if args.check:
        return cmd_check()
    if args.yes:
        if args.no_boot:
            if not INSTALL_SH.is_file():
                say("FAIL: deploy/install.sh missing")
                return 1
            # provision (templates only when missing) + slot report, no boot
            provision_secrets()
            if SETTINGS_EXAMPLE.is_file() and not SETTINGS.exists():
                SETTINGS.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(SETTINGS_EXAMPLE, SETTINGS)
                say("created web/settings.json from template")
            rc, _ = slot_report()
            say("boot skipped (--no-boot) — re-run without --no-boot to boot")
            next_steps(rc)   # --yes is the non-interactive contract: no prompt
            return rc
        # `--yes` delegates to install.sh (which prints the card); pin the
        # non-interactive contract so ITS TTY browser offer never fires either.
        return subprocess.call(["bash", str(INSTALL_SH)], cwd=str(REPO),
                               env={**os.environ, "AIDOG_NONINTERACTIVE": "1"})
    return cmd_wizard(boot=not args.no_boot)


if __name__ == "__main__":
    sys.exit(main())
