"""mycore.sideask — side questions about the current conversation (P2-3).

`/side` (alias `/btw`) answers a side question using the current main
conversation as context WITHOUT writing to that conversation's history,
without dispatching tools and without interrupting a running main turn
(the caller runs it on its own model call / thread).

Contracts:
  * bounded context: only the newest N user/assistant messages, total chars
    capped; system/tool rows are never copied into a side prompt;
  * files: up to 4 explicitly named files are read through the same safe
    path guard the tools use (secret stores refused), bounded per file;
  * no side effects: this module holds no session handle and writes nothing;
  * honest result: a model/transport failure returns {ok: False, error}.

English comments per repo i18n policy.
"""
from __future__ import annotations

from pathlib import Path
from typing import Callable

from .redact import mask_secrets

MAX_HISTORY_MESSAGES = 14
MAX_CONTEXT_CHARS = 6000
MAX_FILES = 4
MAX_FILE_CHARS = 4000

SYSTEM = (
    "You are answering a SIDE QUESTION about the current main conversation. "
    "Use the provided conversation excerpt and files only as context. "
    "Answer the question directly and concisely. Do not claim you performed "
    "any action, do not invent facts, and do not continue the main task."
)


def _text(msg: dict) -> str:
    content = msg.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return " ".join(str(c.get("text", "")) if isinstance(c, dict)
                        else str(c) for c in content)
    return ""


def context_excerpt(history: list[dict], limit: int = MAX_HISTORY_MESSAGES,
                    max_chars: int = MAX_CONTEXT_CHARS) -> str:
    """Bounded, redacted excerpt of recent user/assistant turns."""
    rows: list[str] = []
    total = 0
    for msg in reversed(list(history or [])):
        if not isinstance(msg, dict):
            continue
        role = msg.get("role")
        if role not in ("user", "assistant"):
            continue
        body = _text(msg).strip()
        if not body:
            continue
        masked, _ = mask_secrets(body)
        line = f"{role}: {masked[:1200]}"
        if total + len(line) > max_chars:
            break
        rows.append(line)
        total += len(line)
        if len(rows) >= limit:
            break
    return "\n".join(reversed(rows))


def _read_context_file(path: str, roots, read_fn: Callable | None = None) -> tuple[str, str]:
    if read_fn is not None:
        try:
            text = read_fn(path)
            if not isinstance(text, str):
                return "", "unreadable"
            masked, _ = mask_secrets(text[:MAX_FILE_CHARS])
            return f"--- file: {Path(path).name} ---\n{masked}", ""
        except Exception as e:  # noqa: BLE001
            return "", type(e).__name__
    try:
        from .tools import resolve_inside, _is_secret_store
        target = resolve_inside(path, roots)
        if not target.is_file():
            return "", "not_a_file"
        if _is_secret_store(target):
            return "", "refused_secret_store"
        raw = target.read_text(encoding="utf-8", errors="replace")
        masked, _ = mask_secrets(raw[:MAX_FILE_CHARS])
        return f"--- file: {target.name} ---\n{masked}", ""
    except Exception as e:  # noqa: BLE001
        return "", type(e).__name__


def build_messages(history: list[dict], question: str, *,
                   files: list[str] | None = None, roots=(),
                   read_fn: Callable | None = None,
                   current_task: str = "") -> list[dict]:
    """Build the side-query message list (never mutates `history`)."""
    q = str(question or "").strip()
    excerpt = context_excerpt(history)
    extra: list[str] = []
    errors: list[str] = []
    for raw in (files or [])[:MAX_FILES]:
        if not isinstance(raw, str) or not raw.strip():
            continue
        block, err = _read_context_file(raw.strip(), roots, read_fn)
        if block:
            extra.append(block)
        elif err:
            errors.append(f"{Path(raw).name}: {err}")
    parts = []
    if current_task:
        parts.append("CURRENT TASK:\n" + str(current_task)[:1200])
    if excerpt:
        parts.append("CONVERSATION EXCERPT (recent turns, newest last):\n" + excerpt)
    if extra:
        parts.append("FILES:\n" + "\n\n".join(extra))
    if errors:
        parts.append("UNREADABLE FILES: " + ", ".join(errors))
    parts.append("SIDE QUESTION:\n" + q)
    return [{"role": "system", "content": SYSTEM},
            {"role": "user", "content": "\n\n".join(parts)}]


def explain_file_refs(question: str, history: list[dict]) -> list[str]:
    """Extract explicit @file or path-like references from the question."""
    import re
    cands = re.findall(r"@([^\s,;]+)", str(question or ""))
    cands += re.findall(
        r"(?<!@)(?:[A-Za-z]:\\|/)?(?:[\w.-]+/)*[\w.-]+\.(?:py|js|mjs|ts|tsx|"
        r"json|md|txt|yml|yaml|toml|sh|css|html|sql)\b", str(question or ""))
    out: list[str] = []
    for c in cands:
        if c not in out:
            out.append(c)
    return out[:MAX_FILES]


def run_side(chat: Callable[..., dict], history: list[dict], question: str,
             *, files: list[str] | None = None, roots=(),
             read_fn: Callable | None = None,
             current_task: str = "") -> dict:
    """One side model call: no tools, no history mutation, honest result."""
    q = str(question or "").strip()
    if not q:
        return {"ok": False, "error": "empty_question", "answer": ""}
    if chat is None:
        return {"ok": False, "error": "no_model", "answer": ""}
    msgs = build_messages(history, q, files=files, roots=roots,
                          read_fn=read_fn, current_task=current_task)
    try:
        doc = chat(messages=msgs)
        from .model import first_choice_text
        answer = (first_choice_text(doc) or "").strip()
        if not answer:
            return {"ok": False, "error": "empty_answer", "answer": ""}
        masked, _ = mask_secrets(answer)
        return {"ok": True, "error": "", "answer": masked,
                "context_chars": sum(len(m.get("content") or "") for m in msgs)}
    except Exception as e:  # noqa: BLE001 — honest error, never a crash
        return {"ok": False, "error": type(e).__name__, "answer": ""}
