"""mycore.knowledge — local wiki, owner profile and authenticated recall.

The owner's personal knowledge base lives on this machine only, in three
layers under ``<state>/knowledge/``:

  raw/     short captured notes, not yet curated   (layer 1)
  pages/   curated markdown pages with metadata    (layer 2)
  index    derived master index + injection        (layer 3)

Every write is atomic (temp file + fsync + replace, mode 0600), keeps a
bounded version history per page, and appends one audit row carrying only
metadata (operation, slug, digest, byte count — never the page text).
Conflicting writes and duplicate pages are never silently resolved: the old
and new texts are stored side by side for an explicit decision.

Search is local and model-free: lexical term scoring over title, tags, links
and body, CJK bigrams for Chinese queries, optional link-neighbour expansion
and a time window on ``updated_at``. The profile layer groups owner facts in
closed categories and keeps conflicts for explicit resolution.

Authenticated recall: when ``AIDOG_KNOWLEDGE_AUTH`` is truthy (the product's
owner-auth switch), search, profile reads and index injection return blocked
empty results unless the caller passes ``authenticated=True``.

Stdlib only. English source (repo i18n policy); CJK character classes are
unicode escapes.
"""
from __future__ import annotations

import hashlib
import html
import json
import os
import re
import tempfile
import threading
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

DIR_NAME = "knowledge"
PAGES_DIR = "pages"
RAW_DIR = "raw"
VERSIONS_DIR = "versions"
PROFILE_FILE = "profile.json"
CONFLICTS_FILE = "conflicts.json"
AUDIT_FILE = "audit.jsonl"

AUTH_ENV = "AIDOG_KNOWLEDGE_AUTH"
AUTH_TRUTHY = ("1", "true", "yes", "on")

CATEGORIES = ("identity", "preferences", "work", "habits", "devices",
              "relationships", "goals", "health", "other")
PROFILE_CATEGORIES = CATEGORIES

MAX_TITLE = 200
MAX_BODY = 65536
MAX_RAW = 20000
MAX_TAGS = 24
MAX_TAG = 40
MAX_KEY = 64
MAX_VALUE = 2000
MAX_PAGES = 500
MAX_VERSIONS = 20
MAX_CONFLICTS = 200
MAX_AUDIT_READ = 100
MAX_SEARCH = 20
MAX_SNIPPET = 240
MAX_INDEX = 8000
MAX_LIST = 100

_SLUG_SAFE = re.compile(r"^[a-z0-9-]{1,120}$")
_KEY_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
_VID_RE = re.compile(r"^[0-9]{6,}-[0-9a-f]{8}$")
_WORD_RE = re.compile(r"[a-z0-9]{2,}")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]+")
_LINK_RE = re.compile(r"\[\[([^\[\]|]{1,200})(?:\|[^\[\]]{1,120})?\]\]")

_WRITE_LOCK = threading.RLock()


class KnowledgeError(RuntimeError):
    """A knowledge store operation failed. ``code`` is a stable word."""

    def __init__(self, message: str, code: str = "error"):
        super().__init__(message)
        self.code = code


class KnowledgeConflict(KnowledgeError):
    """An optimistic write conflicted; ``conflict`` carries old and new."""

    def __init__(self, message: str, conflict: dict | None = None):
        super().__init__(message, "conflict")
        self.conflict = conflict or {}


def auth_required(environ: dict | None = None) -> bool:
    """True when the owner switched on authenticated recall."""
    env = os.environ if environ is None else environ
    return str(env.get(AUTH_ENV, "")).strip().lower() in AUTH_TRUTHY


def _state_dir(repo: Path | None = None,
               state: Path | str | None = None) -> Path:
    if state is not None:
        return Path(state) / DIR_NAME
    from lib import profile_paths as pp
    root = Path(repo) if repo is not None else REPO
    return Path(pp.state_dir(root)) / DIR_NAME


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _chmod(path: Path, mode: int) -> None:
    try:
        os.chmod(path, mode)
    except OSError:
        pass


def _mkdir_private(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _chmod(path, 0o700)
    return path


def _atomic_write(path: Path, data: bytes, mode: int = 0o600) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tmp-", dir=str(path.parent))
    try:
        if hasattr(os, "fchmod"):
            os.fchmod(fd, mode)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, path)
        _chmod(path, mode)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8", errors="replace")


def slugify(title: str) -> str:
    """Deterministic ASCII file slug for a title (hash suffix avoids
    collisions and keeps CJK titles safe as file names)."""
    text = str(title or "").strip()
    if not text or len(text) > MAX_TITLE:
        raise KnowledgeError("title must be 1..200 characters", "bad_title")
    ascii_part = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    ascii_part = ascii_part[:48].strip("-") or "page"
    digest = hashlib.sha1(text.casefold().encode("utf-8")).hexdigest()[:10]
    return f"{ascii_part}-{digest}"


# --------------------------------------------------------------- audit -----

def _audit(root: Path, op: str, target: str, digest: str, size: int,
           actor: str = "owner", now: float | None = None) -> None:
    row = {"ts": round(float(now if now is not None else time.time()), 3),
           "op": str(op)[:40], "target": str(target)[:160],
           "digest": str(digest)[:64], "bytes": int(size),
           "actor": str(actor or "owner")[:40]}
    line = (json.dumps(row, ensure_ascii=True, sort_keys=True) + "\n").encode()
    path = _mkdir_private(root) / AUDIT_FILE
    try:
        fd = os.open(str(path), os.O_WRONLY | os.O_CREAT | os.O_APPEND,
                     0o600)
        try:
            os.write(fd, line)
        finally:
            os.close(fd)
        _chmod(path, 0o600)
    except OSError:
        pass


def _audit_rows(root: Path, limit: int = MAX_AUDIT_READ) -> list[dict]:
    path = root / AUDIT_FILE
    try:
        lines = _read_text(path).splitlines()
    except OSError:
        return []
    out: list[dict] = []
    for line in lines[-max(1, min(int(limit), MAX_AUDIT_READ)):]:
        try:
            row = json.loads(line)
        except (ValueError, TypeError):
            continue
        if isinstance(row, dict):
            out.append(row)
    return out


# -------------------------------------------------------------- pages ------

def _render_page(meta: dict, body: str) -> str:
    lines = ["---"]
    for key in ("title", "slug", "category", "tags", "created", "updated"):
        lines.append(f"{key}: {json.dumps(meta.get(key), ensure_ascii=True)}")
    lines.append("---")
    return "\n".join(lines) + "\n" + str(body or "")


def _parse_page(text: str) -> dict | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None
    meta: dict = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        try:
            meta[key.strip()] = json.loads(raw.strip())
        except (ValueError, TypeError):
            meta[key.strip()] = raw.strip()
    body = text[end + 5:]
    title = meta.get("title")
    if not isinstance(title, str) or not title.strip():
        return None
    category = meta.get("category")
    if category not in CATEGORIES:
        category = "other"
    tags = meta.get("tags")
    if not isinstance(tags, list):
        tags = []
    meta.update({"title": title.strip(), "category": category,
                 "tags": [str(t) for t in tags if isinstance(t, str)]})
    meta["body"] = body
    meta["digest"] = _digest(body)
    return meta


def _pages_root(root: Path) -> Path:
    return _mkdir_private(_mkdir_private(root) / PAGES_DIR)


def _page_path(root: Path, slug: str) -> Path:
    if not _SLUG_SAFE.match(str(slug or "")):
        raise KnowledgeError("bad page slug", "bad_slug")
    return _pages_root(root) / f"{slug}.md"


def _load_page(root: Path, title: str) -> dict | None:
    slug = slugify(title)
    path = _page_path(root, slug)
    try:
        text = _read_text(path)
    except OSError:
        return None
    page = _parse_page(text)
    if page is None:
        return None
    page["slug"] = slug
    page["path"] = path
    return page


def _all_page_paths(root: Path) -> list[Path]:
    folder = root / PAGES_DIR
    if not folder.is_dir():
        return []
    return sorted(p for p in folder.glob("*.md") if p.is_file())[:MAX_PAGES]


def _normalize_tags(tags) -> list[str]:
    if isinstance(tags, str):
        tags = [t for t in re.split(r"[,\n]", tags) if t.strip()]
    if tags is None:
        tags = []
    if not isinstance(tags, (list, tuple)):
        raise KnowledgeError("tags must be a list", "bad_tags")
    out: list[str] = []
    for item in tags:
        if not isinstance(item, str):
            raise KnowledgeError("tags must be strings", "bad_tags")
        tag = item.strip()
        if not tag:
            continue
        if len(tag) > MAX_TAG:
            raise KnowledgeError("tag too long", "bad_tags")
        if tag not in out:
            out.append(tag)
    if len(out) > MAX_TAGS:
        raise KnowledgeError("too many tags", "bad_tags")
    return out


def _versions_dir(root: Path, slug: str) -> Path:
    if not _SLUG_SAFE.match(str(slug or "")):
        raise KnowledgeError("bad page slug", "bad_slug")
    base = _mkdir_private(_mkdir_private(root) / VERSIONS_DIR)
    return _mkdir_private(base / slug)


def _snapshot(root: Path, slug: str, body: str, now: float) -> str:
    digest = _digest(body)
    folder = _versions_dir(root, slug)
    base_ms = int(now * 1000)
    vid = ""
    for bump in range(0, 1000):
        candidate = f"{base_ms + bump:013d}-{digest[:8]}"
        target = folder / f"{candidate}.md"
        if not target.exists():
            vid = candidate
            break
    if not vid:
        raise KnowledgeError("could not allocate version id", "version_full")
    _atomic_write(folder / f"{vid}.md", body.encode("utf-8"))
    files = sorted(folder.glob("*.md"))
    for old in files[:-MAX_VERSIONS]:
        try:
            old.unlink()
        except OSError:
            pass
    return vid


def versions(title: str, *, repo: Path | None = None,
             state: Path | str | None = None) -> list[dict]:
    """Bounded metadata of the page's stored previous versions."""
    root = _state_dir(repo, state)
    slug = slugify(title)
    folder = root / VERSIONS_DIR / slug
    if not folder.is_dir():
        return []
    rows: list[dict] = []
    for path in sorted(folder.glob("*.md"), reverse=True)[:MAX_VERSIONS]:
        vid = path.stem
        try:
            body = _read_text(path)
        except OSError:
            continue
        ts_part = vid.split("-", 1)[0]
        ts = int(ts_part) / 1000.0 if ts_part.isdigit() else 0.0
        rows.append({"id": vid, "ts": ts, "bytes": len(body.encode("utf-8")),
                     "digest": _digest(body)})
    return rows


def _restore_version_raw(root: Path, title: str, version_id: str) -> str:
    if not _VID_RE.match(str(version_id or "")):
        raise KnowledgeError("bad version id", "bad_version")
    slug = slugify(title)
    path = root / VERSIONS_DIR / slug / f"{version_id}.md"
    if not path.is_file():
        raise KnowledgeError("version not found", "not_found")
    return _read_text(path)


def save_page(title: str, body: str, *, category: str = "other", tags=(),
              expected_digest: str | None = None, actor: str = "owner",
              repo: Path | None = None, state: Path | str | None = None,
              now: float | None = None) -> dict:
    """Create or update a wiki page atomically, keeping one prior version.

    With ``expected_digest`` (the digest a reader loaded) a mismatch never
    overwrites: the conflict is stored with old and new text side by side and
    ``KnowledgeConflict`` is raised."""
    now = float(now if now is not None else time.time())
    text_body = "" if body is None else str(body)
    if len(text_body) > MAX_BODY:
        raise KnowledgeError("page body too large", "too_large")
    if category not in CATEGORIES:
        raise KnowledgeError("unknown category", "bad_category")
    tag_list = _normalize_tags(tags)
    clean_title = str(title or "").strip()
    slug = slugify(clean_title)
    root = _state_dir(repo, state)
    with _WRITE_LOCK:
        existing = _load_page(root, clean_title)
        if existing is not None:
            if expected_digest is not None and expected_digest != existing["digest"]:
                conflict = {
                    "id": "kc_" + hashlib.sha1(
                        (slug + existing["digest"] + _digest(text_body))
                        .encode("utf-8")).hexdigest()[:12],
                    "kind": "page", "title": clean_title, "slug": slug,
                    "old": existing["body"], "new": text_body,
                    "old_digest": existing["digest"],
                    "new_digest": _digest(text_body), "ts": now}
                _add_conflict(root, conflict)
                _audit(root, "page_conflict", slug, conflict["new_digest"],
                       len(text_body), actor, now)
                raise KnowledgeConflict("page changed since it was read",
                                        conflict)
            vid = _snapshot(root, slug, existing["body"], now)
            created = existing.get("created") or now
            if not isinstance(created, (int, float)):
                created = now
        else:
            vid = ""
            created = now
        meta = {"title": clean_title, "slug": slug, "category": category,
                "tags": tag_list, "created": created, "updated": now}
        _atomic_write(_page_path(root, slug),
                      _render_page(meta, text_body).encode("utf-8"))
        _audit(root, "save_page", slug, _digest(text_body), len(text_body),
               actor, now)
    return {"ok": True, "slug": slug, "title": clean_title,
            "category": category, "tags": tag_list, "updated_at": now,
            "created_at": created, "version_id": vid,
            "digest": _digest(text_body)}


def get_page(title: str, *, repo: Path | None = None,
             state: Path | str | None = None) -> dict:
    """Page content plus outbound links, backlinks and version metadata."""
    root = _state_dir(repo, state)
    page = _load_page(root, title)
    if page is None:
        raise KnowledgeError("page not found", "not_found")
    pages = _collect_pages(root)
    links = _resolve_links(page["body"], pages)
    backs = _backlinks_for(page["title"], page["slug"], pages)
    return {"title": page["title"], "slug": page["slug"],
            "category": page["category"], "tags": page["tags"],
            "created_at": page.get("created"), "updated_at": page.get("updated"),
            "body": page["body"], "digest": page["digest"],
            "links": links, "backlinks": backs,
            "versions": len(versions(title, repo=repo, state=state)),
            "layer": "pages"}


def delete_page(title: str, *, actor: str = "owner",
                repo: Path | None = None, state: Path | str | None = None,
                now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _WRITE_LOCK:
        page = _load_page(root, title)
        if page is None:
            raise KnowledgeError("page not found", "not_found")
        _snapshot(root, page["slug"], page["body"], now)
        try:
            page["path"].unlink()
        except OSError:
            raise KnowledgeError("page could not be deleted", "io_error")
        _audit(root, "delete_page", page["slug"], page["digest"],
               len(page["body"]), actor, now)
    return {"ok": True, "slug": page["slug"], "title": page["title"],
            "deleted": True}


def restore_version(title: str, version_id: str, *, actor: str = "owner",
                    repo: Path | None = None,
                    state: Path | str | None = None,
                    now: float | None = None) -> dict:
    """Restore a stored version as the page body (current is snapshotted)."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    body = _restore_version_raw(root, title, version_id)
    existing = _load_page(root, title)
    category = existing["category"] if existing else "other"
    tags = existing["tags"] if existing else []
    saved = save_page(title, body, category=category, tags=tags,
                      actor=actor, repo=repo, state=state, now=now)
    _audit(root, "restore_version", saved["slug"], saved["digest"],
           len(body), actor, now)
    return {**saved, "restored_from": version_id}


def list_pages(*, category: str | None = None, repo: Path | None = None,
               state: Path | str | None = None,
               limit: int = MAX_LIST) -> dict:
    root = _state_dir(repo, state)
    pages = _collect_pages(root)
    rows = []
    for page in pages:
        if category and page["category"] != category:
            continue
        rows.append({"slug": page["slug"], "title": page["title"],
                     "category": page["category"], "tags": page["tags"],
                     "updated_at": page.get("updated"),
                     "created_at": page.get("created"),
                     "bytes": len(page["body"].encode("utf-8"))})
    rows.sort(key=lambda r: (-float(r["updated_at"] or 0), r["title"].casefold()))
    cap = max(1, min(int(limit or MAX_LIST), MAX_LIST))
    return {"pages": rows[:cap], "count": len(rows),
            "truncated": len(rows) > cap}


def _collect_pages(root: Path) -> list[dict]:
    pages: list[dict] = []
    for path in _all_page_paths(root):
        try:
            text = _read_text(path)
        except OSError:
            continue
        page = _parse_page(text)
        if page is None:
            continue
        page["slug"] = path.stem
        page["path"] = path
        pages.append(page)
    return pages


# ----------------------------------------------------- links/backlinks -----

def _link_targets(text: str) -> list[str]:
    seen: list[str] = []
    for match in _LINK_RE.finditer(str(text or "")):
        target = match.group(1).strip()
        if target and target not in seen:
            seen.append(target)
        if len(seen) >= 32:
            break
    return seen


def _find_page(title_or_slug: str, pages: list[dict]) -> dict | None:
    key = str(title_or_slug or "").strip().casefold()
    if not key:
        return None
    for page in pages:
        if page["title"].casefold() == key or page["slug"].casefold() == key:
            return page
    return None


def _resolve_links(text: str, pages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for target in _link_targets(text):
        hit = _find_page(target, pages)
        out.append({"target": target,
                    "title": hit["title"] if hit else target,
                    "slug": hit["slug"] if hit else "",
                    "exists": hit is not None})
    return out


def _backlinks_for(title: str, slug: str, pages: list[dict]) -> list[dict]:
    out: list[dict] = []
    for page in pages:
        if page["slug"] == slug:
            continue
        for target in _link_targets(page["body"]):
            if (target.casefold() == title.casefold()
                    or target.casefold() == slug.casefold()):
                out.append({"slug": page["slug"], "title": page["title"]})
                break
    return out


def backlinks(title: str, *, repo: Path | None = None,
              state: Path | str | None = None) -> dict:
    root = _state_dir(repo, state)
    pages = _collect_pages(root)
    page = _find_page(title, pages)
    if page is None:
        raise KnowledgeError("page not found", "not_found")
    return {"title": page["title"], "slug": page["slug"],
            "backlinks": _backlinks_for(page["title"], page["slug"], pages),
            "links": _resolve_links(page["body"], pages)}


# ------------------------------------------------- conflicts / merge --------

def _conflicts_path(root: Path) -> Path:
    return _mkdir_private(root) / CONFLICTS_FILE


def _load_conflicts_doc(root: Path) -> dict:
    path = _conflicts_path(root)
    try:
        doc = json.loads(_read_text(path))
    except (OSError, ValueError, TypeError):
        return {"pending": [], "resolved": []}
    if not isinstance(doc, dict):
        return {"pending": [], "resolved": []}
    pending = doc.get("pending") if isinstance(doc.get("pending"), list) else []
    resolved = doc.get("resolved") if isinstance(doc.get("resolved"), list) else []
    return {"pending": pending[-MAX_CONFLICTS:],
            "resolved": resolved[-MAX_CONFLICTS:]}


def _save_conflicts_doc(root: Path, doc: dict) -> None:
    _atomic_write(_conflicts_path(root),
                  json.dumps(doc, ensure_ascii=True, sort_keys=True).encode())


def _add_conflict(root: Path, conflict: dict) -> None:
    doc = _load_conflicts_doc(root)
    doc["pending"] = [c for c in doc["pending"]
                      if not (c.get("id") == conflict.get("id")
                              or (c.get("kind") == conflict.get("kind")
                                  and c.get("slug") == conflict.get("slug")
                                  and c.get("key") == conflict.get("key")))]
    doc["pending"].append(conflict)
    doc["pending"] = doc["pending"][-MAX_CONFLICTS:]
    doc["resolved"] = doc["resolved"][-MAX_CONFLICTS:]
    _save_conflicts_doc(root, doc)


def conflicts(*, kind: str | None = None, repo: Path | None = None,
              state: Path | str | None = None) -> dict:
    """Pending conflicts with old and new kept side by side."""
    root = _state_dir(repo, state)
    doc = _load_conflicts_doc(root)
    rows = [c for c in doc["pending"]
            if kind is None or c.get("kind") == kind]
    return {"conflicts": rows, "count": len(rows)}


def resolve_page_conflict(conflict_id: str, choice: str, *,
                          text: str | None = None, actor: str = "owner",
                          repo: Path | None = None,
                          state: Path | str | None = None,
                          now: float | None = None) -> dict:
    """Resolve a pending page conflict: old, new or merge (merged text)."""
    now = float(now if now is not None else time.time())
    if choice not in ("old", "new", "merge"):
        raise KnowledgeError("choice must be old, new or merge", "bad_choice")
    root = _state_dir(repo, state)
    with _WRITE_LOCK:
        doc = _load_conflicts_doc(root)
        hit = None
        rest = []
        for item in doc["pending"]:
            if item.get("id") == conflict_id and item.get("kind") == "page":
                hit = item
            else:
                rest.append(item)
        if hit is None:
            raise KnowledgeError("conflict not found", "not_found")
        doc["pending"] = rest
        saved = None
        if choice != "old":
            body = hit.get("new", "")
            if choice == "merge":
                body = text if text is not None else (
                    str(hit.get("old", "")).rstrip() + "\n\n" + str(body).lstrip())
            else:
                body = str(text) if text is not None else str(body)
            existing = _load_page(root, hit["title"])
            category = existing["category"] if existing else "other"
            tags = existing["tags"] if existing else []
            saved = save_page(hit["title"], body, category=category, tags=tags,
                              actor=actor, repo=repo, state=state, now=now)
        doc["resolved"].append({**hit, "resolved_at": now, "choice": choice})
        doc["resolved"] = doc["resolved"][-MAX_CONFLICTS:]
        _save_conflicts_doc(root, doc)
        _audit(root, "resolve_page_conflict", str(hit.get("slug", "")),
               saved["digest"] if saved else str(hit.get("old_digest", "")),
               len(saved["digest"]) if saved else 0, actor, now)
    return {"ok": True, "id": conflict_id, "choice": choice,
            "page": saved, "resolved": True}


def _body_tokens(text: str) -> set[str]:
    return _terms(text)


def duplicates(*, threshold: float = 0.6, repo: Path | None = None,
               state: Path | str | None = None) -> dict:
    """Candidate duplicate pages: same normalised title or very similar body."""
    root = _state_dir(repo, state)
    pages = _collect_pages(root)[:200]
    pairs: list[dict] = []
    for i in range(len(pages)):
        for j in range(i + 1, len(pages)):
            a, b = pages[i], pages[j]
            ta = re.sub(r"[^a-z0-9]+", "", a["title"].casefold())
            tb = re.sub(r"[^a-z0-9]+", "", b["title"].casefold())
            if ta and ta == tb:
                pairs.append({"a": a["slug"], "b": b["slug"],
                              "a_title": a["title"], "b_title": b["title"],
                              "similarity": 1.0, "reason": "same_title"})
                continue
            sa, sb = _body_tokens(a["body"]), _body_tokens(b["body"])
            if not sa or not sb:
                continue
            inter = len(sa & sb)
            union = len(sa | sb) or 1
            sim = inter / union
            if sim >= threshold:
                pairs.append({"a": a["slug"], "b": b["slug"],
                              "a_title": a["title"], "b_title": b["title"],
                              "similarity": round(sim, 3),
                              "reason": "similar_body"})
    pairs.sort(key=lambda p: -p["similarity"])
    return {"duplicates": pairs[:50], "count": len(pairs)}


def merge_pages(target_title: str, source_title: str, *,
                delete_source: bool = True, actor: str = "owner",
                repo: Path | None = None, state: Path | str | None = None,
                now: float | None = None) -> dict:
    """Merge the source page into the target page without losing history."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    target_title = str(target_title or "").strip()
    source_title = str(source_title or "").strip()
    if slugify(target_title) == slugify(source_title):
        raise KnowledgeError("cannot merge a page into itself", "same_page")
    with _WRITE_LOCK:
        target = _load_page(root, target_title)
        source = _load_page(root, source_title)
        if target is None or source is None:
            raise KnowledgeError("page not found", "not_found")
        merged_lines = target["body"].rstrip().splitlines()
        seen = {line.strip().casefold() for line in merged_lines
                if line.strip()}
        added = 0
        for line in source["body"].splitlines():
            key = line.strip().casefold()
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            merged_lines.append(line)
            if line.strip():
                added += 1
        merged_body = "\n".join(merged_lines).rstrip() + "\n"
        tags = list(target["tags"])
        for tag in source["tags"]:
            if tag not in tags:
                tags.append(tag)
        category = target["category"]
        if category == "other" and source["category"] != "other":
            category = source["category"]
        saved = save_page(target_title, merged_body, category=category,
                          tags=tags, actor=actor, repo=repo, state=state,
                          now=now)
        _snapshot(root, source["slug"], source["body"], now)
        removed = False
        if delete_source:
            try:
                source["path"].unlink()
                removed = True
            except OSError:
                removed = False
        _audit(root, "merge_pages", target["slug"],
               _digest(merged_body), len(merged_body), actor, now)
    return {"ok": True, "target": saved, "source_slug": source["slug"],
            "source_removed": removed, "lines_added": added}


# -------------------------------------------------------------- profile ----

def _profile_path(root: Path) -> Path:
    return _mkdir_private(root) / PROFILE_FILE


def _load_profile(root: Path) -> dict:
    path = _profile_path(root)
    try:
        doc = json.loads(_read_text(path))
    except (OSError, ValueError, TypeError):
        return {"version": 1, "items": {}, "conflicts": []}
    if not isinstance(doc, dict) or not isinstance(doc.get("items"), dict):
        return {"version": 1, "items": {}, "conflicts": []}
    if not isinstance(doc.get("conflicts"), list):
        doc["conflicts"] = []
    return doc


def _save_profile(root: Path, doc: dict) -> None:
    _atomic_write(_profile_path(root),
                  json.dumps(doc, ensure_ascii=True, sort_keys=True).encode())


def _clean_key(key: str) -> str:
    clean = str(key or "").strip().lower()
    if not _KEY_RE.match(clean):
        raise KnowledgeError("key must be [a-z0-9][a-z0-9_.-]{0,63}",
                             "bad_key")
    return clean


def profile_set(key: str, value: str, *, category: str = "other",
                source: str = "owner", confidence: float = 1.0,
                actor: str = "owner", repo: Path | None = None,
                state: Path | str | None = None,
                now: float | None = None) -> dict:
    """Set an owner-profile fact; a changed value becomes a pending conflict."""
    now = float(now if now is not None else time.time())
    clean_key = _clean_key(key)
    clean_value = str(value or "").strip()
    if not clean_value or len(clean_value) > MAX_VALUE:
        raise KnowledgeError("value must be 1..2000 characters", "bad_value")
    if category not in CATEGORIES:
        raise KnowledgeError("unknown category", "bad_category")
    try:
        conf = float(confidence)
    except (TypeError, ValueError):
        raise KnowledgeError("confidence must be a number", "bad_confidence")
    conf = max(0.0, min(1.0, conf))
    root = _state_dir(repo, state)
    with _WRITE_LOCK:
        doc = _load_profile(root)
        current = doc["items"].get(clean_key)
        if isinstance(current, dict):
            if str(current.get("value")) == clean_value:
                return {"ok": True, "applied": False, "already": True,
                        "item": current}
            conflict = {
                "id": "kp_" + hashlib.sha1(
                    (clean_key + str(current.get("value")) + clean_value)
                    .encode("utf-8")).hexdigest()[:12],
                "kind": "profile", "key": clean_key, "category": category,
                "old": str(current.get("value")), "new": clean_value,
                "old_category": current.get("category"),
                "source": str(source or "owner")[:60], "ts": now}
            doc["conflicts"] = [
                c for c in doc["conflicts"]
                if not (c.get("kind") == "profile"
                        and c.get("key") == clean_key)]
            doc["conflicts"].append(conflict)
            doc["conflicts"] = doc["conflicts"][-MAX_CONFLICTS:]
            _save_profile(root, doc)
            _audit(root, "profile_conflict", clean_key,
                   _digest(clean_value), len(clean_value), actor, now)
            return {"ok": True, "applied": False, "already": False,
                    "conflict": conflict}
        item = {"key": clean_key, "value": clean_value,
                "category": category, "source": str(source or "owner")[:60],
                "confidence": round(conf, 3), "updated": now}
        doc["items"][clean_key] = item
        _save_profile(root, doc)
        _audit(root, "profile_set", clean_key, _digest(clean_value),
               len(clean_value), actor, now)
    return {"ok": True, "applied": True, "already": False, "item": item}


def profile_get(*, category: str | None = None, authenticated: bool = False,
                repo: Path | None = None,
                state: Path | str | None = None) -> dict:
    if auth_required() and not authenticated:
        return {"blocked": True, "auth_required": True, "groups": [],
                "items": [], "count": 0, "categories": list(CATEGORIES),
                "conflicts": 0}
    root = _state_dir(repo, state)
    doc = _load_profile(root)
    items = [v for v in doc["items"].values() if isinstance(v, dict)]
    if category is not None:
        if category not in CATEGORIES:
            raise KnowledgeError("unknown category", "bad_category")
        items = [i for i in items if i.get("category") == category]
    items.sort(key=lambda i: (CATEGORIES.index(i.get("category"))
                              if i.get("category") in CATEGORIES else 99,
                              str(i.get("key"))))
    groups = []
    for cat in CATEGORIES:
        rows = [i for i in items if i.get("category") == cat]
        if rows:
            groups.append({"category": cat, "items": rows})
    return {"blocked": False, "auth_required": auth_required(),
            "groups": groups, "items": items, "count": len(items),
            "categories": list(CATEGORIES),
            "conflicts": len(doc.get("conflicts") or [])}


def profile_delete(key: str, *, actor: str = "owner",
                   repo: Path | None = None,
                   state: Path | str | None = None,
                   now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    clean_key = _clean_key(key)
    root = _state_dir(repo, state)
    with _WRITE_LOCK:
        doc = _load_profile(root)
        if clean_key not in doc["items"]:
            raise KnowledgeError("profile item not found", "not_found")
        doc["items"].pop(clean_key)
        doc["conflicts"] = [c for c in doc["conflicts"]
                            if not (c.get("kind") == "profile"
                                    and c.get("key") == clean_key)]
        _save_profile(root, doc)
        _audit(root, "profile_delete", clean_key, "", 0, actor, now)
    return {"ok": True, "key": clean_key, "deleted": True}


def resolve_profile_conflict(conflict_id: str, choice: str, *,
                             value: str | None = None,
                             actor: str = "owner",
                             repo: Path | None = None,
                             state: Path | str | None = None,
                             now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    if choice not in ("new", "old", "merge"):
        raise KnowledgeError("choice must be new, old or merge", "bad_choice")
    root = _state_dir(repo, state)
    with _WRITE_LOCK:
        doc = _load_profile(root)
        hit = None
        rest = []
        for item in doc["conflicts"]:
            if item.get("id") == conflict_id and item.get("kind") == "profile":
                hit = item
            else:
                rest.append(item)
        if hit is None:
            raise KnowledgeError("conflict not found", "not_found")
        doc["conflicts"] = rest
        saved = None
        if choice != "old":
            if choice == "merge" and value is None:
                raise KnowledgeError("merge requires a value", "bad_value")
            new_value = str(value) if value is not None else str(hit["new"])
            existing = doc["items"].get(hit["key"])
            category = hit.get("category") or (
                existing.get("category") if isinstance(existing, dict) else "other")
            if category not in CATEGORIES:
                category = "other"
            saved = {"key": hit["key"], "value": new_value,
                     "category": category,
                     "source": hit.get("source") or "owner",
                     "confidence": 0.9, "updated": now}
            doc["items"][hit["key"]] = saved
        _save_profile(root, doc)
        _audit(root, "resolve_profile_conflict", str(hit.get("key", "")),
               _digest(str(saved.get("value"))) if saved else "",
               0, actor, now)
    return {"ok": True, "id": conflict_id, "choice": choice,
            "item": saved, "resolved": True}


# ---------------------------------------------------------------- raw -------

def _raw_path(root: Path, raw_id: str) -> Path:
    if not re.match(r"^r-[0-9a-f]{12}$", str(raw_id or "")):
        raise KnowledgeError("bad raw note id", "bad_id")
    return _mkdir_private(_mkdir_private(root) / RAW_DIR) / f"{raw_id}.md"


def _parse_raw(text: str) -> dict | None:
    if not text.startswith("---\n"):
        return None
    end = text.find("\n---\n", 4)
    if end < 0:
        return None
    meta: dict = {}
    for line in text[4:end].splitlines():
        if ":" not in line:
            continue
        key, raw = line.split(":", 1)
        try:
            meta[key.strip()] = json.loads(raw.strip())
        except (ValueError, TypeError):
            meta[key.strip()] = raw.strip()
    body = text[end + 5:]
    if not body.strip():
        return None
    meta["body"] = body
    return meta


def capture_raw(text: str, *, title: str = "", actor: str = "owner",
                repo: Path | None = None, state: Path | str | None = None,
                now: float | None = None) -> dict:
    now = float(now if now is not None else time.time())
    body = str(text or "").strip()
    if not body or len(body) > MAX_RAW:
        raise KnowledgeError("raw note must be 1..20000 characters",
                             "bad_body")
    clean_title = str(title or "").strip()[:MAX_TITLE]
    raw_id = "r-" + _digest(body)[:12]
    root = _state_dir(repo, state)
    path = _raw_path(root, raw_id)
    meta = {"id": raw_id, "title": clean_title, "created": now,
            "promoted": ""}
    duplicate = path.exists()
    if not duplicate:
        lines = ["---"]
        for key in ("id", "title", "created", "promoted"):
            lines.append(f"{key}: {json.dumps(meta.get(key), ensure_ascii=True)}")
        lines.append("---")
        _atomic_write(path, ("\n".join(lines) + "\n" + body).encode("utf-8"))
        _audit(root, "capture_raw", raw_id, _digest(body), len(body),
               actor, now)
    return {"ok": True, "id": raw_id, "title": clean_title,
            "duplicate": duplicate}


def _load_raw(root: Path, raw_id: str) -> dict | None:
    path = _raw_path(root, raw_id)
    try:
        text = _read_text(path)
    except OSError:
        return None
    meta = _parse_raw(text)
    if meta is None:
        return None
    meta["id"] = raw_id
    meta["path"] = path
    return meta


def list_raw(*, include_promoted: bool = False, repo: Path | None = None,
             state: Path | str | None = None,
             limit: int = MAX_LIST) -> dict:
    root = _state_dir(repo, state)
    folder = root / RAW_DIR
    rows: list[dict] = []
    if folder.is_dir():
        for path in sorted(folder.glob("r-*.md"), reverse=True)[:MAX_PAGES]:
            try:
                meta = _parse_raw(_read_text(path))
            except OSError:
                continue
            if meta is None:
                continue
            if meta.get("promoted") and not include_promoted:
                continue
            rows.append({"id": path.stem, "title": meta.get("title", ""),
                         "created_at": meta.get("created"),
                         "promoted": meta.get("promoted", ""),
                         "bytes": len(meta["body"].encode("utf-8"))})
    cap = max(1, min(int(limit or MAX_LIST), MAX_LIST))
    return {"raw": rows[:cap], "count": len(rows),
            "truncated": len(rows) > cap}


def promote_raw(raw_id: str, title: str, *, category: str = "other",
                tags=(), actor: str = "owner", repo: Path | None = None,
                state: Path | str | None = None,
                now: float | None = None) -> dict:
    """Turn a raw note into a curated wiki page (raw keeps a pointer)."""
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    with _WRITE_LOCK:
        meta = _load_raw(root, raw_id)
        if meta is None:
            raise KnowledgeError("raw note not found", "not_found")
        if meta.get("promoted"):
            raise KnowledgeError("raw note already promoted", "already")
        saved = save_page(title, meta["body"], category=category, tags=tags,
                          actor=actor, repo=repo, state=state, now=now)
        meta["promoted"] = saved["slug"]
        lines = ["---"]
        for key in ("id", "title", "created", "promoted"):
            lines.append(f"{key}: {json.dumps(meta.get(key), ensure_ascii=True)}")
        lines.append("---")
        _atomic_write(meta["path"],
                      ("\n".join(lines) + "\n" + meta["body"]).encode("utf-8"))
        _audit(root, "promote_raw", raw_id, saved["digest"],
               len(meta["body"]), actor, now)
    return {"ok": True, "raw_id": raw_id, "page": saved}


# -------------------------------------------------------------- search -----

def _terms(text: str) -> set[str]:
    low = str(text or "").casefold()
    out: set[str] = set(_WORD_RE.findall(low))
    for run in _CJK_RE.findall(low):
        if len(run) == 1:
            out.add(run)
            continue
        for i in range(len(run) - 1):
            out.add(run[i:i + 2])
    return out


def _time_bound(value, *, end: bool = False) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise KnowledgeError("bad time bound", "bad_time")
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    if re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", text):
        return float(text)
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", text):
        import datetime
        try:
            day = datetime.datetime.strptime(text, "%Y-%m-%d").replace(
                tzinfo=datetime.timezone.utc)
        except ValueError:
            raise KnowledgeError("bad time bound", "bad_time")
        ts = day.timestamp()
        return ts + 86400.0 if end else ts
    raise KnowledgeError("bad time bound", "bad_time")


def _snippet_for(body: str, terms: set[str], query: str) -> str:
    low = body.casefold()
    pos = -1
    for probe in (query.casefold(), *sorted(terms, key=len, reverse=True)):
        if not probe:
            continue
        found = low.find(probe)
        if found >= 0:
            pos = found
            break
    if pos < 0:
        text = " ".join(body.split())[:MAX_SNIPPET]
        return text + ("..." if len(" ".join(body.split())) > MAX_SNIPPET else "")
    start = max(0, pos - 60)
    end = min(len(body), pos + 180)
    chunk = " ".join(body[start:end].split())
    prefix = "..." if start > 0 else ""
    suffix = "..." if end < len(body) else ""
    out = prefix + chunk + suffix
    return out[:MAX_SNIPPET]


def search(query: str = "", *, since=None, until=None, category: str | None = None,
           limit: int = 10, authenticated: bool = False,
           repo: Path | None = None, state: Path | str | None = None,
           now: float | None = None) -> dict:
    """Local hybrid (lexical + link expansion) search with a time window.

    No model and no network: matches are term counts with field weights,
    CJK bigrams for Chinese, optional neighbour boost through wiki links and
    a bounded recency bonus. ``since``/``until`` accept epoch seconds or
    ``YYYY-MM-DD`` (UTC days)."""
    q = str(query or "").strip()[:200]
    if auth_required() and not authenticated:
        return {"query": q, "hits": [], "count": 0, "method": "blocked",
                "auth_required": True, "blocked": True, "truncated": False}
    since_ts = _time_bound(since)
    until_ts = _time_bound(until, end=True)
    if since_ts is not None and until_ts is not None and since_ts > until_ts:
        raise KnowledgeError("since is after until", "bad_time")
    if category is not None and category not in CATEGORIES:
        raise KnowledgeError("unknown category", "bad_category")
    try:
        cap = max(1, min(int(limit or 10), MAX_SEARCH))
    except (TypeError, ValueError):
        cap = 10
    now = float(now if now is not None else time.time())
    root = _state_dir(repo, state)
    terms = _terms(q)
    q_low = q.casefold()
    docs: list[dict] = []
    for page in _collect_pages(root):
        if category and page["category"] != category:
            continue
        stamp = float(page.get("updated") or 0)
        if since_ts is not None and stamp < since_ts:
            continue
        if until_ts is not None and stamp > until_ts:
            continue
        docs.append({"slug": page["slug"], "title": page["title"],
                     "category": page["category"], "tags": page["tags"],
                     "updated_at": stamp, "body": page["body"],
                     "layer": "pages"})
    folder = root / RAW_DIR
    if folder.is_dir():
        for path in sorted(folder.glob("r-*.md"), reverse=True)[:MAX_PAGES]:
            try:
                meta = _parse_raw(_read_text(path))
            except OSError:
                continue
            if meta is None or meta.get("promoted"):
                continue
            stamp = float(meta.get("created") or 0)
            if since_ts is not None and stamp < since_ts:
                continue
            if until_ts is not None and stamp > until_ts:
                continue
            title = str(meta.get("title") or "").strip() or (
                meta["body"].strip().splitlines()[0][:80])
            docs.append({"slug": path.stem, "title": title,
                         "category": "other", "tags": [],
                         "updated_at": stamp, "body": meta["body"],
                         "layer": "raw"})
    scored: dict[int, dict] = {}
    for idx, doc in enumerate(docs):
        title_l = doc["title"].casefold()
        plain_body = _LINK_RE.sub(" ", doc["body"])
        body_l = plain_body.casefold()
        tags_l = " ".join(doc["tags"]).casefold()
        links_l = " ".join(_link_targets(doc["body"])).casefold()
        score = 0.0
        matched: list[str] = []
        if terms:
            for term in terms:
                part = 0.0
                if term in title_l:
                    part += 4.0
                if term in tags_l:
                    part += 3.0
                if term in links_l:
                    part += 2.0
                hits = body_l.count(term)
                if hits:
                    part += min(hits, 5)
                if part:
                    score += part
                    matched.append(term)
            if q_low and q_low in body_l:
                score += 3.0
                matched.append("phrase")
            if score <= 0:
                continue
        else:
            score = 1.0
        if doc["updated_at"] > 0:
            age = max(0.0, now - doc["updated_at"])
            score += 0.25 * max(0.0, 1.0 - age / (365.0 * 86400.0))
        scored[idx] = {"doc": doc, "score": score, "matched": matched}
    # link-neighbour expansion (semantic-lite: pages linked to a match)
    seed = list(scored.keys()) if terms else []
    for idx in seed:
        doc = scored[idx]["doc"]
        if doc["layer"] != "pages":
            continue
        neighbours = _link_targets(doc["body"])
        for target in neighbours:
            other = _find_page(target, [d for d in docs if d["layer"] == "pages"])
            if other is None:
                continue
            for j, cand in enumerate(docs):
                if cand["slug"] == other["slug"]:
                    if j == idx:
                        continue
                    if j in scored:
                        scored[j]["score"] += 0.5
                    elif not terms:
                        continue
    hits = []
    for entry in sorted(scored.values(), key=lambda e: (-e["score"],
                     -e["doc"]["updated_at"], e["doc"]["title"].casefold()))[:cap]:
        doc = entry["doc"]
        hits.append({"slug": doc["slug"], "title": doc["title"],
                     "layer": doc["layer"], "category": doc["category"],
                     "tags": doc["tags"], "updated_at": doc["updated_at"],
                     "score": round(entry["score"], 3),
                     "matched": entry["matched"][:8],
                     "snippet": _snippet_for(doc["body"], terms, q)})
    return {"query": q, "hits": hits, "count": len(scored), "method":
            "local_hybrid", "auth_required": auth_required(),
            "blocked": False, "truncated": len(scored) > len(hits)}


# --------------------------------------------------------------- index -----

def index_markdown(*, authenticated: bool = False,
                   repo: Path | None = None,
                   state: Path | str | None = None,
                   limit_chars: int = MAX_INDEX) -> str:
    """The derived master index (layer 3): categories, pages, backlink counts
    and a compact profile summary, capped to ``limit_chars``."""
    root = _state_dir(repo, state)
    pages = _collect_pages(root)
    raw_total = len(list_raw(repo=repo, state=state)["raw"])
    lines = [f"# Knowledge index ({len(pages)} pages, {raw_total} raw notes)"]
    for cat in CATEGORIES:
        rows = [p for p in pages if p["category"] == cat]
        if not rows:
            continue
        rows.sort(key=lambda p: p["title"].casefold())
        lines.append(f"## {cat}")
        for page in rows:
            backs = len(_backlinks_for(page["title"], page["slug"], pages))
            summary = ""
            for raw_line in page["body"].splitlines():
                cleaned = raw_line.strip().lstrip("#-* ").strip()
                if cleaned:
                    summary = " ".join(cleaned.split())[:80]
                    break
            bits = []
            if summary:
                bits.append(summary)
            if backs:
                bits.append(f"{backs} backlink(s)")
            suffix = (" - " + "; ".join(bits)) if bits else ""
            lines.append(f"- [[{page['title']}]]{suffix}")
    try:
        profile = profile_get(authenticated=authenticated, repo=repo,
                              state=state)
    except KnowledgeError:
        profile = {"groups": []}
    if profile.get("groups"):
        lines.append("## Owner profile")
        for group in profile["groups"]:
            pairs = "; ".join(f"{i.get('key')}: {i.get('value')}"
                              for i in group["items"][:8])
            lines.append(f"- {group['category']}: {pairs[:240]}")
    text = "\n".join(lines)
    cap = max(200, min(int(limit_chars or MAX_INDEX), MAX_INDEX))
    if len(text) > cap:
        text = text[:cap - 28].rstrip() + "\n... [index truncated]"
    return text


def index_injection(*, authenticated: bool = False, max_chars: int = 2000,
                    repo: Path | None = None,
                    state: Path | str | None = None) -> dict:
    """Bounded master-index text for prompt injection (auth-gated)."""
    if auth_required() and not authenticated:
        return {"text": "", "chars": 0, "truncated": False,
                "auth_required": True, "blocked": True}
    cap = max(120, min(int(max_chars or 2000), MAX_INDEX))
    text = index_markdown(authenticated=authenticated, repo=repo,
                          state=state, limit_chars=cap)
    truncated = len(text) >= cap and "index truncated" in text
    return {"text": text, "chars": len(text), "truncated": truncated,
            "auth_required": auth_required(), "blocked": False}


def overview(*, authenticated: bool = False, repo: Path | None = None,
             state: Path | str | None = None) -> dict:
    """Compact read model for the console/API read face."""
    if auth_required() and not authenticated:
        return {"blocked": True, "auth_required": True, "pages": [],
                "pages_count": 0, "profile": {}, "conflicts": [],
                "raw_count": 0, "duplicates": [], "audit": []}
    root = _state_dir(repo, state)
    listed = list_pages(repo=repo, state=state, limit=50)
    conf = conflicts(repo=repo, state=state)["conflicts"]
    return {"blocked": False, "auth_required": auth_required(),
            "pages": listed["pages"], "pages_count": listed["count"],
            "profile": profile_get(authenticated=True, repo=repo, state=state),
            "conflicts": conf, "raw_count": list_raw(repo=repo, state=state)["count"],
            "duplicates": duplicates(repo=repo, state=state)["duplicates"],
            "audit": _audit_rows(root, 20)}


def audit_log(*, repo: Path | None = None, state: Path | str | None = None,
              limit: int = MAX_AUDIT_READ) -> dict:
    root = _state_dir(repo, state)
    rows = _audit_rows(root, limit)
    return {"rows": rows, "count": len(rows)}


# ----------------------------------------------------------------- HTML ----

def _e(value) -> str:
    return html.escape(str(value if value is not None else ""), quote=True)


_HTML_STYLE = (
    "body{font-family:system-ui,sans-serif;max-width:980px;margin:24px auto;"
    "padding:0 16px;color:#001633;background:#fcfcfa;line-height:1.5}"
    "h1,h2{line-height:1.25}pre{white-space:pre-wrap;word-break:break-word;"
    "background:#f2f5f8;padding:10px;border-radius:6px}"
    ".cols{display:flex;gap:16px}.cols>div{flex:1;min-width:0}"
    "a{color:#0b63c8}.muted{color:#55657a;font-size:13px}"
    "input[type=search]{width:min(420px,90vw);padding:6px 8px}"
    "form{margin:12px 0}"
)


def render_html(*, title: str = "", q: str = "", repo: Path | None = None,
                state: Path | str | None = None) -> str:
    """A dependency-free read-only page for ``GET /knowledge``."""
    root = _state_dir(repo, state)
    parts = ["<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\">"
             "<meta name=\"viewport\" content=\"width=device-width,"
             "initial-scale=1\"><title>AiDog knowledge</title><style>"
             + _HTML_STYLE + "</style></head><body>"]
    parts.append("<h1>AiDog knowledge</h1>")
    parts.append("<form method=\"get\" action=\"/knowledge\">"
                 "<input type=\"search\" name=\"q\" placeholder=\"Search the "
                 "knowledge base\" value=\"" + _e(q) + "\"> "
                 "<button type=\"submit\">Search</button></form>")
    parts.append("<p class=\"muted\"><a href=\"/knowledge\">Overview</a>"
                 " &middot; read-only local page</p>")
    if q:
        res = search(q, repo=repo, state=state, authenticated=True)
        parts.append(f"<h2>Search: {_e(q)}</h2>")
        if res.get("blocked"):
            parts.append("<p>Authentication required.</p>")
        elif not res["hits"]:
            parts.append("<p>No matches.</p>")
        else:
            parts.append("<ul>")
            for hit in res["hits"]:
                parts.append(
                    f"<li><a href=\"/knowledge?title={_e(hit['title'])}\">"
                    f"{_e(hit['title'])}</a> <span class=\"muted\">"
                    f"({_e(hit['layer'])} &middot; score {_e(hit['score'])})"
                    f"</span><br>{_e(hit['snippet'])}</li>")
            parts.append("</ul>")
    if title:
        try:
            page = get_page(title, repo=repo, state=state)
        except KnowledgeError:
            page = None
        if page is None:
            parts.append(f"<h2>{_e(title)}</h2><p>Page not found.</p>")
        else:
            parts.append(f"<h2>{_e(page['title'])}</h2>")
            parts.append("<p class=\"muted\">category: "
                         + _e(page["category"]) + " &middot; tags: "
                         + _e(", ".join(page["tags"]) or "none")
                         + " &middot; updated: "
                         + _e(page["updated_at"]) + "</p>")
            parts.append("<pre class=\"body\">" + _e(page["body"]) + "</pre>")
            parts.append("<h3>Links</h3><ul>")
            if page["links"]:
                for link in page["links"]:
                    if link["exists"]:
                        parts.append(
                            "<li><a href=\"/knowledge?title="
                            + _e(link["title"]) + "\">"
                            + _e(link["title"]) + "</a></li>")
                    else:
                        parts.append("<li class=\"muted\">"
                                     + _e(link["target"]) + " (missing)</li>")
            else:
                parts.append("<li class=\"muted\">none</li>")
            parts.append("</ul><h3>Backlinks</h3><ul>")
            if page["backlinks"]:
                for back in page["backlinks"]:
                    parts.append(
                        "<li><a href=\"/knowledge?title=" + _e(back["title"])
                        + "\">" + _e(back["title"]) + "</a></li>")
            else:
                parts.append("<li class=\"muted\">none</li>")
            parts.append("</ul>")
            vers = versions(title, repo=repo, state=state)
            parts.append("<h3>Versions</h3><ul>")
            if vers:
                for row in vers:
                    parts.append(
                        f"<li><span class=\"muted\">{_e(row['id'])}</span> "
                        f"&middot; {_e(row['bytes'])} bytes</li>")
            else:
                parts.append("<li class=\"muted\">none</li>")
            parts.append("</ul>")
    else:
        profile = profile_get(authenticated=True, repo=repo, state=state)
        parts.append("<h2>Owner profile</h2>")
        if profile.get("groups"):
            for group in profile["groups"]:
                parts.append(f"<h3>{_e(group['category'])}</h3><ul>")
                for item in group["items"]:
                    parts.append(
                        f"<li><b>{_e(item['key'])}</b>: {_e(item['value'])}"
                        f" <span class=\"muted\">({_e(item['source'])})"
                        "</span></li>")
                parts.append("</ul>")
        else:
            parts.append("<p class=\"muted\">No profile facts yet.</p>")
        listed = list_pages(repo=repo, state=state, limit=50)
        parts.append(f"<h2>Pages ({listed['count']})</h2>")
        if listed["pages"]:
            parts.append("<ul>")
            for row in listed["pages"]:
                parts.append(
                    f"<li><a href=\"/knowledge?title={_e(row['title'])}\">"
                    f"{_e(row['title'])}</a> <span class=\"muted\">"
                    f"({_e(row['category'])} &middot; {_e(row['tags'])}"
                    f")</span></li>")
            parts.append("</ul>")
        else:
            parts.append("<p class=\"muted\">No pages yet.</p>")
        conf = conflicts(repo=repo, state=state)["conflicts"]
        parts.append(f"<h2>Conflicts ({len(conf)})</h2>")
        if conf:
            for item in conf[:20]:
                parts.append(
                    f"<p class=\"muted\">{_e(item.get('id'))} &middot; "
                    f"{_e(item.get('kind'))} &middot; "
                    f"{_e(item.get('title') or item.get('key'))}</p>")
                old = item.get("old", "")
                new = item.get("new", "")
                parts.append(
                    "<div class=\"cols\"><div><h4>Old</h4><pre>"
                    + _e(old) + "</pre></div><div><h4>New</h4><pre>"
                    + _e(new) + "</pre></div></div>")
        else:
            parts.append("<p class=\"muted\">No pending conflicts.</p>")
        idx = index_markdown(authenticated=True, repo=repo, state=state,
                             limit_chars=MAX_INDEX)
        parts.append("<h2>Index</h2><pre>" + _e(idx) + "</pre>")
    parts.append("</body></html>")
    return "".join(parts)
