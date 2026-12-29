"""mycore.deskdive — optional DeskDive high-performance desktop backend.

DeskDive (https://github.com/lymvista/DeskDive, MIT OR Apache-2.0) is a native
Rust desktop capture/automation engine. AiDog never downloads, bundles, starts
or updates it: a user who wants the faster capture path installs DeskDive
themselves. This module only discovers that local installation, verifies its
SHA256 against the pinned releases (or an exact-hash trust record the owner
explicitly confirmed), and asks its documented `deskdive mcp` stdio server for
a HUD-free observation through the `desktop_observe` MCP tool.

Trust rules:
  * the binary is hashed BEFORE it is ever executed;
  * a hash that matches a pinned official v0.5.2 build for this platform is
    verified; any other hash is only usable after an explicit local trust
    record binds that exact hash (0600, atomic);
  * editing/replacing the binary changes the hash and invalidates trust;
  * the process receives a minimal allowlisted environment and no AiDog
    credentials; all failure paths are honest exceptions, never a fake image.
"""
from __future__ import annotations

import base64
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import queue
import urllib.request
from pathlib import Path
from typing import Callable

PINNED_VERSION = "0.5.2"
LICENSE = "MIT OR Apache-2.0"
SOURCE_URL = "https://github.com/lymvista/DeskDive"
MAX_IMAGE_BYTES = 24 * 1024 * 1024
DEFAULT_TIMEOUT = 8.0
TRUST_TTL = 0.0  # trust entries do not expire; they are hash-bound

# Official v0.5.2 release assets + extracted binary hashes (verified locally
# against the release SHA256SUMS).
PINS: dict[str, dict[str, dict[str, str]]] = {
    "0.5.2": {
        "windows-x64": {
            "archive": "deskdive-x86_64-pc-windows-msvc.zip",
            "archive_sha256": "87f4403df4c82e10c890abe1c32ebd64fa3e3fb4b57b97002eb52a923bbed8b1",
            "binary_sha256": "96de540863c14b409aa19baa416d54d327b4364c24f34cf6990cf51af9ae289e",
        },
        "macos-arm64": {
            "archive": "deskdive-aarch64-apple-darwin.tar.gz",
            "archive_sha256": "39b7b4b2f4fc6ee54da388e56c8c6b6402d407b6d9d515e7a324ca4485aea660",
            "binary_sha256": "0d6f5c4cbd15a966b28c4ee655887aaac4c98fe873fc2bc8d66335fe2dffdefb",
        },
        "macos-x64": {
            "archive": "deskdive-x86_64-apple-darwin.tar.gz",
            "archive_sha256": "da8342d9b557eac54a4fb33fe9269ab3785e5fabfff35c1ecfdcd38ab3b09b1c",
            "binary_sha256": "1a26f16cbff8dbcf00d913abb5a915cd5453cdbde9e81fb2928c8b64a1fe8cf0",
        },
        "linux-x64": {
            "archive": "deskdive-x86_64-unknown-linux-gnu.tar.gz",
            "archive_sha256": "7d0dbf0ce487d5c3bfec9e60d16b667a182611da053cceac690e192612a143ab",
            "binary_sha256": "0320f9597fde6ab68ec900ec0217d9a8eb98436bac6f1c9a110be427a1b81927",
        },
        "linux-arm64": {
            "archive": "deskdive-aarch64-unknown-linux-gnu.tar.gz",
            "archive_sha256": "77a6618c8ab9582ea781f0b810acf1bae6b96976a5f5be42e274575368e75295",
            "binary_sha256": "d667c62688f17beef99696f106e978795382c0bb45e625f0ddbad131a87ad02f",
        },
    }
}


class DeskDiveError(RuntimeError):
    """An honest, user-visible DeskDive failure/refusal."""


def _platform_key(sys_platform: str | None = None,
                  machine: str | None = None) -> str:
    plat = (sys_platform or sys.platform).lower()
    if machine:
        arch = str(machine).lower()
    elif hasattr(os, "uname"):
        arch = os.uname().machine.lower()
    else:
        arch = os.environ.get("PROCESSOR_ARCHITECTURE", "").lower()
    if plat.startswith("win"):
        return "windows-x64" if arch in ("x86_64", "amd64", "x64", "") \
            else "windows-" + arch
    if plat.startswith("darwin"):
        return "macos-arm64" if arch in ("arm64", "aarch64") else "macos-x64"
    if plat.startswith("linux"):
        if arch in ("aarch64", "arm64"):
            return "linux-arm64"
        return "linux-x64"
    return plat + "-" + (arch or "unknown")


def pinned_binary_sha(platform_key: str) -> str:
    for entry in PINS.values():
        item = entry.get(platform_key)
        if item:
            return str(item.get("binary_sha256") or "")
    return ""


def pinned_entry(platform_key: str) -> dict:
    for version, entry in PINS.items():
        item = entry.get(platform_key)
        if item:
            out = dict(item)
            out["version"] = version
            return out
    return {}


def find_binary(*, which=None, sys_platform: str | None = None) -> Path | None:
    """Locate a user-installed DeskDive binary. Never downloads anything."""
    explicit = (os.environ.get("AIDOG_DESKDIVE_BIN") or "").strip()
    if explicit:
        p = Path(explicit).expanduser()
        return p if p.is_file() else None
    which = which or shutil.which
    names = ["deskdive.exe", "deskdive"] if (sys_platform or sys.platform).lower().startswith("win") \
        else ["deskdive"]
    candidates: list[Path] = []
    if (sys_platform or sys.platform).lower().startswith("win"):
        for env in ("LOCALAPPDATA", "USERPROFILE"):
            base = os.environ.get(env)
            if base:
                candidates.append(Path(base) / "DeskDive" / "bin" / "deskdive.exe")
                candidates.append(Path(base) / ".local" / "bin" / "deskdive.exe")
    else:
        home = Path.home()
        candidates += [home / ".local" / "bin" / "deskdive",
                       Path("/opt/homebrew/bin/deskdive"),
                       Path("/usr/local/bin/deskdive")]
    # PATH lookup last: the user's own install usually lives in a known folder.
    for name in names:
        found = which(name) if which else None
        if found:
            candidates.append(Path(found))
    for cand in candidates:
        try:
            if cand.is_file():
                return cand
        except OSError:
            continue
    return None


def file_sha256(path: str | Path) -> str:
    import hashlib
    h = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                h.update(chunk)
    except OSError:
        raise DeskDiveError("the DeskDive binary could not be read") from None
    return h.hexdigest()


def trust_path(state_dir: str | Path | None = None) -> Path:
    if state_dir is not None:
        base = Path(state_dir)
    else:
        from lib import profile_paths as pp
        base = pp.state_dir(pp.REPO)
    return base / "computer" / "deskdive_trust.json"


def load_trust(state_dir: str | Path | None = None) -> dict:
    p = trust_path(state_dir)
    try:
        doc = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(doc, dict):
        return {}
    entries = doc.get("entries")
    if not isinstance(entries, dict):
        return {}
    out = {}
    for sha, row in entries.items():
        if isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{64}", sha) \
                and isinstance(row, dict):
            out[sha] = row
    return out


def save_trust(sha256: object, *, version: str = "", path_name: str = "",
               state_dir: str | Path | None = None,
               now: float | None = None) -> dict:
    sha = str(sha256 or "").strip().lower()
    if not re.fullmatch(r"[0-9a-f]{64}", sha):
        raise DeskDiveError("trust requires a SHA256 hex digest")
    entries = load_trust(state_dir)
    stamp = time.time() if now is None else float(now)
    row = {"at": round(stamp, 3), "version": str(version or "")[:32],
           "path_name": str(path_name or "")[:80]}
    entries[sha] = row
    p = trust_path(state_dir)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(p.parent, 0o700)
        except OSError:
            pass
        tmp = p.with_name(p.name + f".{os.getpid()}.tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     getattr(os, "O_NOFOLLOW", 0))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(json.dumps({"version": 1, "entries": entries},
                                    ensure_ascii=False, indent=1) + "\n")
            try:
                os.chmod(tmp, 0o600)
            except OSError:
                pass
            os.replace(tmp, p)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        raise DeskDiveError("could not write the local trust record") from None
    _PROBE_CACHE.clear()
    return dict(row, sha256=sha)


_PROBE_CACHE: dict[tuple, tuple[float, dict]] = {}
_PROBE_TTL = 30.0


MAX_ARCHIVE_BYTES = 24 * 1024 * 1024
MAX_BINARY_BYTES = 32 * 1024 * 1024
MAX_HTTP_BYTES = 24 * 1024 * 1024


def release_url(platform_key: str) -> str:
    entry = pinned_entry(platform_key)
    if not entry:
        raise DeskDiveError(f"no pinned DeskDive build for {platform_key}")
    return (f"https://github.com/lymvista/DeskDive/releases/download/"
            f"v{entry['version']}/{entry['archive']}")


_NET_LOCK = threading.Lock()


def _open_prefer_ipv4(req, timeout: float):
    """Open a URL preferring IPv4 addresses.

    On dual-stack Macs a dead IPv6 route can hold the whole socket timeout
    before Python tries the working IPv4 address (measured 2026-12-29: system
    curl -4 downloaded in 2.8 s while urllib timed out at 45 s). Only the
    connect/open phase is wrapped; the patch is restored immediately.
    """
    orig = socket.getaddrinfo

    def prefer_v4(*args, **kwargs):
        rows = orig(*args, **kwargs)
        v4 = [r for r in rows if r[0] == socket.AF_INET]
        return v4 or rows

    with _NET_LOCK:
        socket.getaddrinfo = prefer_v4
        try:
            return urllib.request.urlopen(req, timeout=timeout)
        finally:
            socket.getaddrinfo = orig


def _http_get(url: str, *, timeout: float = 30.0,
              max_bytes: int = MAX_HTTP_BYTES) -> bytes:
    last = None
    for attempt in range(2):
        req = urllib.request.Request(url, headers={"User-Agent": "aidog-desktop"})
        try:
            with _open_prefer_ipv4(req, timeout) as r:
                chunks = []
                size = 0
                while True:
                    chunk = r.read(65536)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise DeskDiveError("DeskDive download is larger than expected")
                    chunks.append(chunk)
                return b"".join(chunks)
        except DeskDiveError:
            raise
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt == 0:
                time.sleep(0.4)
                continue
    raise DeskDiveError(f"could not download DeskDive ({type(last).__name__})") from None


def default_install_path(platform_key: str) -> Path:
    if platform_key.startswith("windows"):
        base = os.environ.get("LOCALAPPDATA") or str(Path.home())
        return Path(base) / "DeskDive" / "bin" / "deskdive.exe"
    return Path.home() / ".local" / "bin" / "deskdive"


def _archive_binary(archive: bytes, platform_key: str) -> bytes:
    name = "deskdive.exe" if platform_key.startswith("windows") else "deskdive"
    if archive[:2] == b"PK":
        import io
        import zipfile
        try:
            with zipfile.ZipFile(io.BytesIO(archive)) as zf:
                matches = [i for i in zf.infolist()
                           if not i.is_dir() and os.path.basename(i.filename) == name]
                if len(matches) != 1:
                    raise DeskDiveError("archive does not contain exactly one DeskDive binary")
                info = matches[0]
                if info.file_size <= 0 or info.file_size > MAX_BINARY_BYTES:
                    raise DeskDiveError("DeskDive binary size is out of range")
                with zf.open(info) as fh:
                    data = fh.read(MAX_BINARY_BYTES + 1)
        except DeskDiveError:
            raise
        except Exception:
            raise DeskDiveError("DeskDive archive could not be unpacked") from None
    else:
        import io
        import tarfile
        try:
            with tarfile.open(fileobj=io.BytesIO(archive), mode="r:gz") as tf:
                matches = [m for m in tf.getmembers()
                           if m.isfile() and os.path.basename(m.name) == name]
                if len(matches) != 1:
                    raise DeskDiveError("archive does not contain exactly one DeskDive binary")
                m = matches[0]
                if m.size <= 0 or m.size > MAX_BINARY_BYTES:
                    raise DeskDiveError("DeskDive binary size is out of range")
                fh = tf.extractfile(m)
                if fh is None:
                    raise DeskDiveError("DeskDive binary could not be read")
                data = fh.read(MAX_BINARY_BYTES + 1)
        except DeskDiveError:
            raise
        except Exception:
            raise DeskDiveError("DeskDive archive could not be unpacked") from None
    if len(data) <= 0 or len(data) > MAX_BINARY_BYTES:
        raise DeskDiveError("DeskDive binary size is out of range")
    return data


def install(*, platform_key: str | None = None, install_root: str | Path | None = None,
            download_fn: Callable | None = None,
            timeout: float = 45.0) -> dict:
    """One-click, user-initiated install of the pinned official DeskDive build.

    Downloads the official release archive for this platform, verifies its
    SHA256 against the pin BEFORE unpacking, extracts only the matching
    binary into a temp sibling, verifies the binary SHA256, and atomically
    places it in the user-local folder. No automatic update is performed by
    any other code path.
    """
    import hashlib as _hashlib
    pk = platform_key or _platform_key()
    entry = pinned_entry(pk)
    if not entry:
        raise DeskDiveError(f"no pinned DeskDive build for {pk}")
    url = release_url(pk)
    raw = download_fn(url) if download_fn is not None else _http_get(url, timeout=timeout)
    if not isinstance(raw, (bytes, bytearray)) or not raw:
        raise DeskDiveError("DeskDive download was empty")
    raw = bytes(raw)
    if len(raw) > MAX_ARCHIVE_BYTES:
        raise DeskDiveError("DeskDive download is larger than expected")
    if _hashlib.sha256(raw).hexdigest() != entry["archive_sha256"]:
        raise DeskDiveError("DeskDive download checksum mismatch")
    bin_data = _archive_binary(raw, pk)
    bin_sha = _hashlib.sha256(bin_data).hexdigest()
    if bin_sha != entry["binary_sha256"]:
        raise DeskDiveError("DeskDive binary checksum mismatch")
    target = Path(install_root) if install_root is not None else default_install_path(pk)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + f".{os.getpid()}.tmp")
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC,
                     getattr(os, "O_NOFOLLOW", 0))
        try:
            with os.fdopen(fd, "wb") as fh:
                fh.write(bin_data)
            try:
                os.chmod(tmp, 0o755)
            except OSError:
                pass
            os.replace(tmp, target)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
    except OSError:
        raise DeskDiveError("could not write the DeskDive binary") from None
    _PROBE_CACHE.clear()
    return {"ok": True, "path": str(target), "version": str(entry["version"]),
            "sha256": bin_sha, "bytes": len(bin_data), "platform": pk}


def _run_version(exe: Path, runner: Callable | None, timeout: float) -> tuple[int, str, str]:
    argv = [str(exe), "--version"]
    if runner is not None:
        try:
            res = runner(argv)
        except TypeError:
            res = runner(argv, None)
        except Exception:
            return 1, "", "runner_failed"
        if isinstance(res, tuple):
            parts = tuple(res) + ("", "", "")
            return int(parts[0] or 0), str(parts[1] or ""), str(parts[2] or "")
        return (int(getattr(res, "returncode", 1) or 0),
                str(getattr(res, "stdout", "") or ""),
                str(getattr(res, "stderr", "") or ""))
    try:
        proc = subprocess.run(argv, capture_output=True, text=True,
                              encoding="utf-8", errors="replace",
                              timeout=timeout, env=_child_env())
        return int(proc.returncode or 0), proc.stdout or "", proc.stderr or ""
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except OSError:
        return 127, "", "unavailable"


def _parse_version(stdout: object) -> str:
    first = next((ln.strip() for ln in str(stdout or "").splitlines()
                  if ln.strip()), "")
    if not first:
        return ""
    m = re.search(r"deskdive\s+v?([0-9][0-9A-Za-z.+-]{0,30})",
                  first, re.IGNORECASE)
    if m:
        return m.group(1)[:32]
    m = re.search(r"\b([0-9]+\.[0-9]+(?:\.[0-9]+)?(?:[-+][0-9A-Za-z.-]{1,20})?)\b",
                  first)
    if m:
        return m.group(1)[:32]
    cleaned = "".join(ch for ch in first if ch.isprintable())[:48]
    return cleaned


def probe(*, binary: str | Path | None = None, which=None, runner=None,
          state_dir: str | Path | None = None,
          sys_platform: str | None = None, machine: str | None = None,
          fresh: bool = False, use_cache: bool = True) -> dict:
    """Inspect the local DeskDive install without executing untrusted bytes."""
    plat = (sys_platform or sys.platform)
    pk = _platform_key(plat, machine)
    base = {
        "installed": False, "path": "", "name": "",
        "sha256": "", "sha256_short": "sha256:",
        "version": "", "pinned": False, "trusted": False,
        "verified": False, "state": "missing", "reason": "",
        "platform": pk, "license": LICENSE, "source": SOURCE_URL,
        "pinned_version": PINNED_VERSION,
    }
    path: Path | None
    if binary is not None:
        cand = Path(binary)
        path = cand if cand.is_file() else None
    else:
        path = find_binary(which=which, sys_platform=plat)
    if path is None:
        base["reason"] = "DeskDive is not installed"
        return base
    try:
        st = path.stat()
        key = (str(path), st.st_mtime_ns, st.st_size, str(trust_path(state_dir)),
               _trust_mtime(state_dir), pk)
    except OSError:
        key = None
    if use_cache and not fresh and key is not None and runner is None:
        hit = _PROBE_CACHE.get(key)
        if hit and hit[0] > time.monotonic():
            return dict(hit[1])
    base.update(installed=True, path=str(path), name=path.name)
    try:
        sha = file_sha256(path)
    except DeskDiveError as e:
        base.update(state="error", reason=str(e))
        return base
    base["sha256"] = sha
    base["sha256_short"] = "sha256:" + sha[:12]
    pin_sha = pinned_binary_sha(pk)
    pinned = bool(pin_sha and sha == pin_sha)
    entries = load_trust(state_dir)
    trusted = sha in entries
    base.update(pinned=pinned, trusted=trusted)
    if not pinned and not trusted:
        base.update(state="unverified",
                    reason="hash is not in the known list; confirm it before use")
        return base
    rc, out, err = _run_version(path, runner, 5.0)
    version = _parse_version(out)
    if rc != 0 or not version:
        msg = (err or out or "no answer").strip().splitlines()[-1:] or [""]
        base.update(state="error",
                    reason="binary did not answer --version: "
                           + str(msg[0])[:100])
        return base
    base.update(version=version, verified=True, state="verified", reason="")
    if use_cache and not fresh and key is not None and runner is None:
        _PROBE_CACHE[key] = (time.monotonic() + _PROBE_TTL, dict(base))
    return base


def _trust_mtime(state_dir: str | Path | None) -> int:
    try:
        return trust_path(state_dir).stat().st_mtime_ns
    except OSError:
        return 0


def _child_env() -> dict:
    """Minimal allowlisted environment — never AiDog credentials."""
    keep = (
        "PATH", "HOME", "USERPROFILE", "USER", "USERNAME", "LOGNAME",
        "SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT",
        "APPDATA", "LOCALAPPDATA", "TEMP", "TMP", "TMPDIR",
        "DISPLAY", "WAYLAND_DISPLAY", "XAUTHORITY", "XDG_RUNTIME_DIR",
        "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP", "DESKDIVE_SESSION",
        "DBUS_SESSION_BUS_ADDRESS", "LANG", "LC_ALL",
    )
    env = {k: v for k, v in os.environ.items() if k in keep}
    env.setdefault("PATH", os.defpath)
    return env


# ------------------------------------------------------- image inspection --
def image_mime_and_size(data: bytes) -> tuple[str, int, int]:
    """Detect PNG/JPEG bytes and return (mime, width, height)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n") and len(data) >= 24 \
            and data[12:16] == b"IHDR":
        return "image/png", int.from_bytes(data[16:20], "big"), \
            int.from_bytes(data[20:24], "big")
    if data.startswith(b"\xff\xd8"):
        i = 2
        n = len(data)
        while i + 4 <= n:
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            if i + 4 > n:
                break
            seg_len = int.from_bytes(data[i + 2:i + 4], "big")
            if seg_len < 2:
                break
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7,
                          0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                if i + 9 > n:
                    break
                h = int.from_bytes(data[i + 5:i + 7], "big")
                w = int.from_bytes(data[i + 7:i + 9], "big")
                if w > 0 and h > 0:
                    return "image/jpeg", w, h
                break
            i += 2 + seg_len
    raise DeskDiveError("DeskDive returned an unsupported image")


# ----------------------------------------------------------- MCP stdio ----
def _default_spawn(argv: list[str], env: dict):
    kwargs = dict(stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                  stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                  errors="replace", bufsize=1, env=env)
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(argv, **kwargs)


class _McpSession:
    def __init__(self, exe: str, timeout: float = DEFAULT_TIMEOUT,
                 spawn: Callable | None = None):
        self.exe = str(exe)
        self.timeout = float(timeout)
        self.spawn = spawn or _default_spawn
        self.proc = None
        self.q: queue.Queue | None = None
        self.reader = None
        self.next_id = 1
        self.lock = threading.Lock()

    def _start_locked(self) -> None:
        self._close_locked()
        try:
            self.proc = self.spawn([self.exe, "mcp", "--headless"], _child_env())
        except OSError:
            raise DeskDiveError("could not start DeskDive") from None
        q: queue.Queue = queue.Queue()
        proc = self.proc

        def read_stdout():
            try:
                for line in proc.stdout:
                    q.put(line)
            except Exception:
                pass
            finally:
                q.put(None)

        self.q = q
        self.reader = threading.Thread(target=read_stdout, daemon=True)
        self.reader.start()
        self.next_id = 1
        init = self._request_locked("initialize", {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "aidog", "version": _aidog_version()},
        })
        if not isinstance(init, dict):
            self._close_locked()
            raise DeskDiveError("DeskDive MCP initialization failed")

    def _close_locked(self) -> None:
        proc, self.proc = self.proc, None
        self.q = None
        if proc is None:
            return
        try:
            if proc.stdin:
                proc.stdin.close()
        except Exception:
            pass
        try:
            proc.terminate()
        except Exception:
            pass
        try:
            proc.wait(timeout=0.6)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    def _request_locked(self, method: str, params: dict) -> dict:
        rid = self.next_id
        self.next_id += 1
        msg = {"jsonrpc": "2.0", "id": rid, "method": method,
               "params": params}
        try:
            self.proc.stdin.write(json.dumps(msg, ensure_ascii=False) + "\n")
            self.proc.stdin.flush()
        except Exception:
            raise DeskDiveError("DeskDive connection closed") from None
        deadline = time.monotonic() + self.timeout
        while True:
            remain = deadline - time.monotonic()
            if remain <= 0:
                raise DeskDiveError("DeskDive did not answer in time")
            try:
                line = self.q.get(timeout=remain)
            except queue.Empty:
                raise DeskDiveError("DeskDive did not answer in time") from None
            if line is None:
                raise DeskDiveError("DeskDive closed its output")
            text = str(line).strip()
            if not text:
                continue
            try:
                doc = json.loads(text)
            except ValueError:
                continue
            if not isinstance(doc, dict) or str(doc.get("id")) != str(rid):
                continue
            if "error" in doc:
                err = doc.get("error")
                msg_text = err.get("message") if isinstance(err, dict) else str(err)
                raise DeskDiveError("DeskDive refused the request: "
                                    + str(msg_text or "error")[:160])
            result = doc.get("result")
            return result if isinstance(result, dict) else {}

    def call_tool(self, name: str, arguments: dict | None = None) -> dict:
        with self.lock:
            if self.proc is None or self.proc.poll() is not None:
                self._start_locked()
            try:
                return self._request_locked(
                    "tools/call", {"name": name,
                                   "arguments": arguments or {}})
            except DeskDiveError:
                self._close_locked()
                raise

    def close(self) -> None:
        with self.lock:
            self._close_locked()


def _aidog_version() -> str:
    try:
        v = Path(__file__).resolve().parent.parent / "VERSION"
        return v.read_text(encoding="utf-8").strip()[:20] or "0"
    except OSError:
        return "0"


_SESSIONS: dict[str, _McpSession] = {}
_SESSIONS_LOCK = threading.Lock()


def _session_for(exe: str, timeout: float = DEFAULT_TIMEOUT,
                 spawn: Callable | None = None) -> _McpSession:
    key = str(exe)
    with _SESSIONS_LOCK:
        sess = _SESSIONS.get(key)
        if sess is None:
            sess = _McpSession(key, timeout=timeout, spawn=spawn)
            _SESSIONS[key] = sess
        return sess


def close_sessions() -> None:
    with _SESSIONS_LOCK:
        sessions = list(_SESSIONS.values())
        _SESSIONS.clear()
    for sess in sessions:
        try:
            sess.close()
        except Exception:
            pass


def _error_text(result: dict) -> str:
    content = result.get("content")
    if isinstance(content, list):
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                txt = str(item.get("text") or "")
                try:
                    doc = json.loads(txt)
                    if isinstance(doc, dict):
                        for k in ("error", "message", "reason", "code"):
                            if doc.get(k):
                                return str(doc.get(k))[:180]
                except ValueError:
                    pass
                return txt[:180] or "DeskDive refused the capture"
    return "DeskDive refused the capture"


def parse_observe_result(result: object) -> dict:
    """Turn the MCP desktop_observe tool result into raw image bytes."""
    if not isinstance(result, dict):
        raise DeskDiveError("DeskDive returned no observation")
    if result.get("isError") is True:
        raise DeskDiveError(_error_text(result))
    content = result.get("content")
    if not isinstance(content, list):
        raise DeskDiveError("DeskDive observation had no content")
    meta: dict = {}
    image_data = ""
    mime = ""
    for item in content:
        if not isinstance(item, dict):
            continue
        kind = item.get("type")
        if kind == "text" and not meta:
            try:
                doc = json.loads(str(item.get("text") or ""))
                if isinstance(doc, dict):
                    meta = doc
            except ValueError:
                pass
        elif kind == "image" and not image_data:
            image_data = str(item.get("data") or "")
            mime = str(item.get("mimeType") or "")
    if not image_data:
        raise DeskDiveError("DeskDive returned no image")
    try:
        raw = base64.b64decode(image_data, validate=True)
    except Exception:
        raise DeskDiveError("DeskDive returned a malformed image") from None
    if not raw or len(raw) > MAX_IMAGE_BYTES:
        raise DeskDiveError("DeskDive image is too large or empty")
    real_mime, width, height = image_mime_and_size(raw)
    if mime and mime not in ("image/jpeg", "image/png"):
        raise DeskDiveError("DeskDive returned an unsupported image type")
    if mime and mime != real_mime:
        mime = real_mime
    return {"bytes": raw, "mime": real_mime, "width": width, "height": height,
            "meta": {k: meta.get(k) for k in ("width", "height", "bounds",
                                               "monitor_id", "observation_id")
                     if k in meta}}


def capture(*, binary: str | Path | None = None, timeout: float = DEFAULT_TIMEOUT,
            spawn: Callable | None = None,
            observe_fn: Callable | None = None) -> dict:
    """Ask the running MCP stdio server for one HUD-free observation."""
    if observe_fn is not None:
        return parse_observe_result(observe_fn())
    if binary is None:
        raise DeskDiveError("DeskDive binary path is required")
    exe = str(binary)
    sess = _session_for(exe, timeout=timeout, spawn=spawn)
    result = sess.call_tool("desktop_observe", {})
    return parse_observe_result(result)


import atexit as _atexit  # noqa: E402
_atexit.register(close_sessions)
