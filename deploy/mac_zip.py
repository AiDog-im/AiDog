#!/usr/bin/env python3
"""Zip a macOS `.app` the way `ditto` does -- symlinks stay symlinks.

Why this tool exists (found 2026-12-12 on real macOS 26 hardware, car HUB-9):

`electron-builder --mac zip` runs 7za, which FOLLOWS the Electron Framework's
version links and stores the same 223 MB binary three times: a 354 MB download
where the app is 110 MB. So the release chain repacked the `.app` itself --
with a walker that handled FILE symlinks and silently DROPPED DIRECTORY
symlinks, because `os.walk` reports a symlink-to-directory among `dirnames`
and never yields it as a file.

That is exactly the link that matters: every Electron framework is
`Versions/A` plus `Versions/Current -> A`. Without `Current`, the bundle's own
`Electron Framework -> Versions/Current/Electron Framework` has no target and
the app cannot launch -- 261 entries, 125.7 MB, and dead on arrival. Nothing in
this repository noticed, because no gate had ever unzipped a mac artifact on a
Mac.

So: the walker here is explicit (scandir, symlink first), it records file AND
directory symlinks, and `--verify` re-opens the archive to prove every entry
round-trips -- including that the count of symlinks equals the count on disk
and that each target string is byte-identical. The verification is part of the
release command, not advice.

Usage:
    python3 deploy/mac_zip.py "dist/mac-arm64/AiDog Desktop.app" out.zip
    python3 deploy/mac_zip.py --verify "App.app" out.zip     # same, then prove

Exit 0 only when the archive is complete and (with --verify) verified.
"""
from __future__ import annotations

import os
import stat
import sys
import zipfile
from pathlib import Path


def _entries(root: Path):
    """Yield (path, kind) for every node under root, symlinks first."""
    stack = [root]
    while stack:
        here = stack.pop()
        with os.scandir(here) as it:
            for entry in sorted(it, key=lambda e: e.name):
                full = Path(entry.path)
                if entry.is_symlink():
                    yield full, "link"
                elif entry.is_dir(follow_symlinks=False):
                    yield full, "dir"
                    stack.append(full)
                else:
                    yield full, "file"


def build(app: Path, dest: Path) -> tuple[int, int, int]:
    root = app.resolve()
    links = 0
    files = 0
    with zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as z:
        for full, kind in _entries(root):
            rel = str(Path(root.name) / full.relative_to(root))
            if kind == "link":
                info = zipfile.ZipInfo(rel)
                info.create_system = 3                     # unix
                info.external_attr = (stat.S_IFLNK | 0o777) << 16
                z.writestr(info, os.readlink(full))
                links += 1
            else:
                # Directories get no entry of their own (an unzip creates them
                # from the file paths, which is what `ditto` callers expect).
                if kind == "dir":
                    continue
                z.write(full, rel)
                files += 1
    return links, files, len(zipfile.ZipFile(dest).namelist())


def _exists(path: str, links: dict[str, str], files: set[str]) -> bool:
    """Does `path` resolve inside the bundle, following links component-wise?"""
    parts = path.split("/")
    cur = ""
    for i, part in enumerate(parts):
        cur = part if not cur else f"{cur}/{part}"
        if cur in links:
            target = links[cur]
            if target.startswith("/"):
                return False                     # outside the bundle
            parent = cur.rsplit("/", 1)[0] if "/" in cur else ""
            landed = os.path.normpath(os.path.join(parent, target))
            rest = "/".join(parts[i + 1:])
            joined = os.path.normpath(os.path.join(landed, rest)) if rest else landed
            if joined == path:
                return False                     # self-referential
            return _exists(joined, links, files)
    return cur in files or any(f.startswith(cur + "/") for f in files)


def verify(app: Path, dest: Path) -> list[str]:
    """Prove the archive matches the bundle it was built from."""
    root = app.resolve()
    problems: list[str] = []
    want_links: dict[str, str] = {}
    want_files: set[str] = set()
    for full, kind in _entries(root):
        rel = str(Path(root.name) / full.relative_to(root))
        if kind == "link":
            want_links[rel] = os.readlink(full)
        elif kind == "file":
            want_files.add(rel)
    with zipfile.ZipFile(dest) as z:
        got_links: dict[str, str] = {}
        got_files: set[str] = set()
        for info in z.infolist():
            if stat.S_ISLNK(info.external_attr >> 16):
                got_links[info.filename] = z.read(info).decode("utf-8")
            else:
                got_files.add(info.filename)
    for name, target in want_links.items():
        if name not in got_links:
            problems.append(f"symlink dropped: {name} -> {target}")
        elif got_links[name] != target:
            problems.append(f"symlink retargeted: {name} "
                            f"{got_links[name]!r} != {target!r}")
    for name in sorted(set(got_links) - set(want_links)):
        problems.append(f"symlink invented: {name}")
    for name in sorted(want_files - got_files):
        problems.append(f"file dropped: {name}")
    if len(got_files) != len(want_files):
        problems.append(f"file count {len(got_files)} != {len(want_files)}")
    # A bundle whose framework links do not resolve is unlaunchable, and that
    # is the exact defect this tool was written for: `Versions/Current -> A`
    # was dropped, leaving `Electron Framework -> Versions/Current/...`
    # pointing at nothing.
    for name, target in got_links.items():
        parent = str(Path(name).parent)
        if not _exists(os.path.normpath(os.path.join(parent, target)),
                       got_links, got_files):
            problems.append(f"dangling symlink: {name} -> {target}")
    return problems


def main(argv: list[str]) -> int:
    check = "--verify" in argv
    args = [a for a in argv if a != "--verify"]
    if len(args) != 2:
        print(__doc__.strip().splitlines()[-1], file=sys.stderr)
        print("usage: mac_zip.py [--verify] <App.app> <out.zip>", file=sys.stderr)
        return 2
    app, dest = Path(args[0]), Path(args[1])
    if not app.is_dir():
        print(f"not a directory: {app}", file=sys.stderr)
        return 2
    links, files, total = build(app, dest)
    size = dest.stat().st_size / 1e6
    print(f"{dest} {size:.1f} MB, {total} entries "
          f"({files} files, {links} symlinks)")
    if not check:
        return 0
    problems = verify(app, dest)
    for p in problems:
        print("VERIFY FAIL:", p, file=sys.stderr)
    if problems:
        return 1
    print(f"verify: ok -- every one of the {links} symlinks (file and "
          f"directory) round-trips, and none dangles")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
