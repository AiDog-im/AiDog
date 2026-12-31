#!/usr/bin/env python3
"""Install the reproducible voice runtime into a portable interpreter.

The portable folder is a green build: its interpreter starts isolated, so the
voice engines must live inside `<runtime>/.../site-packages`. This script is
the one place that prepares them for a target platform (architecture-aware
wheels), so cutting a release never depends on a hand-edited /tmp runtime.

Targets:
  linux-x64      manylinux x86_64
  macos-arm64    macOS 11+ arm64
  macos-x64      macOS 10.9+ x86_64 (newest compatible wheel selected)
  windows-x64    win_amd64

Run:
  python3 deploy/portable/voice_runtime.py --runtime /tmp/rt-macos --target macos-arm64
"""
from __future__ import annotations

import argparse
import subprocess
import sys
from pathlib import Path

# Pinned versions tested together on macOS arm64 (0.5.190):
#   edge-tts 7.4.3      online speech synthesis fallback via `python -m edge_tts`
#                       (7.2.7 answered 403 from the Bing endpoint on Windows)
#   sherpa-onnx 2.0.4   local SenseVoice inference
#   numpy 2.2.6         audio tensors
#   av 14.1.0           audio decode/resample for /api/stt (PyAV)
PACKAGES = (
    "edge-tts==7.4.3",
    "sherpa-onnx==2.0.4",
    "numpy==2.2.6",
    "av==14.1.0",
)

TARGETS = {
    "linux-x64": ("manylinux2014_x86_64", "manylinux_2_17_x86_64"),
    "macos-arm64": ("macosx_11_0_arm64",),
    "macos-x64": ("macosx_10_9_x86_64", "macosx_10_15_x86_64",
                  "macosx_11_0_x86_64"),
    "windows-x64": ("win_amd64",),
}

EXPECTED = ("edge_tts", "sherpa_onnx", "numpy", "av")


def runtime_site_packages(runtime: Path) -> Path:
    """Where this portable interpreter's third-party packages live."""
    if (runtime / "python.exe").is_file() or (runtime / "Lib").is_dir():
        return runtime / "Lib" / "site-packages"
    return runtime / "lib" / "python3.12" / "site-packages"


def target_for_name(name: str) -> str:
    """Derive the wheel target from a portable build's --name."""
    low = str(name or "").lower()
    if "windows" in low:
        return "windows-x64"
    if "macos-x64" in low:
        return "macos-x64"
    if "macos" in low:
        return "macos-arm64"
    if "linux" in low:
        return "linux-x64"
    raise ValueError(f"cannot derive a voice target from name {name!r}")


def install(runtime: Path, target: str) -> Path:
    """pip-install the pinned wheels for `target` into `runtime`."""
    if target not in TARGETS:
        raise SystemExit(f"unknown voice target {target!r}; expected one of "
                         + ", ".join(sorted(TARGETS)))
    runtime = Path(runtime)
    if not runtime.is_dir():
        raise SystemExit(f"runtime directory not found: {runtime}")
    dest = runtime_site_packages(runtime)
    dest.mkdir(parents=True, exist_ok=True)
    cmd = [
        sys.executable, "-m", "pip", "install", "--no-compile", "--upgrade",
        "--target", str(dest), "--only-binary=:all:",
        "--python-version", "3.12", "--implementation", "cp", "--abi", "cp312",
    ]
    for plat in TARGETS[target]:
        cmd += ["--platform", plat]
    cmd += list(PACKAGES)
    proc = subprocess.run(cmd)
    if proc.returncode != 0:
        raise SystemExit(proc.returncode)
    missing = [name for name in EXPECTED if not (dest / name).exists()]
    if missing:
        raise SystemExit("voice runtime incomplete: missing " + ", ".join(missing))
    print(f"voice runtime ready: {target} -> {dest}")
    return dest


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="voice_runtime.py",
                                 description="Install reproducible voice wheels "
                                             "into a portable runtime")
    ap.add_argument("--runtime", required=True, help="prepared runtime dir")
    ap.add_argument("--target", required=True, choices=tuple(TARGETS))
    args = ap.parse_args(argv)
    install(Path(args.runtime), args.target)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
