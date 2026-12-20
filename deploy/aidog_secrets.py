#!/usr/bin/env python3
"""aidog secrets — E2 static encryption of secrets.env (opt-in control).

  aidog secrets status           # read-only: at-rest state (never values)
  aidog secrets enable           # create the out-of-tree 0600 passphrase
                                 # (source A) + encrypt secrets.env in place
  aidog secrets disable          # decrypt back to plaintext, remove the
                                 # passphrase file (--keep-passphrase keeps it)

Shell helpers used by deploy scripts (not for humans):
  aidog secrets status --state   # one word: absent|plain|locked|unlocked
                                 # (always exit 0 — the WORD carries truth)
  aidog secrets empty-slots A B  # print the names whose slot is empty or
                                 # unreadable (install.sh presence check)
  aidog secrets shell-env        # `export K='V'` lines for `eval`
                                 # (deploy_site.sh; never the passphrase)
  aidog secrets shell-env WEB_TOKEN --exec CMD...
                                 # run CMD with the slots in its environment;
                                 # the value never reaches stdout/argv
  aidog secrets shell-env --bare WEB_TOKEN
                                 # the value alone, for a person pasting it
                                 # into the console's Access card. REFUSED
                                 # unless stdout is a terminal: a capture
                                 # (log, pipe, file) gets a sentence instead

Rules (docs/design/security_car_design.md §4 — non-negotiables):
  * the passphrase never enters argv, a log, a response or a screenshot —
    the vendored CKX child sees it only through `--password-env`;
  * plaintext never lands on disk — decrypt/encrypt run through stdin/stdout;
  * fail-closed — a locked store is refused with a reason word, never
    decrypted by anything other than source A, never left half-converted;
  * default OFF — installer/setup stay byte-identical until `enable` runs.

Exit codes: 0 ok / 1 error / 2 locked (fail-closed pending) / 3 bare
refused (stdout is not a terminal).
English output per repo i18n policy; values are never printed.
"""
from __future__ import annotations

import argparse
import os
import re
import secrets as pysecrets
import shlex
import subprocess
import stat
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))  # `from mycore import secrets_store`

from lib import profile_paths  # noqa: E402  (profile seam, same as console)
from mycore import secrets_store  # noqa: E402

# Active profile's store (default profile = <repo>/secrets.env), resolved at
# import — the same seam web/server.py uses, so CLI and console never disagree.
SECRETS = profile_paths.secrets_path(REPO)


def say(msg: str) -> None:
    print(msg)


def atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    """Sibling-temp atomic write (same hardening as the console writer:
    random name + O_CREAT|O_EXCL + O_NOFOLLOW, final mode from the start)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{os.urandom(4).hex()}.tmp")
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(tmp, flags, mode)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


# the same facts the console prints, in the CLI's own words (English output)
PROTECT_WORDS = {
    "e2": "encrypted (a copy of the file is useless without the passphrase)",
    "absent": "no file yet",
    "file-mode": "readable by this account only (permissions are the guard)",
    "world-readable": "WARNING: other accounts on this machine can read it",
    "os-acl": "WARNING: Windows protects it only through your user account "
              "— any program running as you can read it",
    "unknown": "could not be measured by this build",
}


def _own_line(text: str, key: str) -> bool:
    """Own-line, whitespace-free value (the exact install.sh grep rule:
    `^KEY=[^[:space:]]+$`) so shell presence checks and this reader agree."""
    return bool(re.search(rf"(?m)^{re.escape(key)}=[^ \t\r\n]+$", text))


def cmd_status(args: argparse.Namespace) -> int:
    state = secrets_store.state(SECRETS)
    if getattr(args, "state", False):
        # machine word for deploy scripts — the word carries the truth, so
        # this path ALWAYS exits 0 (callers branch on the word itself).
        print(state)
        return 0
    pwf = secrets_store.passphrase_path()
    say(f"secrets.env: {state}")
    # Car SEC-1: what actually protects the file HERE. On Windows `chmod 0600`
    # succeeds and changes nothing, so "mode 0600" was a claim the platform
    # never made — the honest sentence names the user account instead.
    prot = secrets_store.protection(SECRETS)
    say(f"at rest: {PROTECT_WORDS.get(prot['kind'], prot['kind'])}")
    if prot.get("advice"):
        say(f"  fix: {prot['advice']}")
    if pwf.is_file():
        mode = stat.S_IMODE(pwf.stat().st_mode)
        say(f"passphrase file: {pwf} (mode {mode:04o}, out-of-tree)")
        if os.name != "nt" and mode & 0o077:
            say("  WARNING: group/other accessible — `chmod 600` it "
                "(unlock refuses it as-is)")
    else:
        say(f"passphrase file: absent ({pwf})")
    if state == "plain":
        if pwf.is_file():
            say("store is PLAINTEXT while a passphrase file exists — run "
                "`aidog secrets enable` to encrypt (or delete the file)")
        else:
            say("E2 off (opt-in) — `aidog secrets enable` to encrypt "
                "at rest")
    elif state == "unlocked":
        say("encrypted at rest, unlocked in this process (values never "
            "shown)")
    elif state == "locked":
        say("LOCKED: readers fail-closed (empty store), writers refuse — "
            "restore the passphrase file above, then everything reads again")
    elif state == "absent":
        say("no store yet (run `aidog setup` to provision)")
    return 2 if state == "locked" else 0


def cmd_enable(_args: argparse.Namespace) -> int:
    st = secrets_store.detect(SECRETS)
    if st == "encrypted":
        say(f"already enabled — secrets.env is encrypted "
            f"(state: {secrets_store.state(SECRETS)})")
        return 0
    if st == "absent":
        say("FAIL: secrets.env absent — run `aidog setup` first")
        return 1
    pwf = secrets_store.passphrase_path()
    created = False
    if pwf.is_file():
        mode = stat.S_IMODE(pwf.stat().st_mode)
        if os.name != "nt" and mode & 0o077:
            say(f"FAIL: passphrase file mode {mode:04o} is group/other "
                f"accessible — `chmod 600 {pwf}` first (refusing)")
            return 1
        say(f"reusing passphrase file: {pwf} (mode {mode:04o}, out-of-tree)")
    else:
        pwf.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(pwf.parent, 0o700)
        except OSError:
            pass                       # exotic FS: mode best-effort below
        atomic_write(pwf, (pysecrets.token_urlsafe(48) + "\n").encode(),
                     0o600)
        created = True
        say(f"passphrase file created: {pwf} (mode 0600, out-of-tree) — "
            f"back it up out-of-band; losing it locks the store")
    raw = SECRETS.read_bytes()
    blob = secrets_store.encrypt_bytes(raw)
    if blob is None:
        if created:
            pwf.unlink(missing_ok=True)   # rollback: E2 stays OFF
        say("FAIL: could not encrypt (vendored CKX CLI / node unavailable) "
            "— store left plaintext")
        return 1
    atomic_write(SECRETS, blob, 0o600)
    # verify-before-done: drop the in-process snapshot and really decrypt —
    # a roundtrip mismatch must roll back, never ship a broken store.
    secrets_store.forget()
    if secrets_store.secrets_text(SECRETS).encode("utf-8") != raw:
        atomic_write(SECRETS, raw, 0o600)
        secrets_store.forget()
        if created:
            pwf.unlink(missing_ok=True)
        say("FAIL: encrypt roundtrip mismatch — rolled back to plaintext "
            "(E2 off)")
        return 1
    say("secrets.env encrypted at rest (E2 on) — plaintext never written")
    return 0


def cmd_disable(args: argparse.Namespace) -> int:
    st = secrets_store.detect(SECRETS)
    if st == "absent":
        say("secrets.env absent — nothing to disable")
        return 0
    if st != "encrypted":
        say("already plaintext — E2 is off")
        return 0
    if secrets_store.state(SECRETS) == "locked":
        say(f"FAIL: store LOCKED (no usable passphrase at "
            f"{secrets_store.passphrase_path()}) — refusing to touch the "
            f"file (fail-closed). Restore the passphrase file, then retry.")
        return 2
    orig = SECRETS.read_bytes()
    text = secrets_store.secrets_text(SECRETS)
    atomic_write(SECRETS, text.encode("utf-8"), 0o600)
    secrets_store.forget()
    if SECRETS.read_bytes() != text.encode("utf-8"):   # read-back verify
        atomic_write(SECRETS, orig, 0o600)
        say("FAIL: decrypt read-back mismatch — ciphertext restored")
        return 1
    say("secrets.env decrypted to plaintext (E2 off)")
    pwf = secrets_store.passphrase_path()
    if pwf.is_file():
        if getattr(args, "keep_passphrase", False):
            say(f"passphrase file kept: {pwf} — delete it to fully disable "
                f"(while it exists, provisioning re-encrypts)")
        else:
            pwf.unlink()
            say(f"passphrase file removed: {pwf}")
    return 0


def cmd_empty_slots(args: argparse.Namespace) -> int:
    """install.sh presence check: names whose slot has no whitespace-free
    own-line value. A LOCKED store prints every asked name (fail-closed:
    presence is unknowable, so nothing counts as filled)."""
    text = secrets_store.secrets_text(SECRETS)
    empty = [n for n in args.names if not _own_line(text, n)]
    if empty:
        print(" ".join(empty))
    return 0


def _stdout_is_tty() -> bool:
    """A secret may only be printed when a PERSON is looking at it.

    The 2026-12-14 incident: `shell-env --bare AIDOG_GH_PAT` was captured
    into an agent session record, so a working PAT became conversation text.
    A terminal is the one destination the operator can see and clear; a pipe,
    a file or a capture is a copy nobody remembers."""
    try:
        return bool(sys.stdout.isatty())
    except Exception:  # noqa: BLE001 — a closed/odd stdout is not a terminal
        return False


def cmd_shell_env(args: argparse.Namespace) -> int:
    """deploy script credential load: shlex-quoted `export` lines on stdout
    (captured by the caller's `$(...)` — shell memory only, never a
    terminal, never a file). Optional NAME args narrow the output to those
    slots (run_service.sh needs exactly two — the same minimal env surface
    its sed path always exported). Locked -> reason on stderr, exit 2, so
    the caller dies instead of running tokenless.

    `--exec CMD...` runs the command with the slots in its environment, so a
    script never needs the value in its own argv or on its own stdout.
    `--bare` prints one value for a human to copy, and refuses when stdout
    is not a terminal (exit 3) — the value then belongs in a capture that
    outlives the operator's attention."""
    bare = bool(getattr(args, "bare", False))
    exec_cmd = list(getattr(args, "exec_cmd", None) or [])
    names = list(getattr(args, "names", None) or [])
    if bare and len(names) != 1:
        print("--bare needs exactly one slot name", file=sys.stderr)
        return 1
    if bare and exec_cmd:
        print("--bare prints a value; --exec runs a command — pick one",
              file=sys.stderr)
        return 1
    if bare and not _stdout_is_tty():
        print("--bare prints one secret for a person to copy, and this stdout "
              "is not a terminal -- it looks like a log, a pipe or a capture. "
              "Use `shell-env NAME...` with eval, or "
              "`shell-env NAME --exec CMD...` to hand the value to a command "
              "without printing it. Nothing was printed.", file=sys.stderr)
        return 3
    state = secrets_store.state(SECRETS)
    if state == "locked":
        print(f"secrets.env locked (E2, passphrase unavailable at "
              f"{secrets_store.passphrase_path()})", file=sys.stderr)
        return 2
    slots: list[tuple[str, str]] = []
    text = secrets_store.secrets_text(SECRETS)
    for line in text.splitlines():
        if not line or line.lstrip().startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key) or not value:
            continue
        if names and key not in names:
            continue
        slots.append((key, value))
    if exec_cmd:
        env = dict(os.environ)
        env.update({k: v for k, v in slots})
        try:
            return subprocess.run(exec_cmd, env=env).returncode
        except OSError as exc:
            print(f"could not run the command: {type(exc).__name__}",
                  file=sys.stderr)
            return 1
    for key, value in slots:
        if bare:
            # Car HUB-8b: a person copying one key does not want `export`
            # and quoting rules — that is a shell instruction, not a value.
            print(value)
        else:
            print(f"export {key}={shlex.quote(value)}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(
        prog="aidog secrets",
        description="E2 static encryption of secrets.env (opt-in; default "
                    "off). Values are never printed.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status", help="read-only at-rest state report")
    st.add_argument("--state", action="store_true",
                    help="print one word (absent|plain|locked|unlocked); "
                         "always exit 0")
    en = sub.add_parser("enable",
                        help="create the out-of-tree 0600 passphrase + "
                             "encrypt secrets.env in place")
    en.set_defaults(func=cmd_enable)
    di = sub.add_parser("disable",
                        help="decrypt secrets.env + remove the passphrase "
                             "file")
    di.add_argument("--keep-passphrase", action="store_true",
                    help="decrypt but keep the passphrase file")
    di.set_defaults(func=cmd_disable)
    se = sub.add_parser("shell-env",
                        help="emit `export K='V'` lines for shell eval "
                             "(deploy_site.sh / run_service.sh)")
    se.add_argument("names", nargs="*",
                    help="only these slot names (default: every slot)")
    se.add_argument("--bare", action="store_true",
                    help="print the value alone (one name), no `export`, no "
                         "quotes — for a person pasting it into the Access "
                         "card, not for `eval`. Refused unless stdout is a "
                         "terminal")
    se.add_argument("--exec", dest="exec_cmd", nargs=argparse.REMAINDER,
                    metavar="CMD",
                    help="run CMD with these slots in its environment and "
                         "print nothing (put it after the names)")
    se.set_defaults(func=cmd_shell_env)
    em = sub.add_parser("empty-slots",
                        help="print asked names whose slot is empty/"
                             "unreadable (install.sh)")
    em.add_argument("names", nargs="+")
    em.set_defaults(func=cmd_empty_slots)
    st.set_defaults(func=cmd_status)
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
