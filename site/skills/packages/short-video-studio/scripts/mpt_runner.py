#!/usr/bin/env python3
"""AiDog short-video-studio runner: a small safe wrapper around the official
MoneyPrinterTurbo project (MIT, harry0703/MoneyPrinterTurbo).

The runner never installs or spends by accident:
  --check       read-only readiness report (no network, no generation)
  --dry-run     show the planned work and missing prerequisites
  --install     allow downloading the pinned official archive (needs uv)
  --confirm-spend  required for real generation; omit and the runner exits 2

Credentials arrive only through environment variables (normally injected by
`aidog secrets shell-env ... --exec`). Values are never printed. The upstream
helper is run with a temporary config backup; persistent config.toml is
restored after the run so API keys do not stay written by this wrapper.
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.request
import zipfile
from pathlib import Path

MPT_VERSION = "v1.3.13"
ARCHIVE_URL = ("https://github.com/harry0703/MoneyPrinterTurbo/archive/"
               f"refs/tags/{MPT_VERSION}.zip")
HELPER_URL = ("https://raw.githubusercontent.com/harry0703/MoneyPrinterTurbo/"
              f"{MPT_VERSION}/docs/skill/mpt_agent.py")
ASPECTS = {"9:16": "portrait", "16:9": "landscape", "1:1": "square"}
TEMPLATES = {
    "knowledge": {"aspect": "9:16", "voice": "zh-CN-XiaoxiaoNeural"},
    "promo": {"aspect": "9:16", "voice": "zh-CN-YunxiNeural"},
    "landscape": {"aspect": "16:9", "voice": "zh-CN-XiaoxiaoNeural"},
    "square": {"aspect": "1:1", "voice": "zh-CN-XiaoxiaoNeural"},
}
KEYLESS_PROVIDERS = {
    "ollama", "rapid_mlx", "litellm", "claude_code", "kimi_code",
    "openai_codex", "openai_chatgpt",
}


def _safe_extract(zf: zipfile.ZipFile, dest: Path) -> None:
    root = dest.resolve()
    for member in zf.infolist():
        target = (root / member.filename).resolve()
        if target != root and root not in target.parents:
            raise RuntimeError("archive contains an unsafe path")
    zf.extractall(dest)


def _find_project_root(folder: Path) -> Path | None:
    if (folder / "cli.py").is_file() and (folder / "config.example.toml").is_file():
        return folder
    for child in sorted(folder.iterdir()):
        if child.is_dir() and (child / "cli.py").is_file() \
                and (child / "config.example.toml").is_file():
            return child
    return None


def _ensure_helper(root: Path, allow_download: bool) -> Path:
    helper = root / "docs" / "skill" / "mpt_agent.py"
    if helper.is_file():
        return helper
    if not allow_download:
        raise RuntimeError("MoneyPrinterTurbo helper missing; rerun with --install after approval")
    helper.parent.mkdir(parents=True, exist_ok=True)
    req = urllib.request.Request(HELPER_URL, headers={"User-Agent": "aidog-short-video-studio"})
    with urllib.request.urlopen(req, timeout=60) as res:
        data = res.read()
    helper.write_bytes(data)
    print(f"[mpt] downloaded official helper for {MPT_VERSION}", flush=True)
    return helper


def _ensure_project(root: Path, allow_install: bool) -> bool:
    root = root.expanduser().resolve()
    if (root / "cli.py").is_file() and (root / "config.example.toml").is_file():
        _ensure_helper(root, allow_install)
        return True
    if not allow_install:
        return False
    if root.exists() and any(root.iterdir()):
        raise RuntimeError(f"install directory is not empty and is not a valid project: {root}")
    if not shutil.which("uv"):
        raise RuntimeError("uv is missing; install uv first (ask the user for approval)")
    root.parent.mkdir(parents=True, exist_ok=True)
    tmp = Path(tempfile.mkdtemp(prefix="aidog-mpt-download-", dir=str(root.parent)))
    try:
        archive = tmp / "mpt.zip"
        print(f"[mpt] downloading MoneyPrinterTurbo {MPT_VERSION} from GitHub", flush=True)
        req = urllib.request.Request(ARCHIVE_URL, headers={"User-Agent": "aidog-short-video-studio"})
        with urllib.request.urlopen(req, timeout=180) as res, archive.open("wb") as fh:
            shutil.copyfileobj(res, fh)
        unpacked = tmp / "unpacked"
        unpacked.mkdir()
        with zipfile.ZipFile(archive) as zf:
            _safe_extract(zf, unpacked)
        project = _find_project_root(unpacked)
        if project is None:
            raise RuntimeError("downloaded archive did not contain a valid MoneyPrinterTurbo project")
        if root.exists():
            root.rmdir()
        shutil.move(str(project), str(root))
        _ensure_helper(root, True)
        print(f"[mpt] project ready at {root}", flush=True)
        return True
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _env_secret(*names: str) -> str:
    for name in names:
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return ""


def _credential_status(provider: str) -> tuple[dict[str, bool], list[str]]:
    pexels = bool(_env_secret("PEXELS_API_KEY", "MPT_PEXELS_API_KEY"))
    llm_needed = provider.lower() not in KEYLESS_PROVIDERS
    llm = bool(_env_secret("MPT_LLM_API_KEY")) if llm_needed else True
    present = {"PEXELS_API_KEY": pexels, "MPT_LLM_API_KEY": llm}
    missing = []
    if not pexels:
        missing.append("PEXELS_API_KEY")
    if not llm:
        missing.append("MPT_LLM_API_KEY")
    return present, missing


def _check(root: Path, provider: str) -> int:
    installed = (root / "cli.py").is_file() and (root / "config.example.toml").is_file()
    helper = (root / "docs" / "skill" / "mpt_agent.py").is_file()
    uv = bool(shutil.which("uv"))
    py_ok = sys.version_info >= (3, 11)
    present, missing = _credential_status(provider)
    views = {
        "root": str(root),
        "python": f"{sys.version_info.major}.{sys.version_info.minor}",
        "python_ok": py_ok,
        "uv": uv,
        "installed": installed,
        "helper": helper,
        "provider": provider,
        "credentials": {k: ("set" if v else "missing") for k, v in present.items()},
        "missing": missing,
    }
    print("AIDOG_MPT_CHECK " + " ".join(
        f"{k}={str(v).lower() if isinstance(v, bool) else v}"
        for k, v in views.items() if k != "credentials"))
    print("AIDOG_MPT_CREDENTIALS " + " ".join(
        f"{k}={v}" for k, v in views["credentials"].items()))
    if not installed or not helper:
        print("AIDOG_MPT_NEEDS install", flush=True)
        return 10
    if not uv or not py_ok:
        print("AIDOG_MPT_NEEDS uv/python-3.11+", flush=True)
        return 10
    if missing:
        print("AIDOG_MPT_NEEDS " + ",".join(missing), flush=True)
        return 10
    print("AIDOG_MPT_READY", flush=True)
    return 0


def _scrub(text: str, secrets: list[str]) -> str:
    out = text
    for value in secrets:
        if len(value) >= 4:
            out = out.replace(value, "[redacted]")
    return out


def _run_subject(root: Path, helper: Path, args: argparse.Namespace, subject: str,
                 out_dir: Path, secrets: list[str]) -> tuple[list[Path], str | None]:
    config_path = root / "config.toml"
    if config_path.is_file():
        backup = config_path.read_bytes()
        backup_mode = config_path.stat().st_mode & 0o777
    else:
        backup = None
        backup_mode = 0o600
    env = os.environ.copy()
    pexels = _env_secret("PEXELS_API_KEY", "MPT_PEXELS_API_KEY")
    llm = _env_secret("MPT_LLM_API_KEY")
    if pexels:
        env["MPT_PEXELS_API_KEY"] = pexels
    if llm:
        env["MPT_LLM_API_KEY"] = llm
    env["MPT_LLM_PROVIDER"] = args.provider
    if args.model:
        env["MPT_LLM_MODEL_NAME"] = args.model
    if args.base_url:
        env["MPT_LLM_BASE_URL"] = args.base_url
    cli_args = ["--video-aspect", ASPECTS[args.aspect]]
    if args.voice:
        cli_args += ["--voice-name", args.voice]
    if args.language:
        cli_args += ["--video-language", args.language]
    if args.clip_duration:
        cli_args += ["--video-clip-duration", str(args.clip_duration)]
    if args.script:
        cli_args += ["--video-script", args.script]
    cmd = [sys.executable, str(helper), "--root", str(root), "--subject", subject, "--", *cli_args]
    timed_out = False
    proc = None
    try:
        proc = subprocess.run(cmd, cwd=str(root), env=env, capture_output=True,
                              text=True, encoding="utf-8", errors="replace",
                              timeout=args.timeout)
    except subprocess.TimeoutExpired:
        timed_out = True
    finally:
        try:
            if backup is not None:
                config_path.write_bytes(backup)
                try:
                    os.chmod(config_path, backup_mode)
                except OSError:
                    pass
            elif config_path.exists():
                config_path.unlink()
        except OSError:
            print("[mpt] warning: could not restore config.toml", flush=True)
    if timed_out:
        return [], "generation timed out"
    output = _scrub((proc.stdout or "") + "\n" + (proc.stderr or ""), secrets)
    if proc.returncode != 0:
        tail = "\n".join(output.splitlines()[-25:])
        return [], f"generation failed (rc={proc.returncode})\n{tail}"
    video_paths: list[Path] = []
    for line in output.splitlines():
        if line.startswith("VIDEO_FILE="):
            p = Path(line.split("=", 1)[1].strip())
            if p.is_file() and p.stat().st_size > 0:
                video_paths.append(p)
    if not video_paths:
        tail = "\n".join(output.splitlines()[-25:])
        return [], f"generation finished without a valid MP4\n{tail}"
    out_dir.mkdir(parents=True, exist_ok=True)
    saved = []
    stamp = time.strftime("%Y%m%d-%H%M%S")
    for idx, src in enumerate(video_paths, 1):
        dst = out_dir / f"short-video-{stamp}-{idx}-{src.name}"
        if dst.exists():
            dst = out_dir / f"short-video-{stamp}-{idx}-{time.time_ns()}-{src.name}"
        shutil.copy2(src, dst)
        saved.append(dst.resolve())
        print(f"AIDOG_VIDEO_FILE={dst.resolve()}", flush=True)
    return saved, None


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="AiDog short-video-studio runner")
    ap.add_argument("--subject", action="append", default=[], help="video topic or script prompt (repeat for batch)")
    ap.add_argument("--subjects-file", default="", help="file with one topic per line (batch)")
    ap.add_argument("--script", default="", help="prepared script text")
    ap.add_argument("--aspect", choices=sorted(ASPECTS), default=None)
    ap.add_argument("--template", choices=sorted(TEMPLATES), default="")
    ap.add_argument("--voice", default=None, help="Edge TTS voice or no-voice")
    ap.add_argument("--no-voice", action="store_true")
    ap.add_argument("--language", default="", help="script language, e.g. zh-CN or en-US")
    ap.add_argument("--clip-duration", type=float, default=None)
    ap.add_argument("--provider", default=os.environ.get("MPT_LLM_PROVIDER", "") or "openai")
    ap.add_argument("--model", default="")
    ap.add_argument("--base-url", default="")
    ap.add_argument("--root", default=os.environ.get("AIDOG_MPT_DIR", "") or str(Path.home() / "MoneyPrinterTurbo"))
    ap.add_argument("--out-dir", default=os.environ.get("AIDOG_MPT_OUT", "") or str(Path.home() / "AiDogVideos"))
    ap.add_argument("--timeout", type=int, default=1800)
    ap.add_argument("--check", action="store_true")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--install", action="store_true")
    ap.add_argument("--confirm-spend", action="store_true")
    return ap


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.template:
        tpl = TEMPLATES[args.template]
        if args.aspect is None:
            args.aspect = tpl["aspect"]
        if args.voice is None and not args.no_voice:
            args.voice = tpl["voice"]
    if args.aspect is None:
        args.aspect = "9:16"
    if args.no_voice:
        args.voice = "no-voice"
    elif args.voice is None:
        args.voice = "zh-CN-XiaoxiaoNeural"
    root = Path(args.root).expanduser().resolve()
    out_dir = Path(args.out_dir).expanduser().resolve()
    subjects = [s.strip() for s in args.subject if s.strip()]
    if args.subjects_file:
        try:
            for line in Path(args.subjects_file).read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line and not line.startswith("#"):
                    subjects.append(line)
        except OSError as exc:
            print(f"MPT_ERROR could not read subjects file: {type(exc).__name__}", flush=True)
            return 1
    if args.script and not subjects:
        subjects = [" ".join(args.script.split())[:80]]
    if args.check and not args.install:
        return _check(root, args.provider)
    if args.install:
        try:
            _ensure_project(root, True)
        except Exception as exc:
            print(f"MPT_NEEDS_UV_OR_INSTALL {type(exc).__name__}: {exc}", flush=True)
            return 10
        if not subjects:
            return _check(root, args.provider)
    present, missing = _credential_status(args.provider)
    if args.dry_run:
        print("AIDOG_MPT_PLAN " + " | ".join([
            f"root={root}", f"topics={len(subjects)}", f"aspect={args.aspect}",
            f"voice={args.voice}", f"provider={args.provider}",
            f"out={out_dir}",
            "credentials=" + ",".join(f"{k}:{'set' if v else 'missing'}" for k, v in present.items()),
        ]), flush=True)
        if not (root / "cli.py").is_file():
            print("AIDOG_MPT_NEEDS install (ask user; then --install)", flush=True)
            return 10
        if not shutil.which("uv"):
            print("AIDOG_MPT_NEEDS uv", flush=True)
            return 10
        if missing:
            print("AIDOG_MPT_MISSING_CREDENTIALS " + ",".join(missing), flush=True)
            return 10
        return 0
    if not args.confirm_spend:
        print("MPT_CONFIRM_REQUIRED ask the user before generating (then add --confirm-spend)", flush=True)
        return 2
    if not subjects:
        print("MPT_ERROR provide --subject or a subjects file", flush=True)
        return 2
    try:
        if not _ensure_project(root, args.install):
            print("AIDOG_MPT_NEEDS install (ask user; then rerun with --install)", flush=True)
            return 10
    except Exception as exc:
        print(f"MPT_NEEDS_UV_OR_INSTALL {type(exc).__name__}: {exc}", flush=True)
        return 10
    helper = root / "docs" / "skill" / "mpt_agent.py"
    if not shutil.which("uv"):
        print("MPT_NEEDS_UV install uv first (ask user for approval)", flush=True)
        return 10
    if missing:
        print("MPT_MISSING_CREDENTIALS " + ",".join(missing), flush=True)
        return 10
    secrets = [v for v in (os.environ.get("PEXELS_API_KEY", ""), os.environ.get("MPT_PEXELS_API_KEY", ""),
                           os.environ.get("MPT_LLM_API_KEY", "")) if v]
    failures = 0
    for i, subject in enumerate(subjects, 1):
        print(f"[mpt] ({i}/{len(subjects)}) generating: {subject[:80]}", flush=True)
        saved, err = _run_subject(root, helper, args, subject, out_dir, secrets)
        if err:
            failures += 1
            print(f"MPT_SUBJECT_ERROR subject={i} error={err}", flush=True)
            continue
        for p in saved:
            print(f"AIDOG_VIDEO_READY path={p} bytes={p.stat().st_size} aspect={args.aspect}".replace("\n", " "), flush=True)
    print(f"AIDOG_VIDEO_DONE total={len(subjects)} ok={len(subjects)-failures} failed={failures} out_dir={out_dir}", flush=True)
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
