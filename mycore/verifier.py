"""mycore.verifier — one honest result verifier for generated products (P0).

A task is not "done" because a tool returned text; it is done when the file on
disk passes measured checks. This module is the single verifier used by the
`verify_result` tool, the desk HTTP routes, the media pipeline and the mission
finish gate:

  * exists / regular file / size bounds
  * container magic for the formats this product generates (PDF, XLSX, SVG,
    HTML, PNG/JPEG, MP4, audio) — checked from bytes, not from the extension
  * optional SHA-256 pin, duration window, required audio/subtitle streams
  * a small output ledger so a mission can fail-closed when a deliverable
    produced during the mission no longer verifies

English-only source (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
import zipfile
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402

OUTPUTS_FILE = "outputs.json"
OUTPUTS_KEEP = 64
MAX_BYTES = 512 * 1024 * 1024


class VerifyError(Exception):
    """A shape refusal (bad expectation), shown verbatim."""


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def sniff_kind(path: Path) -> str:
    """Measured format from the first bytes (+ suffix for ZIP containers)."""
    suffix = path.suffix.lower()
    try:
        with path.open("rb") as fh:
            head = fh.read(512)
    except OSError:
        return "unknown"
    if head.startswith(b"%PDF-"):
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head.startswith(b"GIF87a") or head.startswith(b"GIF89a"):
        return "gif"
    if head.startswith(b"RIFF") and head[8:12] == b"WAVE":
        return "wav"
    if head.startswith(b"ID3") or (len(head) > 2 and head[0] == 0xFF
                                   and head[1] in (0xFB, 0xF3, 0xF2)):
        return "mp3"
    if head.startswith(b"fLaC"):
        return "flac"
    if head.startswith(b"OggS"):
        return "ogg"
    if len(head) >= 12 and head[4:8] == b"ftyp":
        return "mp4"
    if head.startswith(b"PK\x03\x04"):
        if suffix == ".xlsx":
            try:
                with zipfile.ZipFile(path) as zf:
                    if "xl/workbook.xml" in zf.namelist():
                        return "xlsx"
            except (OSError, zipfile.BadZipFile):
                return "corrupt-zip"
        return "zip"
    text = head.lstrip().lower()
    if text.startswith(b"<!doctype html") or b"<html" in text[:200]:
        return "html"
    if text.startswith(b"<svg") or (text.startswith(b"<?xml")
                                    and b"<svg" in head):
        return "svg"
    if suffix == ".csv":
        return "csv"
    if suffix in (".txt", ".md"):
        return "text"
    return "unknown"


def verify(path: str | Path, expect: dict | None = None, *,
           prober=None) -> dict:
    """Verify one artifact and return a structured report (never raises for
    a missing/invalid file — raises only for a malformed expectation)."""
    if expect is None:
        expect = {}
    if not isinstance(expect, dict):
        raise VerifyError("expect must be an object")
    expect = dict(expect)
    known = {"kind", "min_bytes", "max_bytes", "sha256", "duration_min",
             "duration_max", "expect_audio", "expect_subtitles",
             "expect_video", "content_contains"}
    unknown = sorted(set(expect) - known)
    if unknown:
        raise VerifyError("unknown expectation key(s): " + ", ".join(unknown))
    p = Path(str(path or ""))
    checks: list[dict] = []

    def add(name: str, ok: bool, detail: str = "") -> None:
        checks.append({"name": name, "ok": bool(ok), "detail": detail})

    exists = p.is_file()
    add("exists", exists, "" if exists else f"not a file: {p.name}")
    if not exists:
        return {"ok": False, "path": str(p), "checks": checks, "kind": "",
                "size": 0, "sha256": "", "failures": ["exists"]}
    size = p.stat().st_size
    add("non_empty", size > 0, f"{size} bytes")
    min_b = int(expect.get("min_bytes") or 0)
    max_b = int(expect.get("max_bytes") or MAX_BYTES)
    add("min_bytes", size >= min_b, f"{size} >= {min_b}")
    add("max_bytes", size <= max_b, f"{size} <= {max_b}")
    kind = sniff_kind(p)
    want_kind = str(expect.get("kind") or "").strip().lower()
    if want_kind in ("jpeg", "jpg"):
        want_kind = "jpeg"
    if want_kind in ("mp4", "video"):
        want_kind = "mp4"
    if want_kind and want_kind not in ("any", "file"):
        ok_kind = kind == want_kind or (want_kind == "csv"
                                        and kind in ("csv", "text")) \
            or (want_kind == "md" and kind in ("text", "md", "unknown"))
        add("kind", ok_kind, f"measured {kind}, expected {want_kind}")
    else:
        add("kind", kind != "unknown" and kind != "corrupt-zip", f"measured {kind}")
    digest = _sha256(p)
    want_sha = str(expect.get("sha256") or "").strip().lower()
    if want_sha:
        add("sha256", digest == want_sha, digest[:16])
    contains = expect.get("content_contains")
    if contains is not None:
        try:
            blob = p.read_bytes().decode("utf-8", "replace")
        except OSError:
            blob = ""
        ok_c = isinstance(contains, str) and contains in blob
        add("content_contains", ok_c, "text not found" if not ok_c else "")
    if expect.get("expect_audio") or expect.get("expect_subtitles") \
            or expect.get("expect_video") or "duration_min" in expect \
            or "duration_max" in expect:
        try:
            from . import media  # local import to keep verifier light
            facts = media.probe(p, runner=prober)
            if expect.get("expect_video"):
                add("video_stream", bool(facts.get("video")),
                    str(facts.get("streams")))
            if expect.get("expect_audio"):
                add("audio_stream", bool(facts.get("audio")),
                    str(facts.get("streams")))
            if expect.get("expect_subtitles"):
                add("subtitle_stream", bool(facts.get("subtitle")),
                    str(facts.get("streams")))
            dur = float(facts.get("duration") or 0)
            if "duration_min" in expect:
                lo = float(expect["duration_min"])
                add("duration_min", dur >= lo, f"{dur:.2f} >= {lo}")
            if "duration_max" in expect:
                hi = float(expect["duration_max"])
                add("duration_max", dur <= hi, f"{dur:.2f} <= {hi}")
        except media.MediaError as e:
            add("media_probe", False, str(e))
    failures = [c["name"] for c in checks if not c["ok"]]
    return {"ok": not failures, "path": str(p), "kind": kind, "size": size,
            "sha256": digest, "checks": checks, "failures": failures}


# ------------------------------------------------------------- ledger ----
def _ledger_path() -> Path:
    return pp.state_dir(REPO) / "desk" / OUTPUTS_FILE


def load_outputs() -> list[dict]:
    try:
        doc = json.loads(_ledger_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    if not isinstance(doc, list):
        return []
    return [r for r in doc if isinstance(r, dict) and r.get("path")]


def record_output(path: str | Path, kind: str = "", *,
                  source: str = "", meta: dict | None = None) -> dict:
    """Append one generated artifact to the bounded output ledger."""
    p = Path(str(path))
    row = {"ts": round(time.time(), 3), "path": str(p), "kind": kind or
           (sniff_kind(p) if p.is_file() else ""),
           "bytes": p.stat().st_size if p.is_file() else 0,
           "source": source}
    if isinstance(meta, dict):
        row["meta"] = {k: meta[k] for k in ("renderer", "duration", "images",
                                            "sheets", "rows")
                       if k in meta}
    rows = [r for r in load_outputs() if r.get("path") != str(p)]
    rows.insert(0, row)
    path_l = _ledger_path()
    try:
        path_l.parent.mkdir(parents=True, exist_ok=True)
        tmp = path_l.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(rows[:OUTPUTS_KEEP], ensure_ascii=False,
                                  indent=1) + "\n", encoding="utf-8")
        os.replace(tmp, path_l)
    except OSError:
        pass
    return row


def verify_recent(since_ts: float) -> dict:
    """Re-verify every ledger artifact recorded at/after `since_ts`.

    Used by the mission finish gate: a mission whose produced file is gone,
    empty or corrupt is not finished silently."""
    rows = [r for r in load_outputs()
            if float(r.get("ts") or 0) >= float(since_ts or 0)]
    results = []
    for r in rows:
        report = verify(r.get("path"), {"kind": r.get("kind") or ""}
                        if r.get("kind") else None)
        results.append({"path": r.get("path"), "ok": report["ok"],
                        "failures": report["failures"]})
    bad = [r for r in results if not r["ok"]]
    return {"ok": not bad, "checked": len(results), "failed": bad,
            "results": results}


def tool_report(path: object, expect: dict | None = None) -> str:
    """Human-readable answer for the `verify_result` tool."""
    report = verify(path, expect)
    lines = [("OK" if report["ok"] else "FAILED") + f" — {report['path']}",
             f"kind: {report['kind'] or 'unknown'} · size: {report['size']} B"
             + (f" · sha256: {report['sha256'][:16]}…" if report["sha256"] else "")]
    for c in report["checks"]:
        if not c["ok"] or c["name"] in ("kind", "min_bytes", "max_bytes"):
            lines.append(("  pass " if c["ok"] else "  FAIL ")
                         + c["name"] + (f": {c['detail']}" if c["detail"] else ""))
    if report["failures"]:
        lines.append("failed checks: " + ", ".join(report["failures"]))
    return "\n".join(lines)
