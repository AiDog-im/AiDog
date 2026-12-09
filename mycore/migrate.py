"""mycore.migrate — bring another agent's memory and skills into this product.

Owner-facing promise (and the code that enforces it): the SOURCE IS READ-ONLY,
and we open exactly five file names — ``MEMORY.md``, ``USER.md``, ``SOUL.md``,
``AGENTS.md`` and ``SKILL.md``. Configuration files are never opened, so no
credential value can be read, logged or echoed: that is a property of the
whitelist, not a promise in a document.

Two destination layers, both already owned by this product:

  * memory   -> ``<repo>/data/imported/<label>-<stamp>/`` (gitignored runtime
                state, reachable by the ``read_file`` / ``grep`` tools). The
                text is filtered through the suppression ledger first, so a
                section the owner forgot never comes back through an import.
  * skills   -> ``<repo>/data/skills/<slug>/SKILL.md`` — the SAME user-installed
                layer the one-click installer writes (``lib.skill_route``
                already routes it). A skill is written only when its body is
                free of secret shapes, the slug is free, and no root already
                answers to that slug.

Rules that shape every branch:

  * ``scan()`` writes nothing. ``apply()`` writes only inside those two roots.
  * A secret shape (assignment, provider key, private key, bearer token) BLOCKS
    the file: the rule id is reported, the value never is. Every other lint
    finding (machine path, bot handle, long description) is normalized and
    reported as a note — the owner's own local text is not contraband.
  * Symlinks are refused, sizes are capped, the walk is bounded, and nothing
    touches the network.

Stdlib only; English comments (repo i18n policy).
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from pathlib import Path

from lib import skill_route

from . import evolution

REPO = Path(__file__).resolve().parent.parent

MEMORY_NAMES = ("MEMORY.md", "USER.md")
PERSONA_NAMES = ("SOUL.md", "AGENTS.md")
SKILL_NAME = "SKILL.md"
MEMORY_SUBDIRS = ("", "memories", "memory")
SKILL_SUBDIRS = ("skills",)

MAX_SKILLS = 40                 # one import run never stages a catalog
MAX_FILE_BYTES = 512 * 1024     # one source file
MAX_TOTAL_BYTES = 4 * 1024 * 1024
MAX_WALK = 400                  # directory entries inspected per level
MAX_TRIED_SHOWN = 6             # refusals name a few candidates, not the home

# The only lint rules that BLOCK. Everything else is normalized/reported: these
# four mean "a credential value is on the page", so the value must not land in
# our store (and must not be echoed into a report either).
SECRET_RULES = frozenset({"secret-assignment", "secret-shape", "private-key",
                          "bearer"})

_FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.S)
_FM_LINE = re.compile(r"^(name|description):\s*(.*)$")
_NON_SLUG = re.compile(r"[^a-z0-9]+")


# ------------------------------------------------------------------ paths ---
def imported_root(repo: Path | str = REPO) -> Path:
    return Path(repo) / "data" / "imported"


def skills_root(repo: Path | str = REPO) -> Path:
    return Path(repo) / "data" / "skills"


def slugify(value: str, limit: int = 64) -> str:
    """Deterministic slug for a label or skill name (never an empty string)."""
    s = _NON_SLUG.sub("-", str(value or "").strip().lower()).strip("-")
    s = s[:limit].strip("-")
    return s or "imported"


def _label(path: Path) -> str:
    name = Path(path).name.strip(".")
    return slugify(name or "workspace", 40)


def _stamp(now: float | None) -> str:
    ts = time.time() if now is None else now
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime(ts))


def _sha12(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()[:12]


# --------------------------------------------------------------- resolve ----
def _home(home: Path | str | None) -> Path:
    if home is not None:
        return Path(home).expanduser()
    return Path(os.path.expanduser("~"))


def _looks_like_path(target: str) -> bool:
    return (target.startswith("~") or target.startswith(".") or
            os.sep in target or (os.altsep is not None and os.altsep in target))


def resolve(target: str = "auto", *, home: Path | str | None = None) -> dict:
    """Turn a ``--from`` value into one workspace directory.

    ``auto``      the AIDOG_IMPORT_HOME override, else the first sibling
                  workspace found under the owner's home directory
    ``<path>``    an explicit directory (``~``, relative or absolute)
    ``<word>``    a bare word: ``~/.<word>``, then ``~/<word>``,
                  then ``~/.config/<word>``

    -> {"ok": True, "path", "label", "kind"} or
       {"ok": False, "error", "tried"} with human-readable candidates.
    """
    raw = (target or "auto").strip()
    home_dir = _home(home)
    if raw.lower() in ("", "auto"):
        env = os.environ.get("AIDOG_IMPORT_HOME", "").strip()
        cands: list[Path] = [Path(env).expanduser()] if env else []
        cands += _sibling_candidates(home_dir)
        tried: list[str] = []
        for cand in cands:
            shown = _display(cand, home_dir)
            tried.append(shown)
            if cand.is_dir() and _detect(_probe(cand)):
                return {"ok": True, "path": str(cand), "label": _label(cand),
                        "kind": "auto"}
        return {"ok": False, "error": "no workspace found",
                "tried": tried[:MAX_TRIED_SHOWN]}
    if _looks_like_path(raw):
        cand = Path(raw).expanduser()
        # A relative path means what it means from the caller's cwd; the
        # console's cwd is not guaranteed to be the install root, so the repo
        # folder is the second (and only) fallback — never a guess.
        cands = [cand] if cand.is_absolute() else [cand, Path(REPO) / cand]
        for option in cands:
            try:
                if option.is_dir():
                    return {"ok": True, "path": str(option),
                            "label": _label(option), "kind": "path"}
            except OSError:
                continue
        return {"ok": False, "error": "directory not found",
                "tried": [_display(c, home_dir) for c in cands]}
    tried = []
    for cand in (home_dir / ("." + raw), home_dir / raw,
                 home_dir / ".config" / raw):
        tried.append(_display(cand, home_dir))
        if cand.is_dir() and _detect(_probe(cand)):
            return {"ok": True, "path": str(cand), "label": _label(cand),
                    "kind": "sibling"}
    return {"ok": False, "error": "no workspace found",
            "tried": tried[:MAX_TRIED_SHOWN]}


def _display(path: Path, home: Path) -> str:
    """Shorten the owner's own home prefix to `~` (never a machine path)."""
    try:
        rel = Path(path).expanduser().relative_to(home)
        return "~/" + str(rel) if str(rel) != "." else "~"
    except (ValueError, OSError):
        return str(path)


def _sibling_candidates(home: Path) -> list[Path]:
    """Home entries that could hold another agent's workspace, common first."""
    out: list[Path] = []
    try:
        entries = sorted(home.iterdir())
    except OSError:
        return out
    for entry in entries[:MAX_WALK]:
        try:
            if not entry.is_dir() or entry.is_symlink():
                continue
        except OSError:
            continue
        name = entry.name.lower()
        if name in ("node_modules", "site-packages", "__pycache__"):
            continue
        out.append(entry)
    return out


# ------------------------------------------------------------------ probe ---
def _read_text(path: Path) -> tuple[str | None, str]:
    """Bounded, symlink-safe read. -> (text, "") or (None, rule)."""
    try:
        st = path.lstat()
    except OSError:
        return None, "io"
    if stat.S_ISLNK(st.st_mode):
        return None, "symlink"
    if not stat.S_ISREG(st.st_mode):
        return None, "not-a-file"
    if st.st_size > MAX_FILE_BYTES:
        return None, "size-cap"
    try:
        data = path.read_bytes()
    except OSError:
        return None, "io"
    try:
        return data.decode("utf-8"), ""
    except UnicodeDecodeError:
        return None, "encoding"


def _probe(root: Path) -> dict:
    """Whitelisted shapes only: the five names, two sub-directory spellings."""
    memory: list[tuple[str, Path]] = []
    persona: list[tuple[str, Path]] = []
    skills: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    for sub in MEMORY_SUBDIRS:
        base = root / sub if sub else root
        for name, bucket in ((MEMORY_NAMES, memory), (PERSONA_NAMES, persona)):
            for fname in name:
                p = base / fname
                try:
                    if not p.is_file():
                        continue
                except OSError:
                    continue
                if p in seen:
                    continue
                seen.add(p)
                rel = f"{sub}/{fname}" if sub else fname
                bucket.append((rel, p))
    for sub in SKILL_SUBDIRS:
        base = root / sub
        try:
            children = sorted(base.iterdir())
        except OSError:
            continue
        for child in children[:MAX_WALK]:
            try:
                if child.is_symlink() or not child.is_dir():
                    continue
            except OSError:
                continue
            direct = child / SKILL_NAME
            if _is_file(direct):
                skills.append((child.name, direct))
                continue
            try:
                grands = sorted(child.iterdir())
            except OSError:
                continue
            for grand in grands[:MAX_WALK]:
                try:
                    if grand.is_symlink() or not grand.is_dir():
                        continue
                except OSError:
                    continue
                deep = grand / SKILL_NAME
                if _is_file(deep):
                    skills.append((f"{child.name}/{grand.name}", deep))
            if len(skills) >= MAX_SKILLS:
                break
    return {"memory": memory, "persona": persona, "skills": skills[:MAX_SKILLS]}


def _is_file(path: Path) -> bool:
    try:
        return path.is_file()
    except OSError:
        return False


def _detect(probe: dict) -> bool:
    return bool(probe["memory"] or probe["persona"] or probe["skills"])


# ------------------------------------------------------------------ skills --
def parse_skill(text: str, fallback_name: str) -> dict:
    """Split a SKILL.md into (name, description, body) without trusting it."""
    name, desc, body = str(fallback_name or "").strip(), "", text or ""
    m = _FRONTMATTER.match(body)
    if m:
        head, body = m.group(1), m.group(2)
        for line in head.splitlines():
            mm = _FM_LINE.match(line.strip())
            if not mm:
                continue
            key, val = mm.group(1), mm.group(2).strip().strip("'\"")
            if key == "name" and val:
                name = val
            elif key == "description" and val:
                desc = val
    if not desc:
        heading = ""
        for line in body.splitlines():
            s = line.strip()
            if not s:
                continue
            if s.startswith("#"):
                heading = heading or s.lstrip("#").strip()
                continue
            if s.startswith(("-", ">", "|", "`", "*")):
                continue
            if len(s) >= 8:
                desc = s
                break
        if not desc:
            desc = heading or f"{slugify(name or fallback_name)} (imported)"
    return {"name": name, "description": desc, "body": body}


def _shorten(text: str, limit: int = evolution.MAX_DESCRIPTION) -> tuple[str, bool]:
    """Cut to the cap at a word boundary. -> (text, was_shortened)."""
    if len(text) <= limit:
        return text, False
    cut = text[:limit - 3]
    space = cut.rfind(" ")
    if space > limit // 2:
        cut = cut[:space]
    return cut.rstrip() + "...", True


def _known_slugs(repo: Path | str = REPO) -> set[str]:
    """Every slug any root already answers to (shipped/learned/external/installed).

    The router's own ladder is asked first, then this repo's install folder is
    added explicitly so a caller scanning an arbitrary repo root still sees
    what that root already holds."""
    out: set[str] = set()
    try:
        roots = list(skill_route.skill_roots(None))
    except Exception:  # noqa: BLE001 — a broken root must not block the scan
        roots = []
    roots.append(skills_root(repo))
    for root in roots:
        try:
            for child in root.iterdir():
                if child.is_dir() and _is_file(child / SKILL_NAME):
                    out.add(child.name.lower())
        except OSError:
            continue
    return out


def _skill_row(entry: tuple[str, Path], known: set[str]) -> dict:
    rel, path = entry
    fallback = Path(rel).name if "/" in rel else rel
    row = {"source": rel, "slug": slugify(fallback), "bytes": 0,
           "verdict": "import", "rules": [], "notes": []}
    text, why = _read_text(path)
    if text is None:
        row["verdict"] = "blocked"
        row["rules"] = [why]
        return row
    row["bytes"] = len(text.encode("utf-8"))
    parsed = parse_skill(text, fallback)
    slug = slugify(parsed["name"] or fallback)
    row["slug"] = slug
    desc, shortened = _shorten(parsed["description"])
    if shortened:
        row["notes"].append("description shortened")
    body = parsed["body"]
    if len(body) > evolution.MAX_SKILL_BODY:
        row["verdict"] = "blocked"
        row["rules"] = ["size-cap"]
        return row
    rules = evolution.lint_text(f"{parsed['name']}\n{desc}\n{body}")
    secret = sorted(r for r in rules if r in SECRET_RULES)
    if secret:
        row["verdict"] = "blocked"
        row["rules"] = secret
        return row
    others = sorted(r for r in rules if r not in SECRET_RULES)
    if others:
        row["notes"] += others
    if slug in known:
        row["verdict"] = "present"
        return row
    row["description"] = desc
    row["_text"] = (f"---\nname: {slug}\ndescription: {desc}\n---\n\n"
                    f"{body.strip()}\n")
    return row


# --------------------------------------------------------------- memforget --
def _tombstones(repo: Path | str = REPO):
    """The suppression snapshot for THIS repo, or (None, None) when the ledger
    module is unavailable. A fresh install has no ledger: nothing is filtered."""
    try:
        from . import memforget  # noqa: PLC0415 — optional seam, fail-soft
        return memforget.load_set(repo), memforget
    except Exception:  # noqa: BLE001 — no ledger, no filtering (honest default)
        return None, None


def _memory_channel(name: str):
    from . import memforget  # noqa: PLC0415
    base = Path(name).name
    if base == "USER.md":
        return memforget.CHANNEL_CURATED_USER
    return memforget.CHANNEL_CURATED_MEMORY


def _memory_row(rel: str, path: Path, tombstones, memforget) -> dict:
    row = {"source": rel, "name": Path(rel).name, "bytes": 0,
           "verdict": "import", "rules": [], "suppressed_sections": 0}
    text, why = _read_text(path)
    if text is None:
        row["verdict"] = "blocked"
        row["rules"] = [why]
        return row
    row["bytes"] = len(text.encode("utf-8"))
    rules = evolution.lint_text(text)
    secret = sorted(r for r in rules if r in SECRET_RULES)
    if secret:
        row["verdict"] = "blocked"
        row["rules"] = secret
        return row
    filtered = text
    channel = _memory_channel(rel)
    if tombstones and memforget is not None:
        try:
            filtered = memforget.filter_text(text, channel,
                                             tombstones=tombstones)
        except Exception:  # noqa: BLE001 — filtering is best effort, never fatal
            filtered = text
    if filtered != text:
        level = memforget.levels_for(channel) if memforget is not None else (1, 6)
        try:
            _pre, before = memforget.split_sections(text, *level)
            _post, after = memforget.split_sections(filtered, *level)
            row["suppressed_sections"] = max(0, len(before) - len(after))
        except Exception:  # noqa: BLE001 — the count is cosmetic, never fatal
            row["suppressed_sections"] = 1
        row["notes"] = ["filtered by the suppression ledger"]
    others = sorted(r for r in rules if r not in SECRET_RULES)
    if others:
        row.setdefault("notes", []).extend(others)
    row["_text"] = filtered
    return row


# ------------------------------------------------------------------- scan ---
def scan(target: str = "auto", *, home: Path | str | None = None,
         repo: Path | str = REPO) -> dict:
    """Read-only inventory of one workspace. Writes nothing, ever.

    The returned document is safe to serialize: bodies stay in the private
    plan, which only ``apply()`` reads.
    """
    public, _plan = _inspect(target, home=home, repo=repo)
    return public


def _inspect(target: str, *, home: Path | str | None,
             repo: Path | str) -> tuple[dict, dict | None]:
    spot = resolve(target, home=home)
    if not spot.get("ok"):
        return ({"ok": False, "error": spot.get("error", "no workspace"),
                 "tried": list(spot.get("tried") or []), "wrote": False}, None)
    path = Path(spot["path"])
    probe = _probe(path)
    if not _detect(probe):
        return ({"ok": False, "error": "not a workspace",
                 "path": spot["path"], "label": spot["label"],
                 "kind": spot["kind"], "tried": [], "wrote": False}, None)
    tombstones, memforget = _tombstones(repo)
    memory = [_memory_row(rel, p, tombstones, memforget)
              for rel, p in probe["memory"]]
    persona = []
    for rel, p in probe["persona"]:
        text, why = _read_text(p)
        row = {"source": rel, "name": Path(rel).name,
               "bytes": 0 if text is None else len(text.encode("utf-8")),
               "verdict": "import" if text is not None else "blocked",
               "rules": [] if text is not None else [why]}
        if text is not None:
            secret = sorted(r for r in evolution.lint_text(text)
                            if r in SECRET_RULES)
            if secret:
                row["verdict"] = "blocked"
                row["rules"] = secret
            else:
                row["_text"] = text
        persona.append(row)
    known = _known_slugs(repo)
    skills = [_skill_row(entry, known) for entry in probe["skills"]]
    total_bytes = sum(r["bytes"] for r in memory + persona + skills)
    over = total_bytes > MAX_TOTAL_BYTES
    if over:
        for row in memory + persona + skills:
            if row["verdict"] == "import":
                row["verdict"] = "blocked"
                row["rules"] = ["total-cap"]
    counts = {
        "memory_files": len(memory),
        "memory_importable": sum(1 for r in memory if r["verdict"] == "import"),
        "persona_files": len(persona),
        "persona_importable": sum(1 for r in persona if r["verdict"] == "import"),
        "skills": len(skills),
        "skills_importable": sum(1 for r in skills if r["verdict"] == "import"),
        "skills_blocked": sum(1 for r in skills if r["verdict"] == "blocked"),
        "skills_present": sum(1 for r in skills if r["verdict"] == "present"),
        "suppressed_sections": sum(r.get("suppressed_sections", 0) for r in memory),
    }
    return {
        "ok": True,
        "source": {"label": spot["label"], "path": spot["path"],
                   "kind": spot["kind"]},
        "counts": counts,
        "memory": [_public(r) for r in memory],
        "persona": [_public(r) for r in persona],
        "skills": [_public(r) for r in skills],
        "limits": {"max_skills": MAX_SKILLS, "max_file_bytes": MAX_FILE_BYTES,
                   "max_total_bytes": MAX_TOTAL_BYTES},
        "wrote": False,
    }, {"memory": memory, "persona": persona, "skills": skills,
        "label": spot["label"], "path": spot["path"], "kind": spot["kind"]}


def _public(row: dict) -> dict:
    """Drop the private body handle before anything leaves the process."""
    return {k: v for k, v in row.items() if not k.startswith("_")}


# ------------------------------------------------------------------ apply ---
def apply(target: str = "auto", *, home: Path | str | None = None,
          repo: Path | str = REPO, now: float | None = None) -> dict:
    """Write the importable parts of one workspace into the two owned layers.

    Re-scans internally: a caller-supplied plan is never trusted, so the bytes
    written are the bytes just read from the source under the caps above.
    """
    plan, internal = _inspect(target, home=home, repo=repo)
    if not plan.get("ok") or internal is None:
        return {"ok": False, "error": plan.get("error", "no workspace"),
                "tried": plan.get("tried") or [], "wrote": False}
    repo_path = Path(repo)
    label = internal["label"]
    memory = [r for r in internal["memory"] if r["verdict"] == "import"]
    persona = [r for r in internal["persona"] if r["verdict"] == "import"]
    skills = [r for r in internal["skills"] if r["verdict"] == "import"]

    digest_src = "".join(r.get("_text", "") for r in memory + persona)
    digest = _sha12(digest_src.encode("utf-8"))
    root = imported_root(repo_path)
    stamp = _stamp(now)
    target_dir = root / f"{label}-{stamp}"

    written = {"memory": [], "persona": [], "skills": []}
    skipped: list[dict] = []
    prior = _latest_dir(root, label)
    same_archive = prior is not None and _manifest_digest(prior) == digest
    if same_archive and prior is not None:
        target_dir = prior          # the archive is identical: reuse it
    unchanged = same_archive and not skills

    if not same_archive and (memory or persona):
        try:
            target_dir.mkdir(parents=True, exist_ok=True)
        except OSError:
            return {"ok": False, "error": "cannot create the import folder",
                    "wrote": False}
        for row in memory:
            if _write_atomic(target_dir / row["name"],
                             row.get("_text", "").encode("utf-8")):
                written["memory"].append(row["name"])
            else:
                skipped.append({"slug": row["name"], "why": "write failed"})
        for row in persona:
            if _write_atomic(target_dir / "PERSONA" / row["name"],
                             row.get("_text", "").encode("utf-8")):
                written["persona"].append(row["name"])
            else:
                skipped.append({"slug": row["name"], "why": "write failed"})

    promoted: list[str] = []
    for row in skills:
        slug = row["slug"]
        dest = skills_root(repo_path) / slug
        if dest.exists():
            skipped.append({"slug": slug, "why": "already present"})
            continue
        text = row.get("_text") or ""
        if not text:
            skipped.append({"slug": slug, "why": "empty body"})
            continue
        if not _write_atomic(dest / SKILL_NAME, text.encode("utf-8")):
            skipped.append({"slug": slug, "why": "write failed"})
            continue
        provenance = {
            "version": 1,
            "imported": _stamp(now),
            "source_label": label,
            "source_file": Path(row["source"]).name,
            "sha256_12": _sha12(text.encode("utf-8")),
            "tool": "aidog import",
        }
        _write_atomic(dest / "PROVENANCE.json",
                      json.dumps(provenance, indent=2, sort_keys=True)
                      .encode("utf-8"))
        promoted.append(slug)
        written["skills"].append(slug)

    if not same_archive and (written["memory"] or written["persona"]):
        manifest = {
            "version": 1,
            "imported": stamp,
            "digest_12": digest,
            "source": {"label": label, "kind": internal["kind"],
                       "basename": Path(internal["path"]).name},
            "memory": [{"file": r["name"], "bytes": r["bytes"],
                        "sha256_12": _sha12(r.get("_text", "").encode("utf-8")),
                        "suppressed_sections": r.get("suppressed_sections", 0)}
                       for r in memory],
            "persona": [{"file": r["name"], "bytes": r["bytes"]}
                        for r in persona],
            "skills": [{"slug": s, "sha256_12": _sha12(
                (next((r.get("_text") or "" for r in internal["skills"]
                       if r["slug"] == s), "")).encode("utf-8"))}
                for s in promoted],
            "limits": plan["limits"],
        }
        _write_atomic(target_dir / "MANIFEST.json",
                      json.dumps(manifest, indent=2, sort_keys=True)
                      .encode("utf-8"))

    return {
        "ok": True,
        "unchanged": unchanged,
        "folder": str(target_dir) if target_dir.is_dir() else "",
        "written": written,
        "promoted": promoted,
        "skipped": skipped,
        "counts": plan["counts"],
        "source": plan["source"],
        "wrote": bool(written["memory"] or written["persona"] or promoted),
    }


def _latest_dir(root: Path, label: str) -> Path | None:
    try:
        rows = sorted(p for p in root.iterdir()
                      if p.is_dir() and p.name.startswith(label + "-"))
    except OSError:
        return None
    return rows[-1] if rows else None


def _manifest_digest(folder: Path) -> str:
    try:
        doc = json.loads((folder / "MANIFEST.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return ""
    value = doc.get("digest_12") if isinstance(doc, dict) else ""
    return value if isinstance(value, str) else ""


def _write_atomic(path: Path, data: bytes) -> bool:
    """Write one file through a temp sibling + rename (0600, never a partial)."""
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = tempfile.NamedTemporaryFile(
            dir=str(path.parent), prefix=".mig-", delete=False)
        try:
            with tmp:
                tmp.write(data)
            os.chmod(tmp.name, 0o600)
            os.replace(tmp.name, path)
        except BaseException:
            try:
                os.unlink(tmp.name)
            except OSError:
                pass
            raise
        return True
    except OSError:
        return False
