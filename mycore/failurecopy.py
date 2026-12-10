"""Car U-1 — what a failed model call MEANS, and what to do about it.

The kernel has always known the difference: a 401, a provider-side 500 and a
socket that never opened are three different events, and `modeltier` already
classifies them for failover decisions. What the three chat faces (console,
Telegram turn, scheduled job) painted was one sentence — `err.model` — so a
person reading it could not choose the next action.

This module is the ONE classifier plus the ONE line renderer:

  * the category set is CLOSED (`KINDS`); unknown text falls to `other`,
    which keeps the historical generic sentence;
  * the only thing lifted out of the note is a 3-digit HTTP status — the
    reason phrase, the upstream body and the endpoint list stay out of the
    reply (they can echo request content);
  * the timeout a line may quote is the caller's own configured budget
    (`model.effective_timeout`), never a number invented here.

The copy lives in the locale packs (`err.model.<kind>`), so a Chinese console
and a Chinese Telegram chat say the same thing in Chinese.
"""

from __future__ import annotations

import re
from typing import Callable

# Closed set. `other` keeps the historical generic sentence, so a failure we
# cannot name is never dressed up as one we can.
KINDS = ("auth", "notfound", "rate", "request", "server", "other_http",
         "timeout", "network", "protocol", "noupstream", "other")

_STATUS_RE = re.compile(r"HTTP (\d{3})")

#: statuses that mean "the credential is the problem"
_AUTH = frozenset({401, 403})
#: statuses that mean "the request itself is the problem" (no retry helps)
_REQUEST = frozenset({400, 405, 413, 415, 422})

#: which locale key each kind renders through ("" = the generic key).
#: A timeout has TWO templates: one quoting the caller's own budget and one
#: for a caller that does not know it — a quoted number is never invented.
_KEYS = {kind: f"err.model.{kind}" for kind in KINDS if kind != "other"}
_TIMEOUT_AT = "err.model.timeoutAt"


def classify(note: str | None) -> tuple[str, int | None]:
    """(kind, status) for one ModelError note. Pure, no I/O.

    `status` is the numeric HTTP code the note carried, or None when the
    failure never reached HTTP (transport / protocol / no upstream).
    """
    text = str(note or "")
    m = _STATUS_RE.search(text)
    if m:
        code = int(m.group(1))
        if code in _AUTH:
            return "auth", code
        if code == 404:
            return "notfound", code
        if code == 429:
            return "rate", code
        if code in _REQUEST:
            return "request", code
        if 500 <= code <= 599:
            return "server", code
        return "other_http", code
    low = text.lower()
    if "timeouterror" in low or "timed out" in low or "timeout" in low:
        return "timeout", None
    if "transport failure" in low:
        return "network", None
    if ("response is not json" in low
            or "missing 'choices'" in low or "missing \"choices\"" in low):
        return "protocol", None
    if "no upstream to attempt" in low:
        return "noupstream", None
    return "other", None


def key_for(kind: str) -> str:
    """The locale key for a kind (unknown kinds answer the generic key)."""
    return _KEYS.get(kind, "err.model")


def render(fmt: Callable[..., str], note: str | None,
           timeout_sec: float | int | None = None) -> tuple[str, str]:
    """(kind, localized line) for one failure.

    `fmt` is the host's own translator — `lambda key, **kw: i18n.fmt(lang,
    key, **kw)` in the console, `Service._t` in the service — so this module
    never guesses which language the person reads.

    Only the placeholders the chosen template actually carries are passed;
    `str.format` ignores nothing, so a stray `{code}` in a template without a
    status would raise. A status is therefore only offered when there is one.
    """
    kind, code = classify(note)
    kw: dict = {}
    if code is not None:
        kw["code"] = code
    key = key_for(kind)
    if kind == "timeout" and timeout_sec is not None:
        kw["sec"] = (int(timeout_sec) if float(timeout_sec).is_integer()
                     else round(float(timeout_sec), 1))
        key = _TIMEOUT_AT
    # A template that cannot be formatted (broken pack entry) falls back to
    # the English generic sentence — an honest line, never a raw "{code}".
    for candidate, args in ((key, kw), ("err.model", {})):
        try:
            return kind, fmt(candidate, **args)
        except Exception:  # noqa: BLE001 — copy never breaks a turn
            continue
    return kind, ""
