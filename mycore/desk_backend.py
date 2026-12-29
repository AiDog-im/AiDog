"""mycore.desk_backend — unified desktop backend facade + optional DeskDive.

The built-in backend (PowerShell / screencapture / UIA / Quartz) is always
present and remains the default. When the owner installs DeskDive themselves
and verifies its exact binary hash, AiDog can route high-throughput screen
capture through DeskDive while keeping every approval, physical-takeover pause,
window-exclusion rule and fallback in AiDog's own layer.

Public contract:
  * `status()`           honest read model for the console/API/Telegram;
  * `verify()`           fresh probe (no enable);
  * `trust_detected()`   record the exact currently detected SHA256 (explicit
                         owner decision, 0600 local record);
  * `capture()`          capture through the configured backend with automatic
                         built-in fallback on any DeskDive failure;
  * `close_session()`    stop the persistent DeskDive MCP child (disable).
"""
from __future__ import annotations

import os
import shutil
import sys
import time
from pathlib import Path

from . import deskdive
from . import computer_use


def _configured(cfg: dict | None = None) -> str:
    c = cfg if isinstance(cfg, dict) else computer_use.read_settings()
    val = str(c.get("backend") or "builtin")
    return "deskdive" if val == "deskdive" else "builtin"


def status(*, settings: dict | None = None, binary=None, which=None,
           runner=None, state_dir=None, fresh: bool = False,
           sys_platform: str | None = None, machine: str | None = None,
           use_cache: bool = True) -> dict:
    cfg = settings if isinstance(settings, dict) else computer_use.read_settings()
    configured = _configured(cfg)
    pr = deskdive.probe(binary=binary, which=which, runner=runner,
                        state_dir=state_dir, sys_platform=sys_platform,
                        machine=machine, fresh=fresh, use_cache=use_cache)
    verified = bool(pr.get("verified"))
    effective = "deskdive" if configured == "deskdive" and verified else "builtin"
    if not pr.get("installed"):
        state = "missing"
    elif verified:
        state = "enabled" if effective == "deskdive" else "ready"
    elif pr.get("state") == "error":
        state = "error"
    else:
        state = "unverified"
    fallback = configured == "deskdive" and not verified
    why = str(pr.get("reason") or "")
    if fallback and not why:
        why = "DeskDive is not verified; the built-in backend is used"
    sha = str(pr.get("sha256") or "")
    return {
        "ok": True,
        "configured": configured,
        "effective": effective,
        "state": state,
        "fallback": fallback,
        "why": why,
        "installed": bool(pr.get("installed")),
        "verified": verified,
        "pinned": bool(pr.get("pinned")),
        "trusted": bool(pr.get("trusted")),
        "version": str(pr.get("version") or ""),
        "sha256": sha,
        "sha256_short": ("sha256:" + sha[:12]) if sha else "",
        "path": str(pr.get("path") or ""),
        "name": str(pr.get("name") or ""),
        "platform": str(pr.get("platform") or ""),
        "license": deskdive.LICENSE,
        "source": deskdive.SOURCE_URL,
        "known_version": deskdive.PINNED_VERSION,
        "installable": bool(deskdive.pinned_entry(str(pr.get("platform") or ""))),
        "capabilities": ["capture"] if verified else [],
    }


def verify(**kw) -> dict:
    kw.pop("fresh", None)
    return status(fresh=True, **kw)


def trust_detected(*, settings: dict | None = None,
                   state_dir=None, binary=None, which=None, runner=None,
                   sys_platform: str | None = None,
                   machine: str | None = None) -> dict:
    """Explicitly trust the exact hash of the currently detected binary."""
    pr = deskdive.probe(binary=binary, which=which, runner=runner,
                        state_dir=state_dir, sys_platform=sys_platform,
                        machine=machine, fresh=True, use_cache=False)
    if not pr.get("installed") or not pr.get("sha256"):
        return {"ok": False, "error": "DeskDive is not installed",
                "status": status(settings=settings, state_dir=state_dir,
                                 binary=binary, which=which, runner=runner,
                                 sys_platform=sys_platform, machine=machine,
                                 fresh=True, use_cache=False)}
    try:
        row = deskdive.save_trust(pr["sha256"], version=str(pr.get("version") or ""),
                                  path_name=str(pr.get("name") or ""),
                                  state_dir=state_dir)
    except deskdive.DeskDiveError as e:
        return {"ok": False, "error": str(e),
                "status": status(settings=settings, state_dir=state_dir,
                                 fresh=True, use_cache=False)}
    st = status(settings=settings, binary=pr.get("path"), which=which,
                runner=runner, state_dir=state_dir, sys_platform=sys_platform,
                machine=machine, fresh=True, use_cache=False)
    return {"ok": True, "trusted": row, "status": st}


def install(*, platform_key: str | None = None, install_root=None,
            download_fn=None, settings: dict | None = None,
            state_dir=None) -> dict:
    """Explicit user-initiated one-click install of the pinned DeskDive."""
    res = deskdive.install(platform_key=platform_key,
                           install_root=install_root,
                           download_fn=download_fn)
    st = status(settings=settings, binary=res["path"], state_dir=state_dir,
                fresh=True, use_cache=False)
    return {"ok": True, "install": res, "status": st}


def close_session() -> None:
    deskdive.close_sessions()


def _new_path(ext: str) -> Path:
    from . import desktop_input as di
    name = (f"shot-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-"
            f"{int(time.time() * 1000) % 1000}{ext}")
    return di._shots_dir() / name


def _store_observation(obs: dict, path=None) -> dict:
    from . import desktop_input as di
    raw = obs["bytes"]
    mime = obs.get("mime") or "image/jpeg"
    ext = ".jpg" if mime == "image/jpeg" else ".png"
    if path is None:
        out = _new_path(ext)
    else:
        out = Path(path)
        if not out.suffix:
            out = out.with_suffix(ext)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_bytes(raw)
    di._prune_shots()
    return {"ok": True, "path": str(out), "width": obs.get("width"),
            "height": obs.get("height"), "bytes": len(raw),
            "backend": "deskdive", "format": "jpeg" if ext == ".jpg" else "png",
            "mime": mime}


def capture(path=None, *, sys_platform: str | None = None, runner=None,
            which=shutil.which, state_dir=None) -> dict:
    """Capture a screenshot using the configured backend (fallback built-in)."""
    from . import desktop_input as di
    cfg = computer_use.read_settings()
    if _configured(cfg) == "deskdive":
        st = status(settings=cfg, state_dir=state_dir, which=which,
                    runner=runner, sys_platform=sys_platform, use_cache=True)
        if st.get("effective") == "deskdive":
            try:
                obs = deskdive.capture(binary=st.get("path"))
                res = _store_observation(obs, path)
                res["backend_version"] = st.get("version") or ""
                return res
            except Exception as e:  # noqa: BLE001 — always fall back honestly
                sys.stderr.write(
                    f"desk backend deskdive fallback err={type(e).__name__}\n")
                close_session()
    res = di._screenshot_builtin(path=path, sys_platform=sys_platform,
                                 runner=runner, which=which)
    out = dict(res)
    out.setdefault("backend", "builtin")
    out.setdefault("format", "png")
    out.setdefault("mime", "image/png")
    if _configured(cfg) == "deskdive":
        out["fallback"] = True
    return out
