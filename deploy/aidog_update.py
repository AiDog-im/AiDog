#!/usr/bin/env python3
"""aidog_update — version check + upgrade for I'm AiDog (product rule: we cut
every release; users are notified in-console and upgrade with one command).

Mechanism (two-stage, confidential -> public; flip executed 2026-10-27):
  - NOW (public repo): origin is a PUBLIC GitHub repo; the release manifest is
    read from `GET /repos/{owner}/{repo}/contents/release.json` — anonymous
    when no token is set, authenticated via slot `AIDOG_GH_PAT` (legacy
    fallback `GITHUB_PAT`) when present — value never echoed, never in argv.
  - Anonymous reads work because GitHub allows unauthenticated contents reads
    on public repositories (rate-limited; the PAT only raises the budget).
  - owner/repo is derived from `git remote get-url origin` — no config to edit
    when the channel changes — with ONE honest fallback: when origin has no
    manifest at its root (404, this development checkout's topology: origin
    is the internal archive whose default branch carries no release.json),
    the read falls back to `FALLBACK_REPO` = the product's public release
    repository, where every release ships. Any other failure (rate limit,
    egress) surfaces as-is. `apply` is untouched: it still fast-forwards
    `origin/<branch>` over git refs.

Commands:
  python3 deploy/aidog_update.py check     # installed vs latest (exit 0 = current,
                                            # 10 = update available, 1 = error)
  python3 deploy/aidog_update.py apply     # ff-only pull + restart runtime sessions
  python3 deploy/aidog_update.py snapshot  # record a rollback point (dirty tree refused)
  python3 deploy/aidog_update.py rollback  # restore the last recorded rollback point
  python3 deploy/aidog_update.py check --json

Semantics: `apply` refuses to run on a dirty worktree (uncommitted local changes
would be preserved by ff-only anyway, but the operator should decide first).
`apply` also records a rollback point (same code path as `snapshot`) immediately
before the merge that moves HEAD — but only when a real fast-forward update is
pending: a diverged or up-to-date apply changes nothing, so it records nothing.
`rollback` moves the local branch back to the recorded commit (an ancestor, so a
local reset is safe — no force, no remote write) and restarts the runtime.
English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import os
import platform
import re
import shutil
import stat
import subprocess
import sys
import time
import zipfile
from datetime import datetime, timezone
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
SECRETS = REPO / "secrets.env"
VERSION_FILE = REPO / "VERSION"
MANIFEST_FILE = REPO / "release.json"
MANIFEST_PATH = "release.json"
# Release-channel fallback (product rule: every release is published on the
# product's own public repository). Fires ONLY on a root-manifest 404 from
# origin — never on a rate limit, never on egress trouble, never for a
# clone whose origin already IS this repository.
FALLBACK_REPO = ("aidog-im", "aidog")
# Rollback point (gap G2 / car P1): one JSON record under the product state
# root — never in the worktree, never a credential, only git facts.
ROLLBACK_FILE = "update_rollback.json"


def state_dir() -> Path:
    """Product state root via the SAME seam the rest of the product uses
    (lib/profile_paths.py): env AIDOG_MC_STATE > profile state >
    <repo>/data/mycore_service. Only a MISSING seam (a copied deploy/ tree
    with no lib/) falls back to the env/default root; a profile-seam error
    (e.g. an invalid AIDOG_PROFILE) PROPAGATES — a rollback point must
    never silently land in another profile's state."""
    try:
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        from lib import profile_paths  # noqa: PLC0415 — REPO on sys.path
    except ImportError:
        raw = os.environ.get("AIDOG_MC_STATE", "").strip()
        return Path(raw) if raw else REPO / "data" / "mycore_service"
    return Path(profile_paths.state_dir(REPO))


def has_git() -> bool:
    """True when this folder is a git worktree — the only shape `apply` can
    move. A portable folder is a plain directory (that is the point: no
    installer, no git, no administrator rights), so asking it to fast-forward
    is asking for something it does not have."""
    if (REPO / ".git").exists():
        return True
    try:
        res = subprocess.run(["git", "-C", str(REPO), "rev-parse", "--git-dir"],
                             capture_output=True, text=True, timeout=10)
        return res.returncode == 0
    except Exception:  # noqa: BLE001
        return False


DOWNLOAD_PAGE = "https://aidog.im/download"


def folder_hint() -> str:
    """The sentence a folder install gets instead of a git error (car HUB-16).

    It has to be actionable for someone who has never used a terminal: where
    the new folder comes from, that the old one is untouched, and which two
    places inside it are THEIRS (memory and settings live in `state/`, keys
    live in `secrets.env`). A refusal that does not say what to do next is a
    dead end — which is exactly what "fetch failed: fatal: not a git
    repository" was.
    """
    return (
        "this folder cannot update itself: it carries no git history "
        "(a portable install is a plain folder, by design). "
        f"Download the newest folder from {DOWNLOAD_PAGE} and start it. "
        "What is yours lives inside this folder: state/ holds memory and "
        "settings, secrets.env holds your keys -- copy those two into the new "
        "folder and it continues where this one left off. This refusal changed "
        "nothing."
    )


def installed_version() -> str:
    try:
        return VERSION_FILE.read_text().strip()
    except OSError:
        return "0.0.0"


def _store_text() -> str:
    """The secrets store text via the ONE shared reader (E2): plaintext
    as-is, decrypted in memory when encrypted, "" when locked (fail-closed:
    the update check then behaves like an absent optional slot — anonymous
    reads still work). The mycore import is lazy; its failure falls back to
    a direct read ONLY for a non-encrypted file — ciphertext is not env
    text."""
    try:
        if str(REPO) not in sys.path:
            sys.path.insert(0, str(REPO))
        from mycore import secrets_store  # noqa: PLC0415 — REPO on sys.path
        return secrets_store.secrets_text(SECRETS)
    except Exception:  # noqa: BLE001
        try:
            with SECRETS.open("rb") as fh:
                head = fh.read(4)
            return "" if head == b"SAFE" else SECRETS.read_text()
        except OSError:
            return ""


def env_slot(name: str) -> str | None:
    m = re.search(rf"(?m)^{re.escape(name)}=(\S[^\r\n]*)$", _store_text())
    return m.group(1).strip() if m else None


def semver(v: str) -> tuple[int, ...]:
    parts = re.findall(r"\d+", v)
    return tuple(int(p) for p in parts[:3]) or (0, 0, 0)


def newer(a: str, b: str) -> bool:
    """True when a > b (stable release ordering; pre-release tags ignored)."""
    return semver(a) > semver(b)


def _git_config_path(repo: Path) -> Path | None:
    """Resolve .git/config without spawning git (worktree .git files included)."""
    dot = repo / ".git"
    try:
        if dot.is_dir():
            return dot / "config"
        if dot.is_file():
            text = dot.read_text(encoding="utf-8", errors="replace")
            m = re.search(r"(?im)^gitdir:\s*(.+?)\s*$", text)
            if m:
                gd = Path(m.group(1))
                if not gd.is_absolute():
                    gd = (repo / gd).resolve()
                return gd / "config"
    except OSError:
        return None
    return None


def _origin_url_from_config(repo: Path) -> str:
    cfg = _git_config_path(repo)
    if cfg is None:
        return ""
    try:
        text = cfg.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    in_origin = False
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", ";")):
            continue
        if line.startswith("["):
            head = line.split("]", 1)[0].lower().replace(" ", "")
            in_origin = head in ('[remote"origin"', "[remote'origin'")
            continue
        if in_origin and "=" in line:
            key, _, value = line.partition("=")
            if key.strip().lower() == "url":
                return value.strip()
    return ""


def origin_repo() -> tuple[str, str] | None:
    """(owner, repo) from origin's URL, https or ssh form.

    Reads .git/config first so a routine version probe never spawns a process
    (and can never raise a Windows hard-error dialog when git cannot start);
    the git command remains only as a fallback for unusual layouts."""
    url = _origin_url_from_config(Path(REPO))
    if not url:
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            url = subprocess.run(["git", "remote", "get-url", "origin"], cwd=REPO,
                                 capture_output=True, text=True, timeout=10,
                                 creationflags=flags).stdout.strip()
        except Exception:  # noqa: BLE001
            return None
    m = re.search(r"github\.com[:/]([^/]+)/([^/\s]+?)(?:\.git)?$", url)
    return (m.group(1), m.group(2)) if m else None


def _net_open(req: urllib.request.Request, timeout: float):
    """Open an external request honoring deploy/proxy.local (the product's
    proxy switch): non-empty pins the URL, empty forces direct, absent keeps
    the process environment's proxy chain. Falls back to urllib.request.urlopen
    when no proxy.local exists so existing offline tests can patch it."""
    pf = REPO / "deploy" / "proxy.local"
    if not pf.is_file():
        return urllib.request.urlopen(req, timeout=timeout)
    try:
        proxy = (pf.read_text(encoding="utf-8").splitlines() or [""])[0].strip()
    except OSError:
        proxy = ""
    if proxy:
        opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({"http": proxy, "https": proxy}))
    else:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    return opener.open(req, timeout=timeout)


def _fetch_raw_manifest(owner: str, name: str) -> dict:
    """Public raw fallback for the manifest (avoids GitHub API rate limits)."""
    pat = env_slot("AIDOG_GH_PAT") or env_slot("GITHUB_PAT")
    last: Exception | None = None
    for branch in ("main", "master"):
        url = (f"https://raw.githubusercontent.com/{owner}/{name}/"
               f"{branch}/{MANIFEST_PATH}")
        req = urllib.request.Request(url, headers={
            "Accept": "application/json", "User-Agent": "aidog-update"})
        if pat:
            req.add_header("Authorization", f"Bearer {pat}")
        try:
            with _net_open(req, 15) as r:
                manifest = json.loads(r.read().decode())
            if not isinstance(manifest, dict):
                raise RuntimeError("manifest is not an object")
            return manifest
        except urllib.error.HTTPError as e:
            last = e
            if e.code == 404:
                continue
            raise
    if last:
        raise last
    raise RuntimeError("manifest unavailable")


def _fetch_repo_manifest(owner: str, name: str) -> dict:
    """One repository's root release.json (raises on failure)."""
    url = f"https://api.github.com/repos/{owner}/{name}/contents/{MANIFEST_PATH}"
    req = urllib.request.Request(url, headers={"Accept": "application/vnd.github+json",
                                               "User-Agent": "aidog-update"})
    pat = env_slot("AIDOG_GH_PAT") or env_slot("GITHUB_PAT")
    if pat:
        req.add_header("Authorization", f"Bearer {pat}")
    last: Exception | None = None
    try:
        for attempt in (0, 1):  # fresh-process / egress flakes: retry once (observed P3)
            try:
                with _net_open(req, 15) as r:
                    doc = json.loads(r.read().decode())
                break
            except Exception as e:  # noqa: BLE001
                last = e
                # a 404 is a verdict, not a flake — never retried on the same repo
                if attempt == 0 and not (isinstance(e, urllib.error.HTTPError)
                                         and e.code == 404):
                    time.sleep(0.8)
                else:
                    raise last from None
    except Exception as api_err:  # noqa: BLE001
        try:
            return _fetch_raw_manifest(owner, name)
        except urllib.error.HTTPError as raw_err:
            if isinstance(api_err, urllib.error.HTTPError):
                raise api_err from None
            raise raw_err from None
        except Exception:
            raise api_err from None
    import base64
    content = doc.get("content") or ""
    decoded = base64.b64decode(content or "").decode("utf-8")
    manifest = json.loads(decoded)
    if not isinstance(manifest, dict):
        raise RuntimeError("manifest is not an object")
    return manifest


def fetch_manifest() -> dict:
    """Latest release.json — origin first, one honest fallback.

    owner/repo comes from `git remote get-url origin`; when that repository
    has no release manifest at its ROOT (404 — the development checkout's
    origin is the internal archive branch), the read falls back once to
    FALLBACK_REPO, the product's public release repository. Every other
    failure (rate limit, egress, a broken payload) is reported as-is, never
    masked. Pinned end-to-end by the activation legs (L5 + U3: update_
    available must be a real boolean here) and by `aidog_update check` from
    a public clone (AGENTS.md)."""
    repo = origin_repo()
    if not repo:
        # Car HUB-17: a portable folder has NO remote at all — it is a plain
        # directory someone unzipped. Refusing to look up the newest version
        # there meant a folder install was never told a new folder exists:
        # silence is worse than a sentence, and the product's own release
        # repository is exactly what this read is for.
        return _fetch_repo_manifest(*FALLBACK_REPO)
    try:
        return _fetch_repo_manifest(*repo)
    except urllib.error.HTTPError as e:
        if e.code != 404 or repo == FALLBACK_REPO:
            raise
        return _fetch_repo_manifest(*FALLBACK_REPO)


def check(doc: bool = False) -> int:
    installed = installed_version()
    try:
        remote = fetch_manifest()
    except Exception as e:  # noqa: BLE001
        if doc:
            print(json.dumps({"installed": installed, "latest": None,
                              "update_available": None,
                              "self_update": has_git(),
                              "error": type(e).__name__}))
        else:
            print(f"check failed: {type(e).__name__}: {e}")
        return 1
    latest = str(remote.get("version") or "0.0.0")
    available = newer(latest, installed)
    if doc:
        print(json.dumps({"installed": installed, "latest": latest,
                          "update_available": available,
                          "self_update": has_git(),
                          "date": remote.get("date"), "notes": remote.get("notes")}))
    else:
        if available:
            print(f"UPDATE AVAILABLE: {installed} -> {latest} "
                  f"({remote.get('date', '')}) {remote.get('notes', '')}")
        else:
            print(f"up to date: {installed} (origin: {latest})")
    return 10 if available else 0


def _git(args: list[str], env: dict | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(REPO), *args], capture_output=True,
                          text=True, timeout=120, env=env)


def _worktree_dirty() -> str:
    """Porcelain status ("" = clean) — the ONE dirty-worktree guard shared
    by apply, snapshot and rollback."""
    return _git(["status", "--porcelain"]).stdout.strip()


def snapshot() -> int:
    """Record a rollback point BEFORE an update: HEAD sha + describe +
    version + UTC timestamp into <state_dir>/update_rollback.json.

    Refuses a dirty worktree (uncommitted changes are not a known-good
    point) and a HEAD that cannot be read. Prints the path and the record —
    the record holds git facts only, never a credential."""
    dirty = _worktree_dirty()
    if dirty:
        print("refusing: worktree has uncommitted changes "
              f"({len(dirty.splitlines())} entries) — not a known-good rollback point")
        return 1
    sha = _git(["rev-parse", "HEAD"]).stdout.strip()
    if not sha:
        print("snapshot failed: cannot read HEAD")
        return 1
    describe = _git(["describe", "--tags", "--always"]).stdout.strip() or sha
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip()
    record = {"sha": sha, "describe": describe, "branch": branch,
              "version": installed_version(),
              "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    path = state_dir() / ROLLBACK_FILE
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    except OSError as e:  # noqa: BLE001 — type name only
        print(f"snapshot failed: cannot write {path} ({type(e).__name__})")
        return 1
    print(f"rollback point recorded: {path}")
    print(json.dumps(record, indent=2))
    return 0


def rollback() -> int:
    """Restore the recorded rollback point.

    Refuses unless (a) a point exists, (b) the worktree is clean, (c) the
    recorded commit still exists locally and (d) it is an ancestor of HEAD
    (a reset across unrelated history would discard commits — fail-closed).
    Restores with a LOCAL `reset --keep` to the ancestor (clean tree makes
    keep equivalent to hard; never a force, never a remote write), restarts
    the runtime the same way apply does, and prints exactly what changed
    (old -> new). Nothing to do is reported honestly with a non-zero exit."""
    path = state_dir() / ROLLBACK_FILE
    if not path.is_file():
        print(f"no rollback point recorded ({path}) — run `snapshot` first")
        return 1
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
        sha = str(record.get("sha") or "")
    except (OSError, ValueError) as e:  # noqa: BLE001 — type name only
        print(f"rollback point unreadable ({type(e).__name__}) — refusing")
        return 1
    if not re.fullmatch(r"(?:[0-9a-f]{40}|[0-9a-f]{64})", sha):
        print("rollback point has no valid commit sha — refusing")
        return 1
    dirty = _worktree_dirty()
    if dirty:
        print("refusing: worktree has uncommitted changes "
              f"({len(dirty.splitlines())} entries) — commit or stash first")
        return 1
    if _git(["cat-file", "-e", f"{sha}^{{commit}}"]).returncode != 0:
        print(f"refusing: recorded commit {sha} does not exist locally")
        return 1
    head = _git(["rev-parse", "HEAD"]).stdout.strip()
    if head == sha:
        print(f"nothing to do: HEAD is already at the rollback point {sha}")
        return 1
    if _git(["merge-base", "--is-ancestor", sha, "HEAD"]).returncode != 0:
        print("refusing: recorded point is not an ancestor of HEAD "
              "(history rewritten?) — a rollback must never discard commits")
        return 1
    before = _git(["describe", "--tags", "--always"]).stdout.strip()
    res = _git(["reset", "--keep", sha])
    if res.returncode != 0:
        print(f"rollback failed: {(res.stderr or res.stdout).strip()[:200]}")
        return 1
    after = _git(["describe", "--tags", "--always"]).stdout.strip()
    new_head = _git(["rev-parse", "HEAD"]).stdout.strip()
    print(f"rollback: {head} -> {new_head} (describe: {before} -> {after})")
    rc = subprocess.run(["bash", str(REPO / "deploy/boot_services.sh")]).returncode
    if rc == 0:
        print("runtime sessions restarted: all green")
    else:
        print("rolled back but restart reported failures — run boot_services.sh status")
    return 0


def apply() -> int:
    # Credential discipline: token lives ONLY in the child env; the inline
    # helper body references $AIDOG_GH_PAT (no value in argv, no helper bypass
    # from gh — GIT_CONFIG_* neutralized per pitfall log).
    env = dict(os.environ)
    pat = env_slot("AIDOG_GH_PAT") or env_slot("GITHUB_PAT")
    if pat:
        env["AIDOG_GH_PAT"] = pat
    env["GIT_CONFIG_GLOBAL"] = "/dev/null"
    env["GIT_CONFIG_SYSTEM"] = "/dev/null"
    # The helper runs under /bin/sh (POSIX), not bash: `test "$1" = get`
    # without quoting the `=` is a syntax error there, and the whole fetch
    # died with "could not read Username". The release procedure's helper
    # (echo-only, no test) is the shape that works; the `=` is quoted anyway.
    helper = '-c', ('credential.helper=!f(){ test "$1" = "get" && '
                    'echo "username=x-access-token" && '
                    'echo "password=$AIDOG_GH_PAT"; }')
    git_env = ["git", "-C", str(REPO), helper[0], helper[1]]

    if not has_git():
        # Car HUB-16: a portable folder is a PLAIN folder. Every line below
        # this point assumes a worktree, so the honest answer is given here, in
        # the language of the person who downloaded a zip — never a git error.
        print(folder_hint())
        return 2

    dirty = _worktree_dirty()
    if dirty:
        print("refusing: worktree has uncommitted changes "
              f"({len(dirty.splitlines())} entries) — commit or stash first")
        return 1
    branch = _git(["rev-parse", "--abbrev-ref", "HEAD"]).stdout.strip() or "main"
    fetch = subprocess.run([*git_env, "fetch", "origin", branch],
                           capture_output=True, text=True, env=env, timeout=180)
    if fetch.returncode != 0:
        print(f"fetch failed: {(fetch.stderr or fetch.stdout).strip()[:200]}")
        return 1
    # G2: record the rollback point before the ONLY step that moves HEAD.
    # Conditional on a real fast-forward being pending: a diverged or
    # up-to-date apply changes nothing, so it records nothing — every
    # update that does happen is recorded first and stays reversible.
    head = _git(["rev-parse", "HEAD"]).stdout.strip()
    target = _git(["rev-parse", f"origin/{branch}"]).stdout.strip()
    pending = (bool(head and target) and head != target
               and _git(["merge-base", "--is-ancestor", head, target]).returncode == 0)
    if pending and snapshot() != 0:
        print("refusing: no rollback point could be recorded — update aborted "
              "(nothing was changed)")
        return 1
    ff = subprocess.run([*git_env, "merge", "--ff-only", f"origin/{branch}"],
                        capture_output=True, text=True, env=env, timeout=120)
    print((ff.stdout or ff.stderr).strip()[:300])
    if ff.returncode != 0:
        return 1
    print(f"code updated -> {installed_version()} "
          "(origin release.json must be committed together with VERSION bump)")
    # Restart runtime sessions so the new code is live (idempotent script).
    rc = subprocess.run(["bash", str(REPO / "deploy/boot_services.sh")]).returncode
    if rc == 0:
        print("runtime sessions restarted: all green")
    else:
        print("code updated but restart reported failures — run boot_services.sh status")
    return 0


# ---------------------------------------------------------------- staging ---
# Car HUB-17: a folder install cannot fast-forward, so the honest offer is a
# NEW folder with the person's own two things carried over. Downloading and
# unpacking by hand is exactly the chore that makes people give up, so this
# does it: fetch the newest portable folder for THIS machine, unpack it beside
# the current one, copy `state/` (memory, sessions, settings) and
# `secrets.env` (keys) into it, and say where it is. It never touches, moves or
# deletes the folder it was run from — the old folder keeps working.

# The four published folder names, chosen by platform AND architecture: an
# Apple Silicon Mac cannot run the Intel folder and vice versa. Same names as
# `desktop/fetch.js assetFor()` and the download page — one contract, three
# readers.
PORTABLE_ASSETS = {
    ("Darwin", "arm64"): "aidog-portable-macos.zip",
    ("Darwin", "x86_64"): "aidog-portable-macos-x64.zip",
    ("Darwin", "AMD64"): "aidog-portable-macos-x64.zip",
    ("Windows", "AMD64"): "aidog-portable-windows.zip",
    ("Windows", "x86_64"): "aidog-portable-windows.zip",
    ("Linux", "x86_64"): "aidog-portable-linux.zip",
    ("Linux", "AMD64"): "aidog-portable-linux.zip",
}

# What travels with the person. `state/` is memory + sessions + settings;
# `secrets.env` is keys; `*.local` are this machine's own knobs. Everything
# else is product bytes, which the new folder brings itself.
CARRIED_NAMES = ("secrets.env",)


def stage_asset(system: str | None = None, machine: str | None = None) -> str | None:
    """The published folder for this machine, or None when we ship none."""
    system = system or platform.system()
    machine = machine or platform.machine()
    return PORTABLE_ASSETS.get((system, machine))


def _stream(res, fh, progress=None, chunk: int = 262144) -> tuple[int, int | None]:
    """Copy one response body to disk, reporting progress as `(done, total)`.

    `total` is whatever the server declared (`Content-Length`), or None when it
    declared nothing usable — a progress bar must never invent a denominator,
    so a caller that cannot know the size says the BYTES instead of a
    percentage (car HUB-20).

    `progress` is a WATCHER, not a participant: if it raises, the download
    still finishes. A broken observer must not cost a person a six-minute
    download.
    """
    total = None
    try:
        raw = res.headers.get("Content-Length")
        if raw is not None:
            n = int(raw)
            if n > 0:
                total = n
    except Exception:  # noqa: BLE001 — a header is not worth a failure
        total = None
    done = 0
    if progress:
        try:
            progress(done, total)
        except Exception:  # noqa: BLE001
            pass
    while True:
        buf = res.read(chunk)
        if not buf:
            break
        fh.write(buf)
        done += len(buf)
        if progress:
            try:
                progress(done, total)
            except Exception:  # noqa: BLE001
                pass
    return done, total


def pct(done, total) -> int | None:
    """Whole-percent progress, or None when there is no honest denominator.

    `None` is not `0`: an unknown size produces no percentage at all, and a
    bool is not a count (it is `isinstance(int)` in Python, so it is refused
    by name).
    """
    for v in (done, total):
        if isinstance(v, bool) or not isinstance(v, int):
            return None
    if total <= 0 or done < 0:
        return None
    return min(100, int(done * 100 / total))


def _download_asset(asset: str, dest: Path, progress=None) -> Path:
    """Two roads, the same two `desktop/fetch.js` walks (observation: on some
    networks `github.com` is unreachable while `api.github.com` answers): the
    `releases/latest/download` redirect first, then the release API's asset by
    name. A failed road deletes its own partial file; both failing is reported
    as both failures, never as one vague one."""
    repo = "/".join(FALLBACK_REPO)
    pat = env_slot("AIDOG_GH_PAT") or env_slot("GITHUB_PAT")

    def get(url: str, headers: dict | None = None) -> None:
        req = urllib.request.Request(url, headers=dict(headers or {}))
        if pat:
            req.add_header("Authorization", f"Bearer {pat}")
        with _net_open(req, 60) as res, open(dest, "wb") as fh:
            _stream(res, fh, progress)

    errors = []
    try:
        get(f"https://github.com/{repo}/releases/latest/download/{asset}")
        return dest
    except Exception as e:  # noqa: BLE001
        errors.append(f"direct: {type(e).__name__}")
        try:
            dest.unlink()
        except OSError:
            pass
    try:
        with _net_open(urllib.request.Request(
                f"https://api.github.com/repos/{repo}/releases/latest",
                headers={"Accept": "application/vnd.github+json",
                         **({"Authorization": f"Bearer {pat}"} if pat else {})}),
                30) as res:
            doc = json.loads(res.read().decode())
        hit = next((a for a in doc.get("assets") or [] if a.get("name") == asset), None)
        if not hit:
            raise RuntimeError(f"asset {asset} is not in the newest release")
        get(hit["url"], {"Accept": "application/octet-stream",
                         "Content-Type": "application/octet-stream"})
        return dest
    except Exception as e:  # noqa: BLE001
        errors.append(f"api: {type(e).__name__}")
        try:
            dest.unlink()
        except OSError:
            pass
    raise RuntimeError(" | ".join(errors))


def _extract_zip(zf: zipfile.ZipFile, dest: Path) -> None:
    """Extract a release archive preserving Unix modes and symlinks.

    `ZipFile.extractall` drops the executable bit, so a staged macOS/Linux
    portable folder arrived with 0644 runtime/python3 and could not start.
    Zip-slip names are refused; symlinks are recreated only when they resolve
    inside the destination."""
    root = dest.resolve()
    for info in zf.infolist():
        name = info.filename.replace("\\", "/")
        rel = Path(name)
        if rel.is_absolute() or ".." in rel.parts:
            raise RuntimeError("archive contains an unsafe path")
        target = root.joinpath(*rel.parts)
        unix = (info.external_attr >> 16) & 0xFFFF
        if info.is_dir():
            target.mkdir(parents=True, exist_ok=True)
            if os.name != "nt" and (unix & 0o777):
                try:
                    os.chmod(target, unix & 0o777)
                except OSError:
                    pass
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        if stat.S_ISLNK(unix):
            link = zf.read(info).decode("utf-8", "surrogateescape")
            resolved = (target.parent / link).resolve()
            if resolved != root and root not in resolved.parents:
                raise RuntimeError("archive symlink escapes destination")
            if target.is_symlink() or target.exists():
                target.unlink()
            target.symlink_to(link)
            continue
        with zf.open(info) as src, open(target, "wb") as dst:
            shutil.copyfileobj(src, dst)
        if os.name != "nt" and (unix & 0o777):
            try:
                os.chmod(target, unix & 0o777)
            except OSError:
                pass


def stage(fetch=None, manifest: dict | None = None, root: Path | None = None) -> int:
    """Make the newest folder, beside this one, carrying what is yours.

    `fetch(asset, dest) -> Path` and `manifest` are injectable so the portable
    gate can exercise the real code path offline (no release, no network) —
    the assembled folder zips itself, its copy of this script is asked to
    stage that zip, and the gate inspects what actually landed."""
    root = root or REPO
    if has_git():
        print("this is a git checkout — `aidog_update.py apply` is the right "
              "move here (it can fast-forward). Nothing was done.")
        return 2
    asset = stage_asset()
    if not asset:
        print("no folder is published for this machine "
              f"({platform.system()} {platform.machine()}) — download one from "
              f"{DOWNLOAD_PAGE} and start it. Nothing was done.")
        return 2
    try:
        doc = manifest if manifest is not None else fetch_manifest()
        latest = str(doc.get("version") or "0.0.0")
    except Exception as e:  # noqa: BLE001
        print(f"could not read the newest version ({type(e).__name__}) — "
              f"download it from {DOWNLOAD_PAGE} instead. Nothing was done.")
        return 1
    installed = installed_version()
    if not newer(latest, installed):
        print(f"already the newest folder (v{installed}) — nothing to stage.")
        return 0
    name = root.name if root.name else "aidog"
    dest = root.parent / f"{name}-v{latest}"
    if dest.exists():
        print(f"refusing: {dest} already exists — a staged folder is never "
              "merged into; delete it first if it is a leftover. Nothing was done.")
        return 2

    # A 20 MB download took SIX MINUTES on a real Mac (blocked github.com, then
    # the API road), so "how is it going?" is a real question — this file is the
    # answer the console polls: running -> done | failed.
    def say(state: str, **extra) -> None:
        try:
            out = root / "data" / "update_stage.json"
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps({"state": state,
                                       "at": datetime.now(timezone.utc).isoformat(),
                                       "version": latest, **extra}, indent=1),
                           encoding="utf-8")
        except OSError:
            pass

    # Car HUB-20: "how far along?" is answered in the same file the console
    # already polls. One write per whole percent (or per second while the size
    # is unknown) — a file per 256 KB chunk would be a writer nobody needs.
    def report(done, total) -> None:
        now = time.monotonic()
        p = pct(done, total)
        if p is None:
            if now - report.last < 1.0:
                return
        elif p == report.lastp:
            return
        report.last, report.lastp = now, p
        say("running", asset=asset, bytes=done, total=total)

    report.last, report.lastp = 0.0, -1
    downloader = fetch or _download_asset
    archive = root.parent / f".{name}-stage-{latest}.zip"
    work = root.parent / f".{name}-stage-{latest}"
    say("running", asset=asset)
    try:
        if fetch is None:
            downloader(asset, archive, progress=report)
        else:
            # An injected fetcher (the portable gate, an offline test) has its
            # own signature; it never gets a keyword it would not understand.
            fetch(asset, archive)
        if archive.read_bytes()[:2] != b"PK":
            raise RuntimeError("that download is not a zip")
        work.mkdir()
        with zipfile.ZipFile(archive) as zf:
            _extract_zip(zf, work)
        tops = [p for p in work.iterdir() if p.is_dir()]
        if len(tops) != 1:
            raise RuntimeError(f"the archive has {len(tops)} top folders, expected 1")
        os.replace(tops[0], dest)          # same filesystem: one move, atomic
    except Exception as e:  # noqa: BLE001
        say("failed", reason=type(e).__name__)
        print(f"staging failed ({type(e).__name__}: {e}) — nothing was changed "
              f"in this folder. You can also download it from {DOWNLOAD_PAGE}.")
        return 1
    finally:
        for junk in (archive, work):
            try:
                if junk.is_dir():
                    shutil.rmtree(junk, ignore_errors=True)
                elif junk.exists():
                    junk.unlink()
            except OSError:
                pass

    carried = []
    for name_ in CARRIED_NAMES:
        src = root / name_
        if src.exists():
            shutil.copy2(src, dest / name_)
            carried.append(name_)
    for dirname in ("state", "profiles"):
        src_dir = root / dirname
        if src_dir.is_dir():
            shutil.copytree(src_dir, dest / dirname, dirs_exist_ok=True)
            carried.append(dirname + "/")
    # Settings live beside the product (web/settings.json) for Desktop-spawned
    # consoles; a folder upgrade must carry them or the person loses every
    # setting silently (car VOICE-5 / auto-upgrade).
    settings = root / "web" / "settings.json"
    if settings.is_file():
        (dest / "web").mkdir(parents=True, exist_ok=True)
        shutil.copy2(settings, dest / "web" / "settings.json")
        carried.append("web/settings.json")
    # Desktop-spawned consoles keep runtime state under data/mycore_service.
    data_dir = root / "data"
    if data_dir.is_dir():
        keep = Path(dest) / "data"
        keep.mkdir(parents=True, exist_ok=True)
        for entry in data_dir.iterdir():
            if entry.name.startswith(("update_stage", "update_apply",
                                      "update_staged")):
                continue
            target = keep / entry.name
            try:
                if entry.is_dir():
                    shutil.copytree(entry, target, dirs_exist_ok=True)
                elif entry.is_file():
                    shutil.copy2(entry, target)
            except OSError:
                pass
        carried.append("data/")
    for extra in sorted(root.glob("*.local")):
        if extra.is_file():
            shutil.copy2(extra, dest / extra.name)
            carried.append(extra.name)
    (dest / "VERSION").write_text(latest + "\n", encoding="utf-8")
    say("done")

    record = {"dir": str(dest), "version": latest, "carried": carried,
              "at": datetime.now(timezone.utc).isoformat()}
    try:
        out = root / "data" / "update_staged.json"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(record, indent=1), encoding="utf-8")
    except OSError:
        pass
    print(f"new folder ready: {dest}")
    print(f"carried over: {', '.join(carried) if carried else 'nothing (this folder had no state/ or secrets.env)'}")
    print("close this folder's window, then start the new one — the old folder "
          "is untouched and still works.")
    return 0


# ------------------------------------------------------------- activation ---
# A staged folder is only half an upgrade: a person cannot be asked to close
# the window, guess which folder is newer and start it themselves. `activate`
# is the detached switch: wait for this console to exit, move the old folder
# aside, move the staged folder into its place (the same path, so shortcuts,
# Desktop discovery and the port all stay true), start the new console and
# verify its health. The old folder is removed only after the new one answers.

def _pid_alive(pid: int) -> bool:
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        try:
            import ctypes
            SYNCHRONIZE = 0x00100000
            PROCESS_QUERY_LIMITED = 0x1000
            h = ctypes.windll.kernel32.OpenProcess(
                SYNCHRONIZE | PROCESS_QUERY_LIMITED, False, int(pid))
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if ctypes.windll.kernel32.GetExitCodeProcess(
                        h, ctypes.byref(code)):
                    return code.value == 259  # STILL_ACTIVE
                return False
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(int(pid), 0)
        return True
    except OSError:
        return False


def _health_ok(port: int, version: str | None = None) -> bool:
    import urllib.request
    try:
        with urllib.request.urlopen(
                f"http://127.0.0.1:{int(port)}/api/health", timeout=3) as r:
            doc = json.loads(r.read().decode("utf-8"))
        if not isinstance(doc, dict) or doc.get("status") != "ok":
            return False
        if version and str(doc.get("version") or "") != version:
            return False
        return True
    except Exception:  # noqa: BLE001
        return False


def _new_console_python(root: Path) -> str:
    for cand in (root / "runtime" / "python.exe",
                 root / "runtime" / "bin" / "python3",
                 root / "runtime" / "bin" / "python"):
        if cand.is_file():
            return str(cand)
    return sys.executable


def _start_console(root: Path, port: int) -> subprocess.Popen:
    env = dict(os.environ)
    env["AIDOG_WEB_PORT"] = str(int(port))
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env.pop("PYTHONHOME", None)
    # A portable Desktop-spawned console has no seam; keep the folder's own
    # state inside it so the next swap carries it too.
    if not env.get("AIDOG_MC_STATE"):
        env["AIDOG_MC_STATE"] = str(root / "state")
    if not env.get("AIDOG_PROFILES_DIR"):
        env["AIDOG_PROFILES_DIR"] = str(root / "profiles")
    log_path = root / "state" / "console.log"
    try:
        log_path.parent.mkdir(parents=True, exist_ok=True)
        fh = open(log_path, "ab")
    except OSError:
        fh = open(os.devnull, "ab")
    py = _new_console_python(root)
    kwargs = dict(cwd=str(root / "web"), env=env, stdin=subprocess.DEVNULL,
                  stdout=fh, stderr=subprocess.STDOUT, close_fds=True)
    if os.name == "nt":
        kwargs["creationflags"] = (getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                                   | getattr(subprocess, "CREATE_NO_WINDOW", 0))
    else:
        kwargs["start_new_session"] = True
    try:
        return subprocess.Popen([py, "server.py"], **kwargs)
    finally:
        try:
            fh.close()
        except OSError:
            pass


def activate(current: Path | None = None, new: Path | None = None,
             port: int = 19167, wait_pid: int = 0) -> int:
    """Swap `new` into `current`'s path and start the new console."""
    current = (Path(current) if current else REPO).resolve()
    if not new:
        print("activate: missing --new", file=sys.stderr)
        return 2
    new = Path(new).resolve()
    if not current.is_dir() or not (current / "web" / "server.py").is_file():
        print("activate: current folder is not a product folder", file=sys.stderr)
        return 2
    if not new.is_dir() or not (new / "web" / "server.py").is_file():
        print("activate: staged folder is not a product folder", file=sys.stderr)
        return 2
    if current == new or current.parent != new.parent:
        print("activate: staged folder must be a sibling of the current one",
              file=sys.stderr)
        return 2
    try:
        cur_ver = (current / "VERSION").read_text(encoding="utf-8").strip()
        new_ver = (new / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        print("activate: VERSION unreadable", file=sys.stderr)
        return 2
    if not newer(new_ver, cur_ver):
        print(f"activate: staged v{new_ver} is not newer than v{cur_ver}",
              file=sys.stderr)
        return 2
    deadline = time.monotonic() + 35.0
    while wait_pid and _pid_alive(wait_pid) and time.monotonic() < deadline:
        time.sleep(0.2)
    # The old process exits itself; if it is stuck, closing its folder is
    # still safe on POSIX, and the helper mirrors the ordinary update path.
    backup = current.with_name(
        f"{current.name}.old-{time.strftime('%Y%m%d-%H%M%S')}")
    moved = False
    for attempt in range(20):
        try:
            os.replace(current, backup)
            moved = True
            break
        except OSError:
            time.sleep(0.25)
    if not moved:
        print("activate: could not move the current folder aside",
              file=sys.stderr)
        return 1
    try:
        os.replace(new, current)
    except OSError as e:  # noqa: BLE001
        try:
            os.replace(backup, current)
        except OSError:
            pass
        print(f"activate: could not install the staged folder "
              f"({type(e).__name__})", file=sys.stderr)
        return 1
    try:
        _start_console(current, port)
    except Exception as e:  # noqa: BLE001
        print(f"activate: could not start the new console "
              f"({type(e).__name__})", file=sys.stderr)
        return 1
    ok = False
    hdeadline = time.monotonic() + 90.0
    while time.monotonic() < hdeadline:
        if _health_ok(port, new_ver):
            ok = True
            break
        time.sleep(0.4)
    if not ok:
        print(f"activate: new console v{new_ver} did not answer on port "
              f"{port}; the old folder is at {backup}", file=sys.stderr)
        return 1
    try:
        shutil.rmtree(backup, ignore_errors=True)
    except OSError:
        pass
    print(f"activate: v{cur_ver} -> v{new_ver} live on 127.0.0.1:{port}")
    return 0


def _argv_opt(name: str, default: str = "") -> str:
    argv = sys.argv[1:]
    for i, tok in enumerate(argv):
        if tok == name and i + 1 < len(argv):
            return argv[i + 1]
        if tok.startswith(name + "="):
            return tok.split("=", 1)[1]
    return default


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    as_json = "--json" in sys.argv
    cmd = args[0] if args else "check"
    if cmd == "check":
        return check(doc=as_json)
    if cmd == "apply":
        return apply()
    if cmd == "activate":
        try:
            port = int(_argv_opt("--port", "19167"))
            wait_pid = int(_argv_opt("--wait-pid", "0") or 0)
        except ValueError:
            print("activate: --port/--wait-pid must be integers",
                  file=sys.stderr)
            return 2
        return activate(current=Path(_argv_opt("--current", str(REPO))),
                        new=Path(_argv_opt("--new", "")),
                        port=port, wait_pid=wait_pid)
    if cmd == "snapshot":
        return snapshot()
    if cmd == "rollback":
        return rollback()
    if cmd == "stage":
        return stage()
    print("usage: aidog_update.py [check|apply|snapshot|rollback|stage|activate] [--json]")
    return 2


if __name__ == "__main__":
    sys.exit(main())
