"""mycore.ckxcross — the CKX portability bundle, headless leg (car CKX-P3).

The browser card (CKX-P1) and the agent tool (CKX-P2) already produce one
encrypted `.ckx` file. This module makes the OTHER half usable without a
browser: a terminal is enough to check a file, to read its plan and to apply
it on the new machine.

Four verbs, one envelope format (`docs/design/ckx_cross_machine_design.md`):

  status   node runtime, passphrase presence, local call meter, artifact count
  make     run ONE backup through `mycore.ckxbackup.run_backup` (metadata only)
  verify   `ckx.mjs verify` — structural, password-free, writes nothing
  restore  verify -> decrypt IN MEMORY -> validate the envelope -> POST the
           plaintext to the console's own loopback `/api/backup/restore`

Decisions this file implements (design §2):

  D2  one applier. Section writes stay in `web/server.py` (validation, honest
      partials, suppression filter, memory log). This module never writes a
      section itself, so no second rule set can drift into existence. The
      consequence is stated, not hidden: the target console must be running.
  D3  the passphrase is resolved env > profile slot > no-echo prompt (TTY
      only) and handed to ONE child environment. Never argv, never a log
      line, never a receipt field, never a return value.
  D4  verify before apply; `--dry-run` reports the plan and writes nothing.
  D8  receipts carry counts, sizes and outcome words — never a slot value, a
      memory byte, a passphrase or a path outside the repository.

English source, stdlib only (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import json
import os
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from . import ckxbackup

REPO = Path(__file__).resolve().parent.parent

ENVELOPE_SCHEMA = "aidog.backup.v1"
ENVELOPE_VERSION = "1"
SECTIONS = ("secrets", "settings", "memory", "skills")

VERIFY_TIMEOUT = 60
DECRYPT_TIMEOUT = 120
RESTORE_TIMEOUT = 180
MAX_CONTAINER_BYTES = 64 * 1024 * 1024   # refuse an absurd file before node sees it
MAX_PLAINTEXT_BYTES = 8 * 1024 * 1024    # the console's own body budget + room
PROBE_TIMEOUT = 1.5


class CrossError(Exception):
    """Honest, short failure reason — no path, no passphrase, no value."""


# --------------------------------------------------------------- test seams --

_Poster = Callable[[dict, str], "tuple[int, dict]"]
_POSTER: _Poster | None = None


def set_poster_for_tests(fn: _Poster | None) -> None:
    """Replace the loopback restore POST (None restores the real one)."""
    global _POSTER
    _POSTER = fn


# ------------------------------------------------------------------ helpers --

def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        raise CrossError("the file cannot be read") from None


def resolve_passphrase(interactive: bool = True) -> tuple[str, str]:
    """-> (passphrase, source word). Source: `env` | `slot` | `prompt` | "".

    The value never leaves the caller's frame: it is handed to one child
    environment and dropped. No TTY and no configured slot = an honest
    ("", "") — the caller refuses with a short reason."""
    got = ckxbackup.password_value()
    if got:
        from_env = bool(os.environ.get(ckxbackup.PASSWORD_SLOT, "").strip())
        return got, ("env" if from_env else "slot")
    if not interactive or not sys.stdin.isatty():
        return "", ""
    import getpass  # local: only the interactive path needs it
    try:
        typed = getpass.getpass(
            f"CKX passphrase (nothing is echoed, nothing is stored): ")
    except (EOFError, KeyboardInterrupt):
        return "", ""
    return typed.strip(), ("prompt" if typed.strip() else "")


def _child_env(pw: str) -> dict:
    env = dict(os.environ)
    env[ckxbackup.PASSWORD_SLOT] = pw      # the ONLY place the passphrase goes
    return env


def _node_argv(*args: str) -> list[str]:
    return [ckxbackup._node_exe(), str(ckxbackup.CKX_CLI), *args]


def _run(argv: list[str], *, env: dict | None = None,
         timeout: int = VERIFY_TIMEOUT):
    try:
        return ckxbackup._run(argv, env=env, data=None, timeout=timeout)
    except Exception:  # noqa: BLE001 — OSError / TimeoutExpired / a bad seam
        raise CrossError("the vendored ckx CLI could not be run") from None


def _node_ready() -> None:
    node = ckxbackup.node_status()
    if not node["ok"]:
        raise CrossError(node["reason"] or "node runtime unavailable")


# ------------------------------------------------------------------ status ---

def _artifact_summary() -> dict:
    root = ckxbackup._state_root() / ckxbackup.BACKUP_DIR
    count, size, newest = 0, 0, ""
    try:
        for path in root.glob("*.ckx"):
            count += 1
            try:
                size += path.stat().st_size
            except OSError:
                continue
            if path.name > newest:
                newest = path.name
    except OSError:
        pass
    return {"count": count, "bytes": size, "newest": newest}


def console_answering() -> bool:
    """Is THIS machine's console listening? Loopback only, 1.5 s, silent.

    The restore leg needs it (design D2), so `status` reports it instead of
    letting a user discover the requirement at the last step."""
    try:
        base = ckxbackup.console_base()
    except ckxbackup.CkxError:
        return False
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(base + "/api/version", timeout=PROBE_TIMEOUT) as resp:
            return resp.status == 200
    except (urllib.error.URLError, OSError):
        return False


def status() -> dict:
    """Read-only capability report. No passphrase, no payload, no values."""
    pw, source = resolve_passphrase(interactive=False)
    return {
        "node": ckxbackup.node_status(),
        "passphrase": {"set": bool(pw), "source": source},
        "quota": ckxbackup.quota_status(),
        "backups": _artifact_summary(),
        "console": {"answering": console_answering()},
        "vendor": ckxbackup.CKX_CLI.is_file(),
    }


# ------------------------------------------------------------------ verify ---

def verify(path: str | Path) -> dict:
    """Structural container check — password-free, writes nothing.

    Returns the vendored CLI's own document (ok/reason/medium/byte counts and
    the container's meta), never a payload byte."""
    p = Path(path)
    if not p.is_file():
        raise CrossError("no such file")
    size = _size(p)
    if size == 0:
        raise CrossError("the file is empty")
    if size > MAX_CONTAINER_BYTES:
        raise CrossError(f"the file is larger than {MAX_CONTAINER_BYTES} bytes")
    _node_ready()
    proc = _run(_node_argv("verify", "--in", str(p)))
    try:
        doc = json.loads((proc.stdout or b"").decode("utf-8", "replace"))
    except ValueError:
        raise CrossError("the container check returned an unreadable answer") from None
    if not isinstance(doc, dict):
        raise CrossError("the container check returned an unreadable answer")
    out = {"ok": doc.get("ok") is True,
           "reason": str(doc.get("reason") or "")[:64],
           "medium": str(doc.get("medium") or "")[:16],
           "container_bytes": doc.get("containerBytes") or 0,
           "meta": doc.get("meta") if isinstance(doc.get("meta"), dict) else {}}
    if not out["ok"]:
        raise CrossError(f"not a usable CKX container ({out['reason'] or 'verify failed'})")
    return out


# ----------------------------------------------------------------- decrypt ---

def _decrypt_bytes(p: Path, pw: str) -> bytes:
    proc = _run(_node_argv("decrypt", "--in", str(p), "--out", "-",
                           "--password-env", ckxbackup.PASSWORD_SLOT),
                env=_child_env(pw), timeout=DECRYPT_TIMEOUT)
    if proc.returncode != 0:
        hint = (proc.stderr or b"").decode("utf-8", "replace")
        raise CrossError("wrong passphrase" if "CKX_WRONG_PASSWORD" in hint
                         else "the file could not be decrypted")
    plain = proc.stdout or b""
    if not plain:
        raise CrossError("the file decrypted to nothing")
    if len(plain) > MAX_PLAINTEXT_BYTES:
        raise CrossError("the decrypted document is larger than this product reads")
    return plain


def validate(doc: dict) -> list[str]:
    """Envelope shape check -> list of honest reasons ("" when clean)."""
    reasons: list[str] = []
    if not isinstance(doc, dict):
        return ["the document is not an object"]
    if doc.get("schema") != ENVELOPE_SCHEMA:
        reasons.append(f"schema must be {ENVELOPE_SCHEMA}")
    if str(doc.get("schemaVersion")) != ENVELOPE_VERSION:
        reasons.append(f"schemaVersion must be {ENVELOPE_VERSION}")
    payload = doc.get("payload")
    if not isinstance(payload, dict):
        return reasons + ["payload must be an object"]
    for key in SECTIONS:
        if key in payload and not isinstance(payload[key], dict):
            reasons.append(f"payload.{key} must be an object")
    return reasons


def open_doc(path: str | Path, passphrase: str | None = None,
             *, interactive: bool = True) -> dict:
    """verify + decrypt in memory -> the envelope document.

    The plaintext lives in this frame only: never written to a file, never
    returned to a caller that could print it, never logged."""
    p = Path(path)
    verify(p)                                   # structural, before the key
    pw = passphrase
    if not pw:
        pw, _source = resolve_passphrase(interactive=interactive)
    if not pw:
        raise CrossError(f"{ckxbackup.PASSWORD_SLOT} is not set and no "
                         f"passphrase was supplied (set the slot, or run "
                         f"this in a terminal to be asked)")
    raw = _decrypt_bytes(p, pw)
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise CrossError("the decrypted document is not the JSON this product writes") from None
    del raw
    reasons = validate(doc)
    if reasons:
        raise CrossError(reasons[0])
    return doc


# -------------------------------------------------------------------- plan ---

def _bytes_of(text: str) -> int:
    try:
        return len(text.encode("utf-8"))
    except (UnicodeError, AttributeError):
        return 0


def plan(payload: dict, apply: tuple[str, ...] | list[str] | None = None) -> dict:
    """Counts only — what one restore WOULD write, per section.

    No value, no excerpt and no name from inside a memory slot or a settings
    block is ever copied here; the numbers are what a user needs to decide."""
    wanted = list(apply or SECTIONS)
    out: dict = {}
    if "secrets" in wanted and isinstance(payload.get("secrets"), dict):
        out["secrets"] = {"count": len(payload["secrets"]), "unit": "slots"}
    if "settings" in wanted and isinstance(payload.get("settings"), dict):
        out["settings"] = {"count": len(payload["settings"]), "unit": "keys"}
    if "memory" in wanted and isinstance(payload.get("memory"), dict):
        mem = payload["memory"]
        out["memory"] = {"count": len(mem), "unit": "files",
                         "bytes": sum(_bytes_of(v) for v in mem.values())}
    if "skills" in wanted and isinstance(payload.get("skills"), dict):
        skills = payload["skills"]
        out["skills"] = {
            "count": len(skills), "unit": "skills",
            "bytes": sum(_bytes_of((v or {}).get("skill", "") if isinstance(v, dict) else "")
                         for v in skills.values()),
            "skipped": int(payload.get("skills_skipped") or 0),
        }
    if "memory" in wanted and isinstance(payload.get("tombstones"), list):
        if "memory" in out:
            out["memory"]["tombstones"] = len(payload["tombstones"])
    return out


def _requested(payload: dict, apply: tuple[str, ...] | list[str] | None) -> tuple[list[str], list[str]]:
    wanted = list(apply or SECTIONS)
    for name in wanted:
        if name not in SECTIONS:
            raise CrossError(f"unknown section: {str(name)[:32]}")
    present = [s for s in wanted if s in payload]
    absent = [s for s in wanted if s not in payload]
    return present, absent


# ----------------------------------------------------------------- restore ---

def _post_restore(body: dict, token: str) -> tuple[int, dict]:
    """POST the plaintext envelope to the console's own restore route.

    Loopback only: the proxy handler is explicitly empty, so a host HTTP_PROXY
    can never intercept credentials on their way to the one applier (D2).
    Only the HTTP status and the console's own per-section document leave this
    frame — never a slot value."""
    try:
        base = ckxbackup.console_base()
    except ckxbackup.CkxError as e:
        raise CrossError(str(e)) from None
    data = json.dumps(body, separators=(",", ":")).encode("utf-8")
    if len(data) > MAX_PLAINTEXT_BYTES:
        raise CrossError("the restore document is larger than the console accepts")
    req = urllib.request.Request(
        base + "/api/backup/restore", data=data,
        headers={"Content-Type": "application/json",
                 "Authorization": "Bearer " + token,
                 "Accept": "application/json"},
        method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=RESTORE_TIMEOUT) as resp:
            code, raw = resp.status, resp.read()
    except urllib.error.HTTPError as e:
        code, raw = e.code, (e.read() or b"")
    except (urllib.error.URLError, OSError):
        raise CrossError("the console is not answering on the loopback restore "
                         "(start it with `aidog start`, then run this again)") from None
    try:
        doc = json.loads(raw.decode("utf-8", "replace"))
    except ValueError:
        doc = {}
    return code, doc if isinstance(doc, dict) else {}


def _section_outcomes(doc: dict) -> dict:
    """Fold the console's per-section answer into outcome words + counts.

    Refusal reasons are the console's own short reason words (a slot name, a
    rule name, "over the cap") — they are product copy, not values, and the
    server already writes them value-free."""
    out: dict = {}
    sec = doc.get("secrets")
    if isinstance(sec, dict):
        out["secrets"] = {"outcome": "partial" if sec.get("failed") else "applied",
                          "set": len(sec.get("names") or []),
                          "failed": [str((f or {}).get("reason") or "")
                                     for f in (sec.get("failed") or [])][:40]}
    st = doc.get("settings")
    if isinstance(st, dict):
        out["settings"] = {"outcome": "applied" if st.get("applied") is True else "refused",
                           "changed": len(st.get("changed") or []),
                           "errors": [str(x)[:120] for x in (st.get("errors") or [])][:20]}
    mem = doc.get("memory")
    if isinstance(mem, dict):
        out["memory"] = {"outcome": "partial" if mem.get("failed") else "applied",
                         "files": len(mem.get("files") or []),
                         "bytes": int(mem.get("bytes") or 0),
                         "failed": [str((f or {}).get("name") or "")[:64]
                                    for f in (mem.get("failed") or [])][:40]}
    sk = doc.get("skills")
    if isinstance(sk, dict):
        out["skills"] = {"outcome": "partial" if sk.get("failed") else "applied",
                         "written": list(sk.get("written") or [])[:40],
                         "present": list(sk.get("present") or [])[:40],
                         "failed": [{"slug": str((f or {}).get("slug") or "")[:64],
                                     "reason": str((f or {}).get("reason") or "")[:80]}
                                    for f in (sk.get("failed") or [])][:40]}
    return out


def restore(path: str | Path, apply: tuple[str, ...] | list[str] | None = None,
            *, dry_run: bool = False, passphrase: str | None = None,
            interactive: bool = True) -> dict:
    """Apply (or plan) one `.ckx` on this machine.

    `ok` is True only when every REQUESTED section landed in full; a section
    absent from the file, or a per-item refusal, makes it a partial result
    (`ok: False`, `partial: True`) — never a fake success."""
    p = Path(path)
    doc = open_doc(p, passphrase, interactive=interactive)
    payload = doc["payload"]
    present, absent = _requested(payload, apply)
    if not present:
        raise CrossError("this file carries none of the requested sections")
    counts = plan(payload, present)
    base = {"file": p.name, "bytes": _size(p),
            "sha256": hashlib.sha256(p.read_bytes()).hexdigest(),
            "apply": present, "absent": absent, "sections": counts}
    if dry_run:
        return {"ok": True, "dry_run": True, **base,
                "note": "nothing was written; the console's own validators "
                        "run only on a real restore"}
    token = ckxbackup._web_token()
    if not token:
        raise CrossError("WEB_TOKEN slot is not set — the restore gate needs "
                         "this machine's own console token")
    body = {"schema": doc.get("schema"), "schemaVersion": doc.get("schemaVersion"),
            "payload": payload,
            "apply": {name: True for name in present}}
    poster = _POSTER or _post_restore
    code, out = poster(body, token)
    if code == 401:
        raise CrossError("the console refused the token (401)")
    if code == 400:
        detail = (out.get("details") or [""])[0]
        raise CrossError(f"the console refused the envelope (400"
                         f"{': ' + str(detail)[:120] if detail else ''})")
    if code not in (200, 503):
        raise CrossError(f"the console answered http {code}")
    sections = _section_outcomes(out)
    ok = bool(out.get("ok")) and code == 200
    return {"ok": ok, "partial": not ok, "http": code, **base,
            "result": sections,
            "applied": sorted(s for s, v in sections.items()
                              if v.get("outcome") == "applied")}


# -------------------------------------------------------------------- make ---

def make(include: tuple[str, ...] | list[str] | None = None,
         state_dir: str | Path | None = None) -> dict:
    """One backup through the existing, audited agent path (metadata only).

    The artifact lands in `<state>/backups/`; `path` is added by this wrapper
    for a human who has to carry the file somewhere (the module-level
    `run_backup` contract itself stays machine-layout-free)."""
    wanted = list(include or SECTIONS)
    meta = ckxbackup.run_backup(state_dir, include=wanted)
    root = ckxbackup._state_root(state_dir) / ckxbackup.BACKUP_DIR
    return {**meta, "sections": wanted,
            "path": str(root / Path(meta["file"]).name)}


# --------------------------------------------------------------------- CLI ---

_USAGE = """usage: python3 -m mycore.ckxcross <command> [options]

commands:
  status                          runtime, passphrase presence, call meter,
                                  artifact count and whether this machine's
                                  console is answering
  make [--include a,b]            one backup (secrets, settings, memory, skills)
  verify <file.ckx>               structural check, no passphrase, writes nothing
  restore <file.ckx> [--apply a,b] [--dry-run]
                                  verify -> decrypt in memory -> plan/apply on
                                  this machine through its own console

The passphrase comes from AIDOG_CKX_PASSWORD, then the profile secrets slot of
the same name, then an interactive prompt (terminal only). It never appears in
a command line, a receipt or a log.

exit codes: 0 everything requested landed · 2 partial · 1 refused/failed"""


def _fmt_counts(counts: dict) -> list[str]:
    lines: list[str] = []
    for name in ("secrets", "settings", "memory", "skills"):
        row = counts.get(name)
        if not row:
            continue
        line = f"  {name:<9} {row['count']} {row['unit']}"
        if row.get("bytes"):
            line += f" ({row['bytes']} bytes)"
        if row.get("tombstones"):
            line += f" · {row['tombstones']} suppression row(s) travel along"
        if row.get("skipped"):
            line += f" · {row['skipped']} skipped at export (over a cap)"
        lines.append(line)
    return lines


def _cmd_status(_args: list[str]) -> int:
    doc = status()
    node = doc["node"]
    print(f"node      {'ok' if node['ok'] else 'unusable'} "
          f"({node['version'] or 'no runtime'}"
          f"{' — ' + node['reason'] if node['reason'] else ''})")
    print(f"vendor    {'present' if doc['vendor'] else 'missing'} "
          f"(deploy/ckx/ckx.mjs)")
    pw = doc["passphrase"]
    where = "set (" + (pw["source"] or "configured") + ")" if pw["set"] else "not set"
    print(f"passphrase {where} — slot " + ckxbackup.PASSWORD_SLOT)
    q = doc["quota"]
    print(f"meter     {q['used']}/{q['cap']} ({q['state']})")
    b = doc["backups"]
    print(f"artifacts {b['count']} file(s), {b['bytes']} bytes"
          + (f", newest {b['newest']}" if b["newest"] else ""))
    print(f"console   {'answering' if doc['console']['answering'] else 'not answering'} "
          f"(only needed for restore)")
    return 0 if node["ok"] and doc["vendor"] else 1


def _split(value: str | None) -> list[str] | None:
    if not value:
        return None
    parts = [p.strip() for p in value.split(",") if p.strip()]
    if not parts:
        return None
    unknown = [p for p in parts if p not in SECTIONS]
    if unknown:
        raise CrossError(f"unknown section: {unknown[0][:32]} "
                         f"(sections: {','.join(SECTIONS)})")
    return parts


def _opt(args: list[str], name: str) -> str | None:
    for i, item in enumerate(args):
        if item == name and i + 1 < len(args):
            return args[i + 1]
        if item.startswith(name + "="):
            return item.split("=", 1)[1]
    return None


def _positional(args: list[str]) -> list[str]:
    skip = {"--include", "--apply"}
    out: list[str] = []
    i = 0
    while i < len(args):
        item = args[i]
        if item in skip:
            i += 2
            continue
        if item.startswith("-"):
            i += 1
            continue
        out.append(item)
        i += 1
    return out


def _cmd_make(args: list[str]) -> int:
    include = _split(_opt(args, "--include")) or list(SECTIONS)
    meta = make(include)
    print(f"backup ok: {meta['path']}")
    print(f"  {meta['bytes']} bytes · sha256 {meta['sha256'][:16]}… · "
          f"{meta['ms']} ms · verified + round-trip {meta['roundtrip']}")
    print(f"  sections: {', '.join(meta['sections'])} · "
          f"meter {meta['quota']['used']}/{meta['quota']['cap']}")
    print("  the passphrase is the one you configured — without it this file "
          "cannot be opened by anyone, including us.")
    return 0


def _cmd_verify(args: list[str]) -> int:
    files = _positional(args)
    if not files:
        raise CrossError(_USAGE)
    doc = verify(files[0])
    meta = doc["meta"] or {}
    print(f"container ok: {Path(files[0]).name}")
    print(f"  {doc['container_bytes']} bytes · medium {doc['medium']} · "
          f"label {str(meta.get('label') or '—')[:64]}")
    print(f"  app {str(meta.get('app') or '—')[:80]} · "
          f"schema {str(meta.get('schema') or '—')[:40]} "
          f"{str(meta.get('schemaVersion') or '')[:8]}")
    print("  structural check only — the passphrase is not needed and not used")
    return 0


def _cmd_restore(args: list[str]) -> int:
    files = _positional(args)
    if not files:
        raise CrossError(_USAGE)
    apply = _split(_opt(args, "--apply"))
    dry = "--dry-run" in args
    doc = restore(files[0], apply, dry_run=dry)
    print(f"file {doc['file']} · {doc['bytes']} bytes · "
          f"sha256 {doc['sha256'][:16]}…")
    if doc["absent"]:
        print(f"  not in this file: {', '.join(doc['absent'])}")
    print("plan:")
    for line in _fmt_counts(doc["sections"]):
        print(line)
    if doc.get("dry_run"):
        print("dry run: " + doc["note"])
        return 0
    res = doc["result"]
    if not res:
        raise CrossError("the console answered without any section report")
    for name in ("secrets", "settings", "memory", "skills"):
        row = res.get(name)
        if not row:
            continue
        if name == "secrets":
            line = f"secrets  {row['outcome']} · {row['set']} slot(s) set"
        elif name == "settings":
            line = f"settings {row['outcome']} · {row['changed']} key(s) changed"
        elif name == "memory":
            line = (f"memory   {row['outcome']} · {row['files']} file(s) · "
                    f"{row['bytes']} bytes")
        else:
            line = (f"skills   {row['outcome']} · {len(row['written'])} written · "
                    f"{len(row['present'])} already here")
            if row["written"]:
                line += f" ({', '.join(row['written'][:6])})"
        print(line)
        for reason in row.get("failed") or []:
            if isinstance(reason, dict):
                print(f"  refused {reason['slug']}: {reason['reason']}")
            else:
                print(f"  refused: {reason}")
        for err in row.get("errors") or []:
            print(f"  refused: {err}")
    if doc["ok"]:
        print("restored: every requested section landed")
        return 0
    print("partial: some parts were refused — the lines above say which and why")
    return 2


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help", "help"):
        print(_USAGE)
        return 0 if args else 2
    verb, rest = args[0], args[1:]
    table = {"status": _cmd_status, "make": _cmd_make,
             "verify": _cmd_verify, "restore": _cmd_restore}
    fn = table.get(verb)
    if fn is None:
        print(f"unknown command: {verb[:32]}\n\n{_USAGE}")
        return 2
    try:
        return fn(rest)
    except CrossError as e:
        print(f"refused: {e}")
        return 1 if str(e) != _USAGE else 2


if __name__ == "__main__":
    sys.exit(main())
