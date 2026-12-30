"""mycore.errorguide \u2014 unified error classification, partial results and gaps.

Every failure becomes one three-part answer for the UI and voice:

  what  what happened (plain words)
  why   one-sentence reason
  next  the next step / button

Each classification also carries model guidance (`retry`, `switch_route`,
`ask_user`, `fix_config`), a `voice_text` Chinese sentence for spoken errors,
and stable type words (`network`, `auth`, `rate_limit`, `timeout`, `config`,
`permission`, `not_found`, `validation`, `upstream`, `unknown`).

Partial results and timeouts keep completed output and state exactly what is
unfinished; incomplete searches say what gap remains; preserving a
conversation on failure never resets or truncates the messages/context.

Stdlib only. English source; Chinese voice copy is unicode escapes.
"""
from __future__ import annotations

TYPES = ("network", "auth", "rate_limit", "timeout", "config",
         "permission", "not_found", "validation", "upstream", "unknown")

_LIBRARY = {
    "network": {
        "what": "The network request did not complete",
        "why": "The connection could not reach the remote service",
        "next": "Check the network and try again",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u7f51\u7edc\u8bf7\u6c42\u6ca1\u6709\u5b8c\u6210\u3002\u4e3a\u4ec0\u4e48\uff1a\u65e0\u6cd5\u8fde\u63a5\u5230\u8fdc\u7aef\u670d\u52a1\u3002\u4e0b\u4e00\u6b65\uff1a\u68c0\u67e5\u7f51\u7edc\u540e\u518d\u8bd5\u3002",
        "retry": True, "switch_route": False, "ask_user": False,
        "fix_config": False,
    },
    "auth": {
        "what": "Authentication did not pass",
        "why": "The credential is invalid or expired",
        "next": "Check the key or sign in again",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u8ba4\u8bc1\u6ca1\u6709\u901a\u8fc7\u3002\u4e3a\u4ec0\u4e48\uff1a\u51ed\u636e\u65e0\u6548\u6216\u5df2\u8fc7\u671f\u3002\u4e0b\u4e00\u6b65\uff1a\u68c0\u67e5\u5bc6\u94a5\u6216\u91cd\u65b0\u767b\u5f55\u3002",
        "retry": False, "switch_route": True, "ask_user": False,
        "fix_config": True,
    },
    "rate_limit": {
        "what": "Requests are too frequent",
        "why": "The service temporarily limited the rate",
        "next": "Wait a moment and try again",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u8bf7\u6c42\u592a\u9891\u7e41\u3002\u4e3a\u4ec0\u4e48\uff1a\u670d\u52a1\u6682\u65f6\u9650\u5236\u4e86\u901f\u5ea6\u3002\u4e0b\u4e00\u6b65\uff1a\u7a0d\u7b49\u7247\u523b\u540e\u518d\u8bd5\u3002",
        "retry": True, "switch_route": True, "ask_user": False,
        "fix_config": False,
    },
    "timeout": {
        "what": "The operation timed out",
        "why": "No result arrived within the time limit",
        "next": "Retry once or switch to another route",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u64cd\u4f5c\u8d85\u65f6\u4e86\u3002\u4e3a\u4ec0\u4e48\uff1a\u5728\u9650\u5b9a\u65f6\u95f4\u5185\u6ca1\u6709\u6536\u5230\u7ed3\u679c\u3002\u4e0b\u4e00\u6b65\uff1a\u91cd\u8bd5\u4e00\u6b21\uff0c\u6216\u6362\u4e00\u6761\u7ebf\u8def\u3002",
        "retry": True, "switch_route": True, "ask_user": False,
        "fix_config": False,
    },
    "config": {
        "what": "The configuration has a problem",
        "why": "A required setting is missing or malformed",
        "next": "Open settings and check the configuration",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u914d\u7f6e\u6709\u95ee\u9898\u3002\u4e3a\u4ec0\u4e48\uff1a\u7f3a\u5c11\u5fc5\u8981\u914d\u7f6e\u6216\u683c\u5f0f\u4e0d\u6b63\u786e\u3002\u4e0b\u4e00\u6b65\uff1a\u6253\u5f00\u8bbe\u7f6e\u68c0\u67e5\u914d\u7f6e\u3002",
        "retry": False, "switch_route": False, "ask_user": False,
        "fix_config": True,
    },
    "permission": {
        "what": "This action is not permitted",
        "why": "The current identity is not allowed to do it",
        "next": "Ask the owner to confirm access",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u6ca1\u6709\u6743\u9650\u6267\u884c\u8fd9\u4e2a\u64cd\u4f5c\u3002\u4e3a\u4ec0\u4e48\uff1a\u5f53\u524d\u8eab\u4efd\u4e0d\u5141\u8bb8\u8fd9\u6837\u505a\u3002\u4e0b\u4e00\u6b65\uff1a\u8bf7\u4e3b\u4eba\u786e\u8ba4\u6743\u9650\u540e\u518d\u8bd5\u3002",
        "retry": False, "switch_route": False, "ask_user": True,
        "fix_config": False,
    },
    "not_found": {
        "what": "The target was not found",
        "why": "The item does not exist or was removed",
        "next": "Check the name and try again",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u6ca1\u6709\u627e\u5230\u76ee\u6807\u3002\u4e3a\u4ec0\u4e48\uff1a\u9879\u76ee\u4e0d\u5b58\u5728\u6216\u5df2\u88ab\u79fb\u9664\u3002\u4e0b\u4e00\u6b65\uff1a\u68c0\u67e5\u540d\u79f0\u540e\u518d\u8bd5\u3002",
        "retry": False, "switch_route": False, "ask_user": False,
        "fix_config": False,
    },
    "validation": {
        "what": "The input format is not valid",
        "why": "The submitted content does not meet the requirements",
        "next": "Fix it as prompted and submit again",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u8f93\u5165\u683c\u5f0f\u4e0d\u6b63\u786e\u3002\u4e3a\u4ec0\u4e48\uff1a\u63d0\u4ea4\u7684\u5185\u5bb9\u4e0d\u7b26\u5408\u8981\u6c42\u3002\u4e0b\u4e00\u6b65\uff1a\u6309\u63d0\u793a\u4fee\u6539\u540e\u518d\u63d0\u4ea4\u3002",
        "retry": False, "switch_route": False, "ask_user": False,
        "fix_config": False,
    },
    "upstream": {
        "what": "The upstream service returned an error",
        "why": "The remote model or service responded abnormally",
        "next": "Retry or switch to another route",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u4e0a\u6e38\u670d\u52a1\u51fa\u9519\u4e86\u3002\u4e3a\u4ec0\u4e48\uff1a\u8fdc\u7aef\u6a21\u578b\u6216\u670d\u52a1\u8fd4\u56de\u4e86\u5f02\u5e38\u3002\u4e0b\u4e00\u6b65\uff1a\u91cd\u8bd5\uff0c\u6216\u6362\u4e00\u6761\u7ebf\u8def\u3002",
        "retry": True, "switch_route": True, "ask_user": False,
        "fix_config": False,
    },
    "unknown": {
        "what": "An error occurred",
        "why": "The cause is not clear yet",
        "next": "Check the log or ask the owner to handle it",
        "zh": "\u53d1\u751f\u4e86\u4ec0\u4e48\uff1a\u51fa\u73b0\u4e86\u4e00\u4e2a\u9519\u8bef\u3002\u4e3a\u4ec0\u4e48\uff1a\u539f\u56e0\u6682\u65f6\u4e0d\u660e\u3002\u4e0b\u4e00\u6b65\uff1a\u67e5\u770b\u65e5\u5fd7\u6216\u8bf7\u4e3b\u4eba\u5904\u7406\u3002",
        "retry": False, "switch_route": False, "ask_user": True,
        "fix_config": False,
    },
}

_KEYWORDS = (
    ("rate_limit", ("rate limit", "too many requests", "quota exceeded",
                    "429")),
    ("timeout", ("timeout", "timed out", "deadline exceeded", "504", "408")),
    ("auth", ("unauthorized", "forbidden", "authentication", "invalid api key",
              "401", "403")),
    ("permission", ("permission denied", "access denied", "not permitted")),
    ("config", ("not configured", "missing config", "invalid json",
                "configuration", "bad config")),
    ("not_found", ("not found", "no such", "404")),
    ("validation", ("validation", "invalid input", "bad request", "422",
                    "400")),
    ("upstream", ("internal server error", "bad gateway", "unavailable",
                  "upstream", "500", "502", "503")),
    ("network", ("connection", "connect", "dns", "network", "econnrefused",
                 "unreachable", "socket")),
)


def _detect(status, text, kind) -> str:
    clean_kind = str(kind or "").strip().lower()
    if clean_kind in TYPES:
        return clean_kind
    if status is not None:
        try:
            code = int(status)
            if code in (401, 403):
                return "auth"
            if code == 429:
                return "rate_limit"
            if code in (408, 504):
                return "timeout"
            if code == 404:
                return "not_found"
            if code in (400, 422):
                return "validation"
            if 500 <= code <= 599:
                return "upstream"
        except (TypeError, ValueError):
            pass
    low = str(text or "").lower()
    for name, words in _KEYWORDS:
        if any(word in low for word in words):
            return name
    return "unknown"


def classify_error(error=None, *, status=None, message: str = "",
                   kind: str = "") -> dict:
    """Classify any error into the unified three-part guide."""
    text_parts = [str(message or "")]
    status_code = status
    err_kind = kind
    if isinstance(error, dict):
        text_parts.append(str(error.get("message") or error.get("error") or
                              error.get("detail") or ""))
        status_code = status_code if status_code is not None else error.get(
            "status", error.get("status_code"))
        err_kind = err_kind or str(error.get("kind") or error.get("code") or "")
    elif error is not None:
        code_attr = getattr(error, "status_code", None)
        if code_attr is None:
            code_attr = getattr(error, "status", None)
        if status_code is None and code_attr is not None:
            status_code = code_attr
        code_word = getattr(error, "code", "")
        if not err_kind and isinstance(code_word, str):
            err_kind = code_word
        text_parts.append(str(error))
        text_parts.append(type(error).__name__)
    text = " ".join(p for p in text_parts if p)
    name = _detect(status_code, text, err_kind)
    row = _LIBRARY[name]
    return {
        "ok": True,
        "type": name,
        "status": status_code,
        "what": row["what"],
        "why": row["why"],
        "next": row["next"],
        "headline": row["what"],
        "reason": row["why"],
        "suggestion": row["next"],
        "retry": bool(row["retry"]),
        "switch_route": bool(row["switch_route"]),
        "ask_user": bool(row["ask_user"]),
        "fix_config": bool(row["fix_config"]),
        "voice_text": row["zh"],
        "voice_lang": "zh",
        "message": str(text)[:400],
    }


def voice_error_text(error=None, *, status=None, message: str = "",
                     kind: str = "") -> str:
    return classify_error(error, status=status, message=message,
                          kind=kind)["voice_text"]


def render_ui(classified: dict) -> dict:
    """Three-part UI block: what happened / why / next step."""
    if not isinstance(classified, dict):
        classified = classify_error(classified)
    return {"headline": classified.get("what", ""),
            "reason": classified.get("why", ""),
            "action": classified.get("next", ""),
            "type": classified.get("type", "unknown"),
            "retry": bool(classified.get("retry")),
            "switch_route": bool(classified.get("switch_route"))}


def partial_result(done, pending=(), *, timeout: bool = False,
                   error=None, limit: int = 50) -> dict:
    """Keep completed results and state exactly what remains unfinished."""
    finished = list(done or [])[:max(1, int(limit))]
    left = list(pending or [])[:max(1, int(limit))]
    total = len(list(done or [])) + len(list(pending or []))
    complete = not left and not timeout
    note = ""
    if not complete:
        parts = [f"Completed {len(finished)} of {total} items"]
        if left:
            parts.append(f"{len(left)} unfinished")
        if timeout:
            parts.append("stopped by timeout")
        note = "; ".join(parts) + ". Completed results are kept."
    return {
        "ok": True,
        "complete": complete,
        "partial": not complete,
        "timeout": bool(timeout),
        "results": finished,
        "unfinished": left,
        "total": total,
        "completed": len(finished),
        "note": note,
        "error": (classify_error(error) if error is not None else None),
    }


def search_gap(query: str, hits, *, partial: bool = False,
               missing_sources=(), truncated: bool = False) -> dict:
    """Never claim a complete search when there is a gap."""
    rows = list(hits or [])
    gaps: list[str] = []
    if partial:
        gaps.append("some sources could not be searched")
    for name in list(missing_sources or [])[:20]:
        if str(name) and str(name) not in gaps:
            gaps.append(f"source unavailable: {name}")
    if truncated:
        gaps.append("result cap reached")
    if not rows and not gaps:
        gaps.append("no matching results found")
    complete = bool(rows) and not gaps
    q = str(query or "")[:200]
    if complete:
        note = f"Showing complete local results for {q!r}."
    else:
        detail = "; ".join(gaps)
        note = (f"Results for {q!r} are incomplete: {detail}. "
                "This is not a complete answer.")
    return {"ok": True, "query": q, "hits": rows, "count": len(rows),
            "complete": complete, "gaps": gaps, "note": note}


def preserve_conversation(messages, *, error=None, partial=None) -> dict:
    """A failure never resets or drops conversation context."""
    kept = [dict(m) if isinstance(m, dict) else m for m in (messages or [])]
    return {
        "ok": True,
        "messages": kept,
        "preserved": len(kept),
        "reset": False,
        "context_intact": True,
        "error": (classify_error(error) if error is not None else None),
        "partial": partial,
        "note": ("The conversation was kept intact after the failure."
                 if error is not None else ""),
    }
