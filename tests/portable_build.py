#!/usr/bin/env python3
"""Portable ("green") build gate — the folder a novice actually downloads.

Proves, from the repository and in a temp directory (no network, no install):

  1. `deploy/portable/build.py` assembles a folder that carries the console,
     the body layer and the launchers;
  2. the launcher starts that folder's console on a free loopback port and
     `/api/health` answers `status=ok` with THIS tree's VERSION;
  3. everything it writes stays inside the folder (`state/`), so copying or
     deleting the folder is safe;
  4. nothing machine-local rides along: no `*.local` (host paths/hostnames),
     no publish tooling, no `__pycache__`, no `.git`;
  5. the generated launchers name the bundled runtime first and fall back to
     `python3`, so the same folder works with or without a system Python;
  6. car T-1 (0.5.148): the folder carries NO secrets.env and no `aidog` CLI,
     so the console mints its own WEB_TOKEN — once, through
     `POST /api/setup/token`, only while the slot is empty — and the minted
     key really unlocks a settings write (the 503 dead end is gone).

Run: python3 tests/portable_build.py   (rc 0 = all checks pass)
"""
from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
checks = 0
fails: list[str] = []


def check(name: str, ok: bool, detail: object = "") -> None:
    global checks
    checks += 1
    if ok:
        print(f"PASS  {name}")
    else:
        fails.append(name)
        print(f"FAIL  {name}  ({detail})")


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def http(base: str, method: str, path: str, *, body: bytes | None = None,
         ctype: str | None = None, bearer: str | None = None,
         timeout: int = 20) -> tuple[int, object, str]:
    """One loopback call. Returns (status, parsed_json_or_None, raw)."""
    req = urllib.request.Request(base + path, method=method, data=body)
    if ctype:
        req.add_header("Content-Type", ctype)
    if bearer:
        req.add_header("Authorization", "Bearer " + bearer)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            raw, status = res.read(), res.status
    except urllib.error.HTTPError as exc:
        raw, status = exc.read(), exc.code
    text = raw.decode("utf-8", "replace")
    try:
        parsed = json.loads(text) if text else None
    except ValueError:
        parsed = None
    return status, parsed, text


def wait_health(base: str, timeout: float = 120.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            status, doc, _ = http(base, "GET", "/api/health", timeout=3)
            if status == 200 and isinstance(doc, dict) \
                    and doc.get("status") == "ok":
                return True
        except OSError:
            pass
        time.sleep(0.3)
    return False


def main() -> int:
    version = (ROOT / "VERSION").read_text(encoding="utf-8").strip()
    with tempfile.TemporaryDirectory() as td:
        out = Path(td) / "dist"
        env = dict(os.environ)
        env.pop("AIDOG_WEB_PORT", None)
        rc = subprocess.call(
            [sys.executable, "deploy/portable/build.py",
             "--no-zip", "--name", "aidog", "--out", str(out)],
            cwd=str(ROOT), env=env, stdout=subprocess.DEVNULL)
        check("portable: the build script assembles a folder", rc == 0, rc)
        base = out / "linux" / "aidog"
        if not base.is_dir():
            base = out / next((p.name for p in out.iterdir()), "") / "aidog"
        check("portable: the folder exists", base.is_dir(), str(base))
        if not base.is_dir():
            return 1

        for need in ("launch.py", "VERSION", "web/server.py",
                     "mycore/loop.py", "lib/profile_paths.py", "overlay",
                     "README-PORTABLE.txt",
                     # car HUB-2: `GET /app` serves this directory, so a
                     # folder without it answers 404 for the everyday window
                     "desktop/app/index.html", "desktop/app/app.js",
                     "desktop/app/app.css"):
            check(f"portable: carries {need}", (base / need).exists(), need)
        # ...and the Electron shell around that window is NOT product bytes
        # for a portable folder (an installer is not this download).
        check("portable: the Electron shell stays out",
              not (base / "desktop/package.json").exists()
              and not (base / "desktop/main.js").exists(),
              sorted(p.name for p in (base / "desktop").iterdir())
              if (base / "desktop").is_dir() else "no desktop/")

        # --- car HUB-16: a folder install says the truth about updating -----
        # The banner said "UPDATE AVAILABLE" with an APPLY button, and APPLY
        # died on "fatal: not a git repository" -- a dead end for exactly the
        # person a portable folder exists for. The folder now refuses in words
        # a person can act on, and says which two places inside it are theirs.
        upd = subprocess.run(
            [sys.executable, "deploy/aidog_update.py", "apply"],
            cwd=str(base), capture_output=True, text=True, timeout=120)
        said = (upd.stdout + upd.stderr).strip()
        check("portable: a folder install cannot update itself (exit 2)", upd.returncode == 2, upd.returncode)
        check("portable: the refusal names the download page, not git",
              "aidog.im/download" in said and "not a git repository" not in said, said[:160])
        check("portable: the refusal names the two places that are yours",
              "state/" in said and "secrets.env" in said, said[:200])
        check("portable: the refusal promises nothing was changed",
              "nothing" in said.lower(), said[-80:])

        # --- car HUB-17: the folder prepares its own replacement ------------
        # A folder cannot fast-forward, so the only road it has is "a new folder
        # with your things already inside". Asking a person to download, unzip,
        # find state/ and find secrets.env is the chore that makes people stop
        # updating. This exercises the shipped copy of the script inside the
        # folder it was assembled into, with the download injected (no release,
        # no network): the archive is the folder zipping itself.
        import importlib.util
        import zipfile as _zip
        spec = importlib.util.spec_from_file_location(
            "aidog_update_in_folder", base / "deploy/aidog_update.py")
        upd_mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(upd_mod)
        pkg = Path(td) / "fake-newest.zip"
        with _zip.ZipFile(pkg, "w", _zip.ZIP_DEFLATED) as zf:
            for root, dirs, files in os.walk(base):
                dirs[:] = [d for d in dirs if d not in ("__pycache__",)]
                for f in files:
                    src = Path(root) / f
                    zf.write(src, str(Path(base.name) / src.relative_to(base)))
        before_version = (base / "VERSION").read_text(encoding="utf-8").strip()
        rc = upd_mod.stage(fetch=lambda asset, dest: pkg.rename(dest) or dest,
                           manifest={"version": "9.9.9"})
        staged = base.parent / f"{base.name}-v9.9.9"
        _staged_exec = os.access(staged / "start-aidog.sh", os.X_OK) \
            if staged.is_dir() else False
        check("portable: a folder prepares its own replacement (and keeps exec bits)",
              rc == 0 and _staged_exec, f"rc={rc} exec={_staged_exec}")
        check("portable: the new folder sits beside the old one, one version ahead",
              staged.is_dir()
              and (staged / "VERSION").read_text(encoding="utf-8").strip() == "9.9.9",
              str(staged))
        check("portable: what is yours travels (state/), product bytes come fresh",
              (staged / "state").is_dir() and (staged / "mycore/loop.py").is_file(),
              sorted(p.name for p in staged.iterdir())[:8])
        # The folder that ran the command keeps its own version (it is not
        # being updated in place) and records WHERE the new one is, which is
        # what the console's banner reads back.
        record = json.loads((base / "data/update_staged.json").read_text(encoding="utf-8"))
        check("portable: the folder that ran it keeps its version and notes the new one",
              (base / "VERSION").read_text(encoding="utf-8").strip() == before_version
              and record.get("dir") == str(staged)
              and record.get("version") == "9.9.9"
              and "state/" in (record.get("carried") or []),
              record)
        # The console polls for progress, so the run must say it is running and
        # then say how it ended — never just go silent on a six-minute download.
        prog = json.loads((base / "data/update_stage.json").read_text(encoding="utf-8"))
        check("portable: a finished run reports its verdict, not silence",
              prog.get("state") == "done" and prog.get("version") == "9.9.9", prog)
        check("portable: no half-downloaded leftovers stay behind",
              not list(base.parent.glob(f".{base.name}-stage-*")),
              [p.name for p in base.parent.iterdir()])
        check("portable: a second stage refuses instead of merging",
              upd_mod.stage(fetch=lambda asset, dest: pkg.rename(dest) or dest,
                            manifest={"version": "9.9.9"}) == 2, "merged?")
        # ...and the OTHER shape gets the other road: a worktree is sent to
        # apply, because apply is what can actually move it.
        git_dir = Path(td) / "gitcheck" / "aidog"
        (git_dir / "deploy").mkdir(parents=True)
        (git_dir / ".git").mkdir()
        shutil.copy2(base / "deploy/aidog_update.py", git_dir / "deploy/aidog_update.py")
        gspec = importlib.util.spec_from_file_location(
            "aidog_update_in_git", git_dir / "deploy/aidog_update.py")
        gmod = importlib.util.module_from_spec(gspec)
        gspec.loader.exec_module(gmod)
        check("portable: a git checkout is told to use apply, not stage",
              gmod.stage(manifest={"version": "9.9.9"}) == 2, "stage ran in a worktree")

        launchers = ("Start AiDog.cmd", "Start AiDog.command", "start-aidog.sh")
        check("portable: all three launchers shipped",
              all((base / n).is_file() for n in launchers), launchers)
        mac = (base / "Start AiDog.command").read_text(encoding="utf-8")
        check("portable: the macOS launcher prefers the bundled runtime",
              "runtime/bin/python3" in mac and "python3 launch.py" in mac, mac)

        # Voice runtime preparation is reproducible, not a hand-edited /tmp:
        # pinned wheels include PyAV (decode), targets map by build name, and
        # the Windows embeddable site-packages path is part of the contract.
        import importlib.util as _ilu
        _vs = _ilu.spec_from_file_location(
            "voice_runtime_test", ROOT / "deploy/portable/voice_runtime.py")
        _vr = _ilu.module_from_spec(_vs)
        _vs.loader.exec_module(_vr)
        check("portable: voice runtime pins edge-tts/sherpa/numpy/av",
              all(any(pkg.startswith(prefix) for pkg in _vr.PACKAGES)
                  for prefix in ("edge-tts==", "sherpa-onnx==",
                                 "numpy==", "av==")), str(_vr.PACKAGES))
        check("portable: voice target follows the build name incl. Intel Mac",
              _vr.target_for_name("aidog-portable-macos") == "macos-arm64"
              and _vr.target_for_name("aidog-portable-macos-x64") == "macos-x64"
              and _vr.target_for_name("aidog-portable-windows") == "windows-x64"
              and _vr.target_for_name("aidog-portable-linux") == "linux-x64")
        _wrt = Path(td) / "winrt"
        (_wrt / "Lib").mkdir(parents=True)
        check("portable: Windows runtime resolves Lib/site-packages",
              _vr.runtime_site_packages(_wrt) == _wrt / "Lib/site-packages")
        _initsrc = (ROOT / "mycore/__init__.py").read_text(encoding="utf-8")
        check("portable: mycore bootstraps both runtime site-packages paths",
              '"Lib" / "site-packages"' in _initsrc
              and '"python3.12" / "site-packages"' in _initsrc)

        # nothing machine-local or maintainer-only may ride along
        bad: list[str] = []
        for root, dirs, files in os.walk(base):
            dirs[:] = [d for d in dirs if d not in ("__pycache__", ".git")]
            for f in files:
                if f.endswith(".local") or f.endswith(".local.state.json"):
                    bad.append(os.path.join(root, f))
        check("portable: no machine-local file is bundled", not bad, bad[:4])
        for name in ("export_public.py", "check_publish.py",
                     "pre_release_audit.py", "publish_transform.json"):
            check(f"portable: publish tooling excluded ({name})",
                  not list(base.rglob(name)), name)

        # Car U-1/G4: the console's own state files are gitignored precisely
        # because they hold THIS host's language, endpoints and budgets. A
        # build run on a configured machine must not hand them to every
        # downloader (that is how a "fresh" folder came up in the
        # maintainer's language with the maintainer's endpoints).
        for name in ("web/settings.json", "web/.state.json", "web/port.json"):
            check(f"portable: no host state shipped ({name})",
                  not (base / name).exists(), str(base / name))
        check("portable: the example settings ship instead",
              (base / "web/settings.example.json").is_file())
        readme = (base / "README-PORTABLE.txt").read_text(encoding="utf-8")
        check("portable: the README says the console switches language",
              "EN / \u4e2d" in readme and "\u8bed\u8a00" not in readme,
              readme[:200])

        # the folder boots on its own
        proc = subprocess.run(
            [sys.executable, "launch.py", "--check", "--no-browser"],
            cwd=str(base), capture_output=True, text=True, timeout=180)
        check("portable: the launcher boots the console", proc.returncode == 0,
              proc.stdout[-200:] + proc.stderr[-200:])
        check("portable: it reports this tree's version", version in proc.stdout,
              proc.stdout[-160:])
        check("portable: state stays inside the folder",
              (base / "state").is_dir(), str(base / "state"))
        check("portable: a console log is written beside it",
              (base / "state" / "console.log").exists(), "")
        # the launcher's health probe really answered (its own --check shape)
        check("portable: check exits after proving /api/health",
              "check: ok" in proc.stdout, proc.stdout[-120:])
        # green-build first run (0.5.133): an untouched folder reports itself
        # as a first run and hands the browser to the one real step; the
        # marker lives inside the folder and makes it strictly once.
        check("portable: a brand-new folder takes the first-run hand-off",
              "wizard: on" in proc.stdout and "?firstrun=1" in proc.stdout,
              proc.stdout[-200:])
        mark = base / "state" / "firstrun"
        check("portable: the first-run marker stays inside the folder",
              mark.is_file(), str(mark))
        second = subprocess.run(
            [sys.executable, "launch.py", "--check", "--no-browser"],
            cwd=str(base), capture_output=True, text=True, timeout=180)
        check("portable: the second start never re-enters the hand-off",
              second.returncode == 0 and "wizard: off" in second.stdout
              and "?firstrun=1" not in second.stdout,
              second.stdout[-200:] + second.stderr[-200:])

        # --- car T-1: the folder mints its own console key ----------------
        # A portable folder ships no secrets.env and no `aidog` CLI, so
        # NOTHING ever minted WEB_TOKEN: every write route answered 503 and
        # the first-run hand-off pointed at a SAVE that could not work.
        secrets_env = base / "secrets.env"
        check("portable: a fresh folder really has no secrets.env",
              not secrets_env.exists(), str(secrets_env))
        port = free_port()
        console = subprocess.Popen(
            [sys.executable, "launch.py", "--no-browser", "--port", str(port)],
            cwd=str(base), stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, env=dict(os.environ))
        try:
            url = f"http://127.0.0.1:{port}"
            if not wait_health(url):
                check("portable: the folder's console answers for the key legs",
                      False, "no /api/health")
                return 1
            # car HUB-2: the file existing is not the claim — the console in
            # THIS folder must answer it (a 404 here is what a user would see
            # when they open the everyday window).
            status, _, app_html = http(url, "GET", "/app")
            check("portable: the folder's console serves the everyday window",
                  status == 200 and "<title>AiDog Desktop</title>" in app_html,
                  f"{status} {app_html[:80]}")
            status, _, app_js = http(url, "GET", "/app/app.js")
            check("portable: and its script with a javascript type",
                  status == 200 and "function" in app_js, status)
            status, _, _ = http(url, "GET", "/app/../web/server.py")
            check("portable: the window cannot read past its own folder",
                  status == 404, status)
            status, setup, raw = http(url, "GET", "/api/setup")
            check("portable: an empty key slot offers CREATE MY KEY",
                  status == 200 and isinstance(setup, dict)
                  and setup.get("can_create_token") is True
                  and setup.get("token_set") is False
                  and setup.get("token_recipe", {}).get("lines") == []
                  and setup.get("ready") is False, raw[:160])
            status, _, _ = http(url, "POST", "/api/setup/token",
                                body=b"{}", ctype="text/plain")
            check("portable: a non-JSON POST cannot mint", status == 400
                  and not secrets_env.exists(), status)
            status, minted, raw = http(url, "POST", "/api/setup/token",
                                       body=b"{}", ctype="application/json")
            token = (minted or {}).get("token") if isinstance(minted, dict) else ""
            mode = oct(secrets_env.stat().st_mode & 0o777) if secrets_env.exists() else ""
            body = secrets_env.read_text(encoding="utf-8") if secrets_env.exists() else ""
            check("portable: CREATE writes ONE token into secrets.env",
                  status == 201 and isinstance(token, str) and len(token) >= 32
                  and mode == "0o600"
                  and body.count("WEB_TOKEN=") == 1, f"{status} {mode}")
            status, after, raw = http(url, "GET", "/api/setup")
            check("portable: the console then calls the key set, never echoes it",
                  status == 200 and isinstance(after, dict)
                  and after.get("can_create_token") is False
                  and after.get("token_set") is True   # HUB-8: recipe appears
                  and after.get("token_recipe", {}).get("store") == "plain"
                  and token not in raw, raw[:160])
            status, _, _ = http(url, "POST", "/api/setup/token",
                                body=b"{}", ctype="application/json")
            check("portable: minting again is refused (never a reset)",
                  status == 409, status)
            status, _, raw = http(url, "POST", "/api/settings", body=b"{}",
                                  ctype="application/json", bearer=token)
            check("portable: the minted key really unlocks a settings write",
                  status == 200, f"{status} {raw[:120]}")
            log = (base / "state" / "console.log").read_text(
                encoding="utf-8", errors="replace")
            check("portable: the token never reaches the console log",
                  "console token created" in log and token not in log,
                  log[-160:])
        finally:
            console.terminate()
            try:
                console.wait(timeout=15)
            except subprocess.TimeoutExpired:
                console.kill()

    # --- car HUB-11: the mac archive writer can FAIL ---------------------
    # `deploy/mac_zip.py` re-packed every macOS release artifact after the
    # shipped one turned out to be dead (a walker that dropped DIRECTORY
    # symlinks left `Versions/Current -> A` out, and with it the app's own
    # framework target). A tool that writes release binaries needs a gate that
    # can fail, so this one is proven on a fake bundle that has exactly the
    # shape of an Electron framework.
    import importlib.util  # noqa: PLC0415

    spec = importlib.util.spec_from_file_location(
        "mac_zip", ROOT / "deploy" / "mac_zip.py")
    mac_zip = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mac_zip)
    with tempfile.TemporaryDirectory(prefix="aidog-maczip-") as tmpdir:
        tmp = Path(tmpdir)
        app = tmp / "Fake.app"
        vers = app / "Contents" / "Frameworks" / "F.framework" / "Versions"
        (vers / "A").mkdir(parents=True)
        (vers / "A" / "F").write_text("binary", encoding="utf-8")
        (app / "Contents" / "Info.plist").write_text("<plist/>",
                                                     encoding="utf-8")
        os.symlink("A", vers / "Current")          # the link that was dropped
        os.symlink("Versions/Current/F",
                   app / "Contents" / "Frameworks" / "F.framework" / "F")
        out = tmp / "Fake.zip"
        links, files, total = mac_zip.build(app, out)
        check("mac zip: the walker records the DIRECTORY symlink os.walk drops",
              links == 2 and files == 2 and total == 4,
              f"links={links} files={files} total={total}")
        check("mac zip: a complete bundle verifies clean",
              mac_zip.verify(app, out) == [], mac_zip.verify(app, out)[:2])
        rc = mac_zip.main(["--verify", str(app), str(tmp / "again.zip")])
        check("mac zip: the release command exits 0 on a good bundle", rc == 0, rc)

        # The exact defect: same bundle, minus `Versions/Current`.
        import zipfile  # noqa: PLC0415
        broken = tmp / "Broken.zip"
        with zipfile.ZipFile(out) as src, zipfile.ZipFile(broken, "w") as dst:
            for info in src.infolist():
                if info.filename.endswith("/Versions/Current"):
                    continue
                dst.writestr(info, src.read(info))
        problems = mac_zip.verify(app, broken)
        check("mac zip: dropping Versions/Current is caught twice over "
              "(dropped link + the dangling framework link)",
              any("symlink dropped" in p for p in problems)
              and any("dangling symlink" in p for p in problems),
              problems[:3])
        # `main` builds then verifies, so the CLI can only fail on a bundle
        # that is itself broken — a dangling framework link, which is what a
        # half-copied .app looks like.
        bad_app = tmp / "Bad.app"
        (bad_app / "Contents" / "Frameworks").mkdir(parents=True)
        os.symlink("Versions/Current/Missing",
                   bad_app / "Contents" / "Frameworks" / "F")
        rc = mac_zip.main(["--verify", str(bad_app), str(tmp / "bad.zip")])
        check("mac zip: the release command exits 1 on a dangling bundle",
              rc == 1, rc)

    # --- car HUB-14: the person-facing page names the shipped files ---------
    # `site/download.html` is where the desktop window's "open the download
    # page" button lands, and where a person who does not want the one-click
    # route picks a file by hand. It used to 404. The names on that page and
    # `desktop/fetch.js` assetFor() must be the same four contracts, or the
    # page sells a file the release does not publish.
    page = ROOT / "site" / "download.html"
    html = page.read_text(encoding="utf-8") if page.is_file() else ""
    shipped = ["aidog-portable-macos.zip", "aidog-portable-macos-x64.zip",
               "aidog-portable-windows.zip", "aidog-portable-linux.zip"]
    missing = [a for a in shipped if f"releases/latest/download/{a}" not in html]
    check("the download page exists and links every shipped portable asset",
          bool(html) and not missing, missing)
    check("the download page spends no prose on a file the project never builds",
          all(name in shipped for name in
              __import__("re").findall(r"aidog-portable-[a-z0-9-]+\.zip", html))
          if html else False,
          __import__("re").findall(r"aidog-portable-[a-z0-9-]+\.zip", html))
    check("the download page is reachable from the site navigation",
          all("download.html" in (ROOT / "site" / p2).read_text(encoding="utf-8")
              for p2 in ("index.html", "docs.html", "models.html", "skills.html")),
          "")
    # ...and from the place a person actually starts: the home page used to
    # open with "git clone" and a third-party installer, never with the folder.
    index = (ROOT / "site" / "index.html").read_text(encoding="utf-8")
    check("the home page offers the folder route before it offers a terminal",
          'id="folderRoute"' in index
          and index.index('id="folderRoute"') < index.index('class="steps reveal"')
          and 'href="download.html"' in index,
          "")
    sitemap = (ROOT / "site" / "sitemap.xml").read_text(encoding="utf-8")
    check("the download page is in the sitemap",
          "https://aidog.im/download" in sitemap, "")

    if fails:
        print(f"\n{checks - len(fails)}/{checks} checks passed; FAILED: "
              f"{', '.join(fails)}")
        return 1
    print(f"\n{checks}/{checks} checks passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
