#!/usr/bin/env python3
"""Offline behavior tests for the G2 update rollback point + the opt-in
scheduled auto-apply (deploy/aidog_update.py snapshot/rollback, the
mycore.service daily leg, and the web settings row).

  - snapshot refuses a dirty tree, records the right sha otherwise
  - apply records the rollback point BEFORE the merge moves HEAD
  - rollback restores the recorded point and refuses honestly otherwise
    (no point / dirty tree / missing commit / nothing to do)
  - mycore.update.auto_apply ships OFF (fail-closed) and the daily leg
    never applies without an explicit true, day-capped once per UTC day

No network: every git fixture is a local repository under /tmp with a
LOCAL bare remote (GIT_ALLOW_PROTOCOL=file, no PAT anywhere). No real
state dir: every fixture runs with AIDOG_MC_STATE pointed at a temp dir.
No credential is read, written or echoed.

Run: python3 tests/update_rollback.py
Exit 0 = all PASS. English output per repo i18n policy.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
if str(REPO) not in sys.path:
    sys.path.insert(0, str(REPO))

PASS: list[str] = []
FAIL: list[str] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    (PASS if ok else FAIL).append(name)
    print(f"{'PASS' if ok else 'FAIL'}  {name}" + (f"  ({detail})" if detail and not ok else ""))


def _git_env() -> dict:
    """Hermetic git env: no inherited identity/signing config, local
    protocol only, no PAT in the environment."""
    env = {k: v for k, v in os.environ.items()
           if k not in ("AIDOG_GH_PAT", "GITHUB_PAT", "PYTHONPATH",
                        "AIDOG_MC_STATE", "AIDOG_PROFILE", "AIDOG_PROFILES_DIR")}
    env.update({
        "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_CONFIG_SYSTEM": "/dev/null",
        "GIT_ALLOW_PROTOCOL": "file",
        "GIT_TERMINAL_PROMPT": "0",
        "GIT_AUTHOR_NAME": "rollback-test",
        "GIT_AUTHOR_EMAIL": "rollback-test@example.invalid",
        "GIT_COMMITTER_NAME": "rollback-test",
        "GIT_COMMITTER_EMAIL": "rollback-test@example.invalid",
    })
    return env


def git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                          text=True, env=_git_env(), timeout=60)


def run_cli(repo: Path, state: Path, *args: str) -> subprocess.CompletedProcess:
    """Run the SHIPPED updater from the fixture clone (REPO self-locates
    via __file__); AIDOG_MC_STATE keeps every state write in the temp dir."""
    env = _git_env()
    env["AIDOG_MC_STATE"] = str(state)
    return subprocess.run(
        [sys.executable, str(repo / "deploy" / "aidog_update.py"), *args],
        cwd=str(repo), env=env, capture_output=True, text=True, timeout=120)


# --------------------------------------------------------------- fixtures --
GITIGNORE = ("secrets.env\nweb/settings.json\nprofiles/\ndata/\n"
             "*.log\n__pycache__/\n")


def make_install(tmp: Path) -> dict:
    """A local install at v1.0.0 whose origin (a LOCAL bare remote) then
    advances to v1.1.0 — the exact shape apply is meant to fast-forward."""
    seed, remote, install = tmp / "seed", tmp / "remote.git", tmp / "install"
    marker = tmp / "boot.marker"
    subprocess.run(["git", "-c", "init.defaultBranch=main", "init", str(seed)],
                   capture_output=True, text=True, env=_git_env(), timeout=60, check=True)
    (seed / "deploy").mkdir(parents=True)
    (seed / "VERSION").write_text("1.0.0\n", encoding="utf-8")
    (seed / "release.json").write_text(
        json.dumps({"version": "1.0.0", "date": "2026-01-01",
                    "notes": "fixture"}) + "\n", encoding="utf-8")
    (seed / ".gitignore").write_text(GITIGNORE, encoding="utf-8")
    # The REAL updater under test, copied verbatim (REPO then self-locates).
    shutil.copyfile(REPO / "deploy" / "aidog_update.py",
                    seed / "deploy" / "aidog_update.py")
    # Stub boot script: records the restart outside the worktree, never
    # touches a real tmux session.
    boot = seed / "deploy" / "boot_services.sh"
    boot.write_text("#!/bin/sh\n"
                    f'echo invoked >> "{marker}"\n'
                    "exit 0\n", encoding="utf-8")
    boot.chmod(0o755)
    git(seed, "add", ".")
    git(seed, "commit", "-m", "fixture v1.0.0")
    subprocess.run(["git", "clone", "--bare", str(seed), str(remote)],
                   capture_output=True, text=True, env=_git_env(), timeout=60, check=True)
    subprocess.run(["git", "clone", str(remote), str(install)],
                   capture_output=True, text=True, env=_git_env(), timeout=60, check=True)
    # Advance origin to v1.1.0 (install stays at v1.0.0).
    (seed / "VERSION").write_text("1.1.0\n", encoding="utf-8")
    (seed / "release.json").write_text(
        json.dumps({"version": "1.1.0", "date": "2026-01-02",
                    "notes": "fixture"}) + "\n", encoding="utf-8")
    git(seed, "remote", "add", "origin", str(remote))
    git(seed, "add", ".")
    git(seed, "commit", "-m", "fixture v1.1.0")
    git(seed, "push", "origin", "main")
    return {"install": install, "state": tmp / "state", "marker": marker,
            "old_head": git(install, "rev-parse", "HEAD").stdout.strip(),
            "new_head": git(seed, "rev-parse", "HEAD").stdout.strip()}


# ------------------------------------------------------- snapshot/rollback --
def test_snapshot(tmp: Path) -> None:
    fx = make_install(tmp)
    install, state = fx["install"], fx["state"]

    # dirty tree -> refused, nothing recorded
    (install / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    out = run_cli(install, state, "snapshot")
    check("snapshot refuses a dirty worktree (rc=1)",
          out.returncode == 1, f"rc={out.returncode} {out.stdout[:160]}")
    check("snapshot refusal names the uncommitted changes",
          "refusing" in out.stdout and "uncommitted" in out.stdout,
          out.stdout[:200])
    check("snapshot wrote no rollback point while dirty",
          not (state / "update_rollback.json").exists(), str(state))
    git(install, "checkout", "--", "VERSION")

    # clean tree -> records the right sha under AIDOG_MC_STATE
    out = run_cli(install, state, "snapshot")
    check("snapshot on a clean tree succeeds (rc=0)",
          out.returncode == 0, f"rc={out.returncode} {out.stdout[:200]}")
    doc_path = state / "update_rollback.json"
    check("snapshot prints the rollback point path",
          str(doc_path) in out.stdout, out.stdout[:200])
    rec = json.loads(doc_path.read_text(encoding="utf-8"))
    head = git(install, "rev-parse", "HEAD").stdout.strip()
    check("snapshot records the current HEAD sha",
          rec.get("sha") == head, f"{rec.get('sha')} != {head}")
    check("snapshot records describe + version + UTC timestamp",
          bool(rec.get("describe")) and rec.get("version") == "1.0.0"
          and str(rec.get("recorded_at", "")).endswith("Z"), str(rec))


def test_apply_records_then_rollback(tmp: Path) -> None:
    fx = make_install(tmp)
    install, state, marker = fx["install"], fx["state"], fx["marker"]

    out = run_cli(install, state, "apply")
    rec = json.loads((state / "update_rollback.json").read_text(encoding="utf-8"))
    new_head = git(install, "rev-parse", "HEAD").stdout.strip()
    check("apply fast-forwards the install (rc=0)",
          out.returncode == 0 and new_head == fx["new_head"],
          f"rc={out.returncode} head={new_head[:10]} {out.stdout[:160]}")
    check("apply records the rollback point BEFORE the merge moves HEAD",
          rec.get("sha") == fx["old_head"],
          f"recorded {rec.get('sha')} != pre-merge {fx['old_head']}")
    check("apply restarts the runtime through boot_services",
          marker.is_file() and "invoked" in marker.read_text(encoding="utf-8"),
          str(marker))

    # rollback -> back to the recorded point, old -> new printed
    before = marker.read_text(encoding="utf-8").count("invoked")
    out = run_cli(install, state, "rollback")
    back = git(install, "rev-parse", "HEAD").stdout.strip()
    after = marker.read_text(encoding="utf-8").count("invoked")
    check("rollback restores the recorded point (rc=0)",
          out.returncode == 0 and back == fx["old_head"],
          f"rc={out.returncode} head={back[:10]} {out.stdout[:160]}")
    check("rollback prints exactly what changed (old -> new)",
          fx["new_head"] in out.stdout and fx["old_head"] in out.stdout,
          out.stdout[:240])
    check("rollback restarts the runtime through boot_services",
          after == before + 1, f"{before} -> {after}")

    # nothing to do: HEAD already at the point -> honest non-zero exit
    out = run_cli(install, state, "rollback")
    check("rollback with HEAD already at the point exits non-zero",
          out.returncode != 0 and "nothing to do" in out.stdout,
          f"rc={out.returncode} {out.stdout[:160]}")


def test_rollback_refusals(tmp: Path) -> None:
    fx = make_install(tmp)
    install, state = fx["install"], fx["state"]

    # (a) no rollback point recorded
    out = run_cli(install, state, "rollback")
    check("rollback refuses without a recorded point",
          out.returncode != 0 and "no rollback point" in out.stdout,
          f"rc={out.returncode} {out.stdout[:160]}")

    # point exists, but the tree is dirty
    out = run_cli(install, state, "snapshot")
    check("fixture: snapshot succeeds for the refusal sequence",
          out.returncode == 0, out.stdout[:160])
    (install / "VERSION").write_text("9.9.9\n", encoding="utf-8")
    head_before = git(install, "rev-parse", "HEAD").stdout.strip()
    out = run_cli(install, state, "rollback")
    check("rollback refuses a dirty worktree",
          out.returncode != 0 and "refusing" in out.stdout
          and git(install, "rev-parse", "HEAD").stdout.strip() == head_before,
          f"rc={out.returncode} {out.stdout[:160]}")
    git(install, "checkout", "--", "VERSION")

    # point recorded, but the commit is gone locally
    bogus = {"sha": "0" * 40, "describe": "bogus", "branch": "main",
             "version": "0.0.0", "recorded_at": "2026-01-01T00:00:00Z"}
    (state / "update_rollback.json").write_text(json.dumps(bogus), encoding="utf-8")
    out = run_cli(install, state, "rollback")
    check("rollback refuses a point whose commit is missing locally",
          out.returncode != 0 and "does not exist locally" in out.stdout,
          f"rc={out.returncode} {out.stdout[:160]}")

    # malformed sha in the point file
    bogus["sha"] = "not-a-sha"
    (state / "update_rollback.json").write_text(json.dumps(bogus), encoding="utf-8")
    out = run_cli(install, state, "rollback")
    check("rollback refuses a malformed recorded sha",
          out.returncode != 0 and "valid commit sha" in out.stdout,
          f"rc={out.returncode} {out.stdout[:160]}")


# ------------------------------------------------------- settings + leg ----
def test_auto_update_default_off() -> None:
    from web import server as ws

    default = ws.DEFAULT_SETTINGS.get("mycore", {}).get("update")
    check("mycore.update ships OFF in DEFAULT_SETTINGS",
          default == {"auto_apply": False}, str(default))
    clean, errs = ws.validate_settings_patch(
        {"mycore": {"update": {"auto_apply": True}}})
    check("validator accepts mycore.update.auto_apply=true",
          not errs and clean.get("mycore", {}).get("update")
          == {"auto_apply": True}, f"clean={clean.get('mycore')} errs={errs}")
    for patch, why in (
            ({"mycore": {"update": "yes"}}, "must be an object"),
            ({"mycore": {"update": {"auto_apply": "yes"}}}, "must be a boolean"),
            ({"mycore": {"update": {"nope": 1}}}, "unknown mycore.update key")):
        _clean, errs = ws.validate_settings_patch(patch)
        check(f"validator rejects {why}",
              bool(errs) and why in errs[0], str(errs))
    _clean, errs = ws.validate_settings_patch(ws.DEFAULT_SETTINGS)
    check("the default document passes its own validator",
          not errs, str(errs))


class _LegLog:
    def __init__(self) -> None:
        self.lines: list[str] = []

    def write(self, *parts) -> None:
        self.lines.append(" ".join(str(p) for p in parts))


class _LegHost:
    """Duck-typed ChatService for the unbound daily leg: only the seams
    the leg touches, all offline (temp state, fake clock, fake gate)."""

    def __init__(self, state: Path, settings: dict, now: float) -> None:
        self.state = state
        self._settings = settings
        self._t = now
        self._auto_update_check = 0.0
        self.log = _LegLog()
        self.repo = REPO
        self.gate_ok = True

    def _now(self) -> float:
        return self._t

    def _settings_doc(self) -> dict:
        return self._settings

    def _gate(self, turns: bool = True):
        return (True, "", {}) if self.gate_ok else (False, "paused", {})

    def _leash_hold(self, leg: str, code: str, ctx: dict) -> None:
        pass


def test_auto_update_leg() -> None:
    from mycore import service as svc_mod

    now = 1_800_000_000.0
    calls: list[object] = []

    def fake_loader(repo):
        class _Mod:
            @staticmethod
            def apply() -> int:
                calls.append(repo)
                return 0
        return _Mod

    real_loader = svc_mod._load_update_mod
    svc_mod._load_update_mod = fake_loader
    try:
        with tempfile.TemporaryDirectory(prefix="auto_upd_leg_") as td:
            state = Path(td)
            # default OFF: no mycore.update key -> apply never runs
            host = _LegHost(state, {}, now)
            svc_mod.ChatService._maybe_auto_update(host, once=False)
            check("daily leg with default settings never applies",
                  calls == [] and host.log.lines == [], str(host.log.lines))

            enabled = {"mycore": {"update": {"auto_apply": True}}}
            # once=True (one-shot tooling) skips even when enabled
            host = _LegHost(state, enabled, now)
            svc_mod.ChatService._maybe_auto_update(host, once=True)
            check("daily leg skips --once tooling even when enabled",
                  calls == [], str(calls))

            # explicit true -> exactly one apply per UTC day
            host = _LegHost(state, enabled, now)
            svc_mod.ChatService._maybe_auto_update(host, once=False)
            first = len(calls)
            host._auto_update_check = 0.0        # bypass the 600s throttle
            svc_mod.ChatService._maybe_auto_update(host, once=False)
            day_file = json.loads((state / "auto_update.json").read_text(
                encoding="utf-8"))
            check("daily leg applies once, then day-caps",
                  first == 1 and len(calls) == 1
                  and day_file.get("day")
                  == __import__("time").strftime("%Y-%m-%d",
                                                  __import__("time").gmtime(now)),
                  f"calls={len(calls)} day={day_file}")
            check("daily leg logs exactly one AUTOUPDATE outcome line",
                  host.log.lines == ["AUTOUPDATE rc=0"], str(host.log.lines))

            # car-7 pause switch holds the leg
            host = _LegHost(state, enabled, now)
            host.gate_ok = False
            svc_mod.ChatService._maybe_auto_update(host, once=False)
            check("daily leg holds while the pause switch is on",
                  len(calls) == 1, str(len(calls)))

            # garbage setting -> fail-closed off
            host = _LegHost(state, {"mycore": {"update":
                                               {"auto_apply": "yes"}}}, now)
            svc_mod.ChatService._maybe_auto_update(host, once=False)
            check("daily leg fails closed on a non-boolean auto_apply",
                  len(calls) == 1 and host.log.lines == [],
                  f"calls={len(calls)} log={host.log.lines}")
    finally:
        svc_mod._load_update_mod = real_loader


def main() -> int:
    with tempfile.TemporaryDirectory(prefix="update_rollback_") as td:
        tmp = Path(td)
        test_snapshot(tmp / "snap")
        test_apply_records_then_rollback(tmp / "apply")
        test_rollback_refusals(tmp / "refuse")
        test_auto_update_default_off()
        test_auto_update_leg()
    print(f"\n{len(PASS)} pass · {len(FAIL)} fail")
    if FAIL:
        print("failed: " + ", ".join(FAIL))
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
