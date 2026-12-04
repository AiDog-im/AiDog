"""mycore.netguard — credential-bearing requests never follow a redirect
away from their original origin (audit P1-②).

Why this exists: ``urllib.request.HTTPRedirectHandler.redirect_request``
copies the ORIGINAL request headers onto the next hop. A host the owner
approved answers 302 with ``Location: https://attacker.example/…`` and the
``Authorization`` / ``x-api-key`` / ``Mcp-Session-Id`` header the first hop
was trusted with is delivered to the attacker, plus a HTTPS→HTTP downgrade
on the same host sends it in clear text.

The rule implemented here is deliberately narrow so no legitimate flow
changes:

  * a request with NO credential header keeps stock urllib behaviour
    (every redirect, every origin — directory GETs, keyless probes);
  * a request that carries a credential header may only be redirected
    within the SAME origin (scheme + host + effective port). Any other
    target — another host, another port, another scheme, HTTPS→HTTP —
    raises ``CredentialRedirectRefused`` BEFORE the header is forwarded.

The refusal never carries the URL, the query string or the header value:
its class NAME is the whole message (every caller in this repo reports
``type(...)`` / ``type(reason).__name__`` only), so an honest error can be
produced without leaking what was requested.

Two names, one meaning: ``CredentialRedirectRefused`` is the exception
(callers report ``type(e).__name__``), ``CrossOriginRedirectRefused`` is the
``URLError.reason`` object (callers that unwrap ``e.reason`` report that
class name instead). Both read as English in a log line.

A second, STRICTER rule lives here for transports that cannot be judged by
header name: ``OriginLockRedirectHandler`` / ``origin_lock_opener()`` refuse
EVERY cross-origin redirect (audit P1-③ — an MCP server may carry its
credential in any header name the owner chose). Same exception, same
zero-echo refusal.

``opener()`` / ``urlopen()`` build ONE stdlib opener whose only difference
from ``urllib.request.urlopen`` is the redirect handler above (the default
handler stack — proxy support included — is unchanged, because
``build_opener`` skips a default handler when an instance of it, or of a
subclass, is supplied).

Stdlib only; English comments (repo i18n policy).
"""
from __future__ import annotations

import threading
import urllib.error
import urllib.parse
import urllib.request

# Header names that carry a credential (lower-cased, compared case-insensitively).
SENSITIVE_HEADERS = frozenset({
    "authorization", "proxy-authorization", "x-api-key", "api-key", "apikey",
    "x-goog-api-key", "x-auth-token", "x-access-token", "x-session-token",
    "mcp-session-id", "cookie",
})

_DEFAULT_PORTS = {"http": 80, "https": 443}


class CrossOriginRedirectRefused:
    """The ``URLError.reason`` a refused redirect carries.

    Its CLASS NAME is what the callers report (``type(reason).__name__``);
    ``__str__`` is a plain English sentence with no URL, no query and no
    header value in it.
    """

    def __str__(self) -> str:  # pragma: no cover — cosmetic
        return ("cross-origin redirect refused: "
                "the request carries credentials")


class CredentialRedirectRefused(urllib.error.URLError):
    """Raised instead of following a redirect that would leave the origin
    of a credential-bearing request."""

    def __init__(self) -> None:
        super().__init__(CrossOriginRedirectRefused())


class OriginLockRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Refuses EVERY cross-origin redirect, credential header or not
    (audit P1-③).

    `CredAwareRedirectHandler` decides by header NAME, which cannot work
    for a protocol that lets the owner pick any header name: an MCP server
    configured with ``X-Vendor-Auth: $SLOT`` carries a resolved credential
    on every request while looking header-less to `carries_credentials`.
    MCP's HTTP transport therefore installs THIS handler instead: an MCP
    request always carries owner configuration (URL, headers, session id),
    so there is no keyless case to preserve — only the SAME origin may be
    followed, exactly like the credential-bearing rule above.
    """

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        if not same_origin(req.full_url, newurl):
            raise CredentialRedirectRefused()
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def carries_credentials(req: urllib.request.Request) -> bool:
    """True when the request carries at least one sensitive header."""
    try:
        items = req.header_items()
    except Exception:  # noqa: BLE001 — an unreadable header set = fail closed
        return True
    for name, _value in items:
        if str(name).lower() in SENSITIVE_HEADERS:
            return True
    return False


def origin_of(url: str) -> tuple[str, str, int | None] | None:
    """(scheme, host, effective port) of an http(s) URL; None when the URL
    is not an http(s) URL at all (a non-http target is never same-origin
    with an http(s) request, so callers treat None as "different")."""
    try:
        parts = urllib.parse.urlsplit(url)
        port = parts.port
    except ValueError:
        return None
    scheme = (parts.scheme or "").lower()
    if scheme not in _DEFAULT_PORTS:
        return None
    host = (parts.hostname or "").lower()
    if not host:
        return None
    return scheme, host, port if port is not None else _DEFAULT_PORTS[scheme]


def same_origin(a: str, b: str) -> bool:
    """True when both URLs share scheme + host + effective port.

    Scheme is part of the origin, so a HTTPS→HTTP downgrade on the very same
    host is NOT same-origin and is refused for a credential-bearing request.
    """
    oa, ob = origin_of(a), origin_of(b)
    return oa is not None and oa == ob


class CredAwareRedirectHandler(urllib.request.HTTPRedirectHandler):
    """Stock redirect handling, except a credential-bearing request that
    would leave its origin raises instead of forwarding the header."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        if carries_credentials(req) and not same_origin(req.full_url, newurl):
            raise CredentialRedirectRefused()
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_lock = threading.Lock()
_OPENER: urllib.request.OpenerDirector | None = None
_ORIGIN_OPENER: urllib.request.OpenerDirector | None = None


def opener() -> urllib.request.OpenerDirector:
    """The shared guarded opener (built once; OpenerDirector is safe to
    share across threads exactly like urllib's own module-level opener)."""
    global _OPENER
    with _lock:
        if _OPENER is None:
            _OPENER = urllib.request.build_opener(CredAwareRedirectHandler())
        return _OPENER


def origin_lock_opener() -> urllib.request.OpenerDirector:
    """The shared ORIGIN-LOCKED opener (built once): every cross-origin
    redirect is refused, whatever headers the request carries. This is the
    opener `mycore.mcp`'s HTTP transport uses (audit P1-③)."""
    global _ORIGIN_OPENER
    with _lock:
        if _ORIGIN_OPENER is None:
            _ORIGIN_OPENER = urllib.request.build_opener(
                OriginLockRedirectHandler())
        return _ORIGIN_OPENER


def urlopen(req, timeout: float | None = None):
    """``urllib.request.urlopen`` with the credential-redirect guard.

    A request with NO credential header takes the stock path unchanged (no
    guard is needed and none is installed — byte-identical behaviour for
    every keyless fetch); only a credential-bearing request rides the
    guarded opener."""
    if not carries_credentials(req):
        return urllib.request.urlopen(req, timeout=timeout)
    return opener().open(req, timeout=timeout)
