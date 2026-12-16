"""Read one text file for the Studio preview (car STUDIO-1, 0.5.181).

The window's Studio pane has always known *which* files a turn touched, and has
always said the sentence that keeps it honest: "this window never renders a file
it did not read". That sentence was true because the pane rendered nothing. This
module is what makes the sentence a fact instead of a limitation: one read, with
the guards a read needs when the caller is a browser.

What the guard is for
---------------------
A preview route is a file-open API on a loopback port. The dangerous versions of
this feature are the obvious ones: `path=../../.ssh/id_rsa`, `path=C:\\Users\\me\\
secrets.env`, `path=/etc/passwd`, a symlink pointing out of the tree, a 2 GB file
that the browser will happily try to hold, or a `.png` returned as mojibake that
looks like a file the window "read". So:

  * **relative only** -- no leading separator, no drive letter, no UNC, no NUL,
    no `..` segment after normalisation, and a length bound;
  * **roots, not the filesystem** -- the resolved real path (symlinks followed)
    must sit inside a root this console actually owns;
  * **a suffix allowlist** -- text formats only, lower-cased, so `.ENV` and
    `secrets.env` are not in it;
  * **a byte cap** -- `MAX_BYTES` fetched, and the answer SAYS it was cut, with
    the real size beside it (a silent truncation is a lie about a file);
  * **a NUL byte means not-text** -- refused by name rather than decoded into
    replacement characters that pretend to be content.

The answer never carries an absolute path: the caller already knows the relative
one, and a preview is not a licence to learn where this machine keeps things.

Nothing here writes, executes or imports what it reads. `peek()` is a pure
function over a path and a list of roots, which is why the suite can test every
refusal without an HTTP server.
"""
from __future__ import annotations

import os
from pathlib import Path

MAX_BYTES = 64 * 1024
MAX_PATH = 400
MAX_LINES = 4000

# Text the window may show. Deliberately an ALLOWLIST and deliberately narrow:
# a new suffix has to be argued for, and a binary format can never slip in by
# being merely "not on a blacklist".
ALLOWED_SUFFIXES = frozenset({
    ".md", ".txt", ".rst", ".json", ".jsonl", ".yaml", ".yml", ".toml",
    ".ini", ".cfg", ".conf", ".csv", ".tsv", ".log", ".xml", ".html", ".css",
    ".js", ".mjs", ".cjs", ".ts", ".tsx", ".jsx", ".py", ".sh", ".bash", ".ps1",
    ".bat", ".go", ".rs", ".c", ".h", ".cpp", ".java", ".rb", ".php", ".sql",
    ".env.example", ".gitignore", ".editorconfig", ".dockerignore",
})


class PeekError(Exception):
    """A refusal with a stable code and one sentence a person can act on."""

    def __init__(self, code: str, sentence: str, status: int = 400) -> None:
        super().__init__(sentence)
        self.code = code
        self.sentence = sentence
        self.status = status

    def payload(self) -> dict:
        return {"error": self.sentence, "code": self.code}


def _clean(rel: str) -> str:
    """The path as a plain relative string, or a refusal.

    Runs before any filesystem call, so a hostile string never becomes a stat()
    on a path outside the roots.
    """
    if not isinstance(rel, str):
        raise PeekError("bad-path", "a file name is text, not a shape")
    s = rel.strip()
    if not s:
        raise PeekError("bad-path", "no file was named")
    if len(s) > MAX_PATH:
        raise PeekError("bad-path", f"that path is longer than {MAX_PATH} characters")
    if "\x00" in s:
        raise PeekError("bad-path", "that path contains a NUL byte")
    if s.startswith(("/", "\\")):
        raise PeekError("bad-path", "name the file by its path inside the project, "
                                    "not by an absolute one")
    if len(s) > 1 and s[1] == ":":
        raise PeekError("bad-path", "name the file by its path inside the project, "
                                    "not by a drive letter")
    if s.startswith("//") or s.startswith("\\\\"):
        raise PeekError("bad-path", "a network path is not a project file")
    norm = os.path.normpath(s).replace("\\", "/")
    if norm.startswith("../") or norm == "..":
        raise PeekError("outside", "that path walks out of the project")
    return norm


def _resolve(rel: str, roots: list[Path]) -> tuple[Path, Path]:
    """(real file, the root that owns it) -- or the refusal that says why not."""
    for root in roots:
        try:
            base = Path(root).resolve()
        except OSError:
            continue
        try:
            cand = (base / rel).resolve()
        except (OSError, RuntimeError):
            continue
        if cand == base:
            continue
        try:
            cand.relative_to(base)
        except ValueError:
            continue          # a symlink that leaves the tree is not a file here
        if cand.is_file():
            return cand, base
    # One sentence for "not here": distinguishing "does not exist" from "lives
    # outside" would let a caller map the filesystem one refusal at a time.
    raise PeekError("not-found",
                    "this console does not have that file inside the project",
                    status=404)


def peek(rel: str, roots: list[Path]) -> dict:
    """Read one text file within `MAX_BYTES`, or raise `PeekError`."""
    norm = _clean(rel)
    # The suffix is judged BEFORE the filesystem is touched: "is this a text
    # format" is a policy answer, and answering it from the name keeps the
    # refusal identical whether or not the file exists (a different sentence for
    # an absent `.png` would let a caller probe the disk).
    name = norm.rsplit("/", 1)[-1].lower()
    suffix = ("." + name.rsplit(".", 1)[-1]) if "." in name[1:] else ""
    if suffix not in ALLOWED_SUFFIXES and name not in ALLOWED_SUFFIXES:
        raise PeekError("not-text",
                        f"{suffix or 'this file'} is not a text format this window shows",
                        status=415)
    path, base = _resolve(norm, roots)
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            raw = fh.read(MAX_BYTES)
    except OSError as e:  # noqa: BLE001 - a read face reports, never 500s
        raise PeekError("not-readable",
                        f"the file could not be read ({type(e).__name__})",
                        status=503) from e
    if b"\x00" in raw[:8192]:
        raise PeekError("not-text", "that file contains binary data, not text",
                        status=415)
    text = raw.decode("utf-8", errors="replace")
    truncated = size > len(raw)
    if truncated:
        # Land the cut on a line boundary. A preview that stops mid-sentence
        # reads as a damaged file; one that stops after a whole line reads as a
        # file that was cut -- which is what happened, and what we say.
        cut = text.rfind("\n")
        if cut > len(text) // 2:
            text = text[:cut + 1]
    lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
    if lines > MAX_LINES:
        kept = text.split("\n")[:MAX_LINES]
        text = "\n".join(kept)
        truncated = True
        lines = MAX_LINES
    return {
        "path": norm,                 # relative, exactly as it was asked for
        "bytes": size,                # the whole file
        "shown": len(text.encode("utf-8")),
        "truncated": truncated,
        "lines": lines,
        "text": text,
        "read_only": True,
    }
