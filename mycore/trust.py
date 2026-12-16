"""mycore.trust — the turn's own receipt: what left this machine (car V-8).

The prior art survey (`docs/research/violoop_competitive_survey.md`) names one
thing no one else in this market can prove: a per-turn account of what left the
machine. This module is that account, and it is deliberately tiny — it holds
FACTS the transport already has (the host it spoke to, the bytes it wrote, the
bytes it read back) and never a prompt, a key, a header value or a file name.

Contract:

  * ONE TURN, ONE RECEIPT — the loop creates a `Turn`, every model attempt in
    that turn calls `call()`, and `summary()` is the sentence the surfaces
    show. A turn with no model call (a local tool run, an `/api/say`, a refusal
    before the wire) has NO receipt: `summary()` returns None, because "0 B"
    would be a claim about a request that never happened.
  * LOCAL IS NAMED LOCALLY — a loopback endpoint did not leave the machine, and
    the receipt says exactly that (`cloud: False`, host `this machine`) instead
    of dressing a localhost call up as a cloud one.
  * NO DERIVED NUMBERS — `sent_bytes` is the JSON body length the transport
    wrote; `received_bytes` is the body it read. Nothing is estimated from
    token counts (a token is not a byte, and the console already shows tokens).
  * BOUNDED — at most `MAX_CALLS` attempts are remembered; a runaway failover
    chain cannot grow the receipt without limit (and `calls` still counts them).

English-only source (repo i18n policy).
"""
from __future__ import annotations

from urllib.parse import urlsplit

MAX_CALLS = 16               # remembered attempts per turn (calls still counts)
LOCAL_LABEL = "this machine"  # the host name a loopback call is reported under
LOCAL_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "0.0.0.0", "[::1]"})


def human_bytes(n: int | float | None) -> str:
    """Bytes as a person reads them: SI units, one decimal above 1 kB.

    None (unknown) is an empty string, never "0 B" — a receipt that does not
    know a size must not claim it was zero."""
    if n is None:
        return ""
    try:
        val = float(n)
    except (TypeError, ValueError):
        return ""
    if val < 0:
        val = 0.0
    for unit, scale in (("GB", 1e9), ("MB", 1e6), ("kB", 1e3)):
        if val >= scale:
            return f"{val / scale:.1f} {unit}"
    return f"{int(val)} B"


def host_of(url: str | None) -> str:
    """The hostname a URL points at ("" when there is none).

    Only the host survives: paths, queries and userinfo are dropped here, so a
    key embedded in a URL cannot reach a receipt."""
    if not isinstance(url, str) or not url:
        return ""
    try:
        parts = urlsplit(url)
    except ValueError:
        return ""
    return (parts.hostname or "").strip().lower()


def is_local(host: str) -> bool:
    """True when a hostname never left this machine (loopback aliases only)."""
    return (host or "").strip().lower() in LOCAL_HOSTS


class Turn:
    """One turn's attempts. Cheap, thread-confined, never raises."""

    def __init__(self, max_calls: int = MAX_CALLS) -> None:
        self.max_calls = max(1, int(max_calls))
        self.calls = 0
        self._sent = 0
        self._received = 0
        self._sent_known = False
        self._received_known = False
        self._hosts: list[str] = []
        self._cloud = False

    def call(self, url: str | None, sent: int | None = None) -> None:
        """Record ONE attempt against `url` and the bytes it wrote. The write is
        booked BEFORE the transport runs, so a failed attempt still shows the
        bytes that left the machine (a receipt that only counts successes is
        not a receipt)."""
        self.calls += 1
        host = host_of(url) or LOCAL_LABEL
        if not is_local(host) and host != LOCAL_LABEL:
            self._cloud = True
        if self.calls <= self.max_calls:
            if host not in self._hosts:
                self._hosts.append(host)
            if type(sent) is int and sent >= 0:
                self._sent += sent
                self._sent_known = True

    def received(self, n: int | None = None) -> None:
        """Add bytes the transport read back. Unknown (None) stays unknown —
        never a fabricated zero."""
        if type(n) is int and n >= 0:
            self._received += n
            self._received_known = True

    def summary(self) -> dict | None:
        """The receipt, or None when nothing was attempted this turn."""
        if not self.calls:
            return None
        return {
            "calls": self.calls,
            "hosts": list(self._hosts),
            "cloud": self._cloud,
            "sent_bytes": self._sent if self._sent_known else None,
            "received_bytes": self._received if self._received_known else None,
            "sent": human_bytes(self._sent) if self._sent_known else "",
            "received": human_bytes(self._received) if self._received_known else "",
        }
