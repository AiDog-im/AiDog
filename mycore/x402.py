"""mycore.x402 — W3 x402 READ-ONLY dry run: parse the challenge, quote, stop.

x402 is the HTTP 402 paid-call protocol (Apache-2.0 standard; research:
``docs/research/web3_phase2_chain_dex_wallet.md`` row "x402", W3 row in
``docs/research/web3_phase2_entry_plan.md`` — "read-only first, real payment
still follows the threshold rules"). A resource server answers a request
with ``402 Payment Required`` plus a ``PAYMENT-REQUIRED`` header (v2; the v1
spelling is ``PAYMENT-REQ``) carrying Base64-encoded JSON payment
requirements: which schemes/networks it accepts, the amount in ATOMIC UNITS
of an asset, the ``payTo`` address and a ``maxTimeoutSeconds`` window.

This module implements exactly ONE half of that protocol — the client's
FIRST request and the parsing of its challenge — and then stops. It is the
pilot's dry run (owner decree: "x402 read-only paid calls, dry run first").

Hard contracts, enforced here and asserted by ``mycore/tests/run.py``
(behavioral, against a spy transport, plus source-level):

1. NO PAYMENT HALF EXISTS. One GET per quote; no payment-proof header is
   ever constructed; no signing code, key material or credential slot is
   imported (there is no wallet in this product); no second-request code
   path exists, so the protocol's retry-with-payment step cannot be reached
   even by accident. There is no function in this file that can move value.
2. OPT-IN AND FAIL-CLOSED. The settings partition ``x402`` ships
   ``{"enabled": false, "endpoints": []}``. ``enabled`` must be a real
   ``True`` (not "yes", not 1) AND the requested URL must exactly match one
   of ``x402.endpoints`` (after strip) BEFORE any network I/O happens. A
   missing, malformed or unreadable settings block collapses to off. An
   endpoint that is not on the owner's list is refused — this module never
   discovers or scans; the owner names every URL it may touch.
3. ONE OUTBOUND POLICY. The fetch reuses ``mycore.tools``
   ``outbound_config/opener/reason`` (the ``prosearch`` precedent: two
   policies drift, one is the point) — including the fail-closed ``bad_url``
   refusal and the https+proxy-auth guard. Never re-implemented here.
4. AUDIT TRAIL, ZERO CREDENTIAL. Every parsed challenge is recorded in the
   state dir (``x402_quotes.json``, atomic write, bounded) as status
   ``dry-run`` — the record holds what the SERVER offered (public protocol
   data) and never a credential, because this module reads no slot, no key
   and no environment variable beyond the settings file. Nothing is logged
   to stderr; the tool result is the only surface that shows the quote, and
   the owner asked for exactly that.
5. NO REDIRECT, NO SECOND HOST (audit P2). The allow-list check names one
   URL; a 3xx would turn it into an open fetcher. Every 3xx is refused
   before the next hop is contacted (``RefuseRedirect``), and the response
   URL is re-checked against the requested one as a belt — a quote is only
   ever produced by the endpoint the owner listed, and the refusal text
   carries no URL.
5. MISSING STAYS MISSING. A field the server did not send is absent from
   the record — no amount, asset, address, rate or expiry is ever invented.
   The only derived number is ``expires_at`` = receipt time +
   ``maxTimeoutSeconds``, computed only when the server stated the window.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable

from lib import profile_paths as pp  # noqa: E402  (settings + state seams)

# Polite, TRUTHFUL identification: this is the product's own fetcher, named
# as such — no browser spoofing, no credential in the header.
USER_AGENT = "aidog/0.5 (+https://aidog.im; x402 dry-run quote)"

# Bounds (every one of these is a refusal, never a silent truncation of the
# protocol data we quote back).
DEFAULT_TIMEOUT = 15.0
MAX_ENDPOINTS = 8               # owner-allow-listed URLs, at most this many
MAX_ENDPOINT_LEN = 2048
MAX_CHALLENGE_HEADER = 16384    # the PAYMENT-REQUIRED header we will parse
MAX_BODY = 65536                # bytes read from any response
QUOTE_MAX = 100                 # audit records kept, newest win
LIST_MAX_LINES = 40             # compact list output cap

QUOTE_STORE_NAME = "x402_quotes.json"

# v1 field spelling (maxAmountRequired) is accepted next to v2's `amount`;
# both are atomic-unit strings — never converted, never summed.
_AMOUNT_KEYS = ("amount", "maxAmountRequired")
_ACCEPT_KEYS = ("scheme", "network", "asset", "payTo", "resource",
                "description", "mimeType")
_TOP_KEYS = ("x402Version", "resource", "error")

_store_lock = threading.Lock()


class X402Error(RuntimeError):
    """Honest x402 failure; never contains a credential (there are none)."""


class RefuseRedirect(urllib.request.HTTPRedirectHandler):
    """Audit P2: the quote fetch NEVER follows a 3xx.

    The allow-list gate checked exactly the URL the owner named; urllib's
    default redirect handler would GET whatever the first hop answers with
    (a URL nobody approved) and copy our headers onto it. The refusal is
    raised from ``redirect_request`` — the next hop is contacted by
    ``HTTPRedirectHandler.http_error_302`` only AFTER this method returns,
    so a refused redirect costs ZERO requests to the target. The message
    carries no URL (same rule as every x402 refusal): the caller sees the
    policy, never the destination."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: N802
        try:
            fp.close()          # the first hop's body: owned by us now
        except Exception:  # noqa: BLE001 — a closed socket is not a crash
            pass
        raise X402Error(
            "endpoint answered a redirect — the x402 quote fetch refuses "
            "every 3xx and never follows it (list the FINAL URL in "
            "x402.endpoints; no request was made to the redirect target)")


_NO_REDIRECT_OPENER = urllib.request.build_opener(RefuseRedirect())
"""The direct-path opener: stock handler stack minus redirects (the
allow-listed URL must answer by itself). Built once, like urllib's own."""


# ------------------------------------------------------------- settings ----

def _endpoint_ok(item) -> bool:
    """One allow-list entry: a plain http(s) URL with a host, no userinfo,
    no control chars. ``urlsplit`` itself raises on some malformed shapes
    (an unclosed IPv6 bracket) — those are simply not OK, never a crash."""
    if not isinstance(item, str) or not item \
            or len(item) > MAX_ENDPOINT_LEN or "\x00" in item \
            or "\n" in item or "\r" in item \
            or not item.startswith(("http://", "https://")):
        return False
    try:
        parts = urllib.parse.urlsplit(item)
    except ValueError:
        return False
    return "@" not in (parts.netloc or "") and bool(parts.hostname)


def x402_validate(doc) -> tuple[dict, list[str]]:
    """Grammar for the settings ``x402`` partition (web/server calls this
    next to the runtime read — the ``outbound_validate`` precedent).

    Keys: ``enabled`` (a real bool) and ``endpoints`` (a list of at most
    MAX_ENDPOINTS http(s) URLs, no userinfo, a host required). Partial
    patches are legal: only the fields present come back for merging. The
    offending VALUE is never echoed — an endpoint string is owner config
    and stays out of error text, same rule as the proxy URL."""
    if not isinstance(doc, dict):
        return {}, ["x402 must be an object"]
    errors: list[str] = []
    clean: dict = {}
    for key in doc:
        if key not in ("enabled", "endpoints"):
            errors.append("x402 accepts only enabled and endpoints")
    if "enabled" in doc:
        if isinstance(doc["enabled"], bool):
            clean["enabled"] = doc["enabled"]
        else:
            errors.append("x402.enabled must be a boolean")
    if "endpoints" in doc:
        lst = doc["endpoints"]
        if not isinstance(lst, list):
            errors.append("x402.endpoints must be a list")
        elif len(lst) > MAX_ENDPOINTS:
            errors.append(f"x402.endpoints accepts at most {MAX_ENDPOINTS} "
                          "entries")
        else:
            bad = not all(_endpoint_ok(item) for item in lst)
            if bad:
                errors.append("x402.endpoints entries must be http(s) URLs "
                              "of at most "
                              f"{MAX_ENDPOINT_LEN} chars with a host and no "
                              "embedded credentials")
            elif len(set(lst)) != len(lst):
                errors.append("x402.endpoints entries must be unique")
            else:
                clean["endpoints"] = list(lst)
    return clean, errors


def settings_block(doc=None) -> dict:
    """Fail-closed read of the ``x402`` partition -> {"enabled", "endpoints"}.

    ``doc`` is a test seam (production callers pass nothing and read the
    settings file). Anything unusable — unreadable file, non-object block,
    a non-bool ``enabled``, a non-list ``endpoints`` — collapses to OFF.
    Only values that pass ``x402_validate`` survive, so a hand-edited file
    can widen the gate by exactly what the grammar allows and nothing else."""
    if doc is None:
        try:
            doc = json.loads(pp.settings_path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
    if not isinstance(doc, dict):
        return {"enabled": False, "endpoints": []}
    block = doc.get("x402")
    if not isinstance(block, dict):
        return {"enabled": False, "endpoints": []}
    clean, errors = x402_validate(block)
    if errors:
        return {"enabled": False, "endpoints": []}
    return {"enabled": clean.get("enabled") is True,
            "endpoints": tuple(clean.get("endpoints") or ())}


# ------------------------------------------------------------- transport ---

# transport(url, timeout) -> (status, headers(lower-cased keys), body text)
Transport = Callable[[str, float], "tuple[int, dict, str]"]


def _lower(headers) -> dict:
    try:
        return {str(k).lower(): str(v) for k, v in headers.items()}
    except (AttributeError, TypeError):
        return {}


def _fetch(url: str, timeout: float) -> tuple[int, dict, str]:
    """The ONE request. GET only, through the owner's single outbound policy.

    A 402 arrives as ``urllib``'s HTTPError — the status and headers ARE the
    answer here, so they are captured instead of raised past. Transport
    failures carry the policy's honest word (``outbound_reason`` when the
    proxy is on) and never a fallback to a different route."""
    from . import tools  # local import: keeps this module's import surface flat
    cfg = tools.outbound_config()
    if cfg["state"] == "bad_url":
        # enabled + unusable proxy URL is a broken POLICY, never an
        # invitation to go direct (car H §3.4 fail-closed semantics).
        raise X402Error("proxy fetch failed (bad_url)")
    if cfg["state"] == "ready" and url.startswith("https://") \
            and tools._proxy_auth_header():
        # same leak guard as http_fetch: stdlib would deliver the proxy
        # credential to the ORIGIN inside the CONNECT tunnel — refuse.
        raise X402Error("proxy fetch failed (auth)")
    req = urllib.request.Request(url, method="GET", headers={
        "User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        if cfg["state"] == "ready":
            with tools.outbound_opener(
                    cfg, redirect_handler=RefuseRedirect()).open(
                        req, timeout=timeout) as resp:
                return _answer(url, resp)
        with _NO_REDIRECT_OPENER.open(req, timeout=timeout) as resp:
            return _answer(url, resp)
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read(MAX_BODY).decode("utf-8", "replace")
        except OSError:
            pass
        return e.code, _lower(e.headers), body
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        if cfg["state"] == "ready":
            raise X402Error(
                f"proxy fetch failed ({tools.outbound_reason(e)})") from None
        raise X402Error(f"fetch failed: {type(e).__name__}") from None


def _answer(url: str, resp) -> tuple[int, dict, str]:
    """Read one opened response, refusing anything that is NOT the URL we
    asked for (belt over the no-redirect handler: a transport that
    normalized or rewrote the target is still a target nobody listed)."""
    final = resp.geturl()
    if isinstance(final, str) and final != url:
        raise X402Error("endpoint answered from a different URL than the "
                        "allow-listed one — quote refused (no payment "
                        "challenge read)")
    status = int(getattr(resp, "status", 200) or 200)
    if 300 <= status < 400:
        raise X402Error("endpoint answered a redirect — the x402 quote "
                        "fetch refuses every 3xx (no request was made to "
                        "the redirect target)")
    return status, _lower(resp.headers), \
        resp.read(MAX_BODY).decode("utf-8", "replace")


# -------------------------------------------------------------- parsing ----

def _decode_json(text: str) -> dict | None:
    """Base64 (padding-tolerant) then raw JSON -> dict, else None.

    The spec says Base64-encoded JSON; a server that sends plain JSON in
    the same slot is parsed too — parsing more honestly is not inventing
    anything, and an undecodable blob stays an honest None."""
    if not isinstance(text, str) or not text.strip():
        return None
    raw = text.strip()
    for candidate in (raw, raw + "=" * (-len(raw) % 4)):
        try:
            doc = json.loads(base64.b64decode(
                candidate.translate({ord(c): None for c in " \t\r\n"}),
                validate=False).decode("utf-8", "replace"))
            if isinstance(doc, dict):
                return doc
        except Exception:  # noqa: BLE001 — try the next spelling
            pass
    try:
        doc = json.loads(raw)
        return doc if isinstance(doc, dict) else None
    except ValueError:
        return None


def _number(val) -> float | None:
    """A real, positive, non-bool number -> float, else None (no guessing)."""
    if isinstance(val, bool) or not isinstance(val, (int, float)):
        return None
    val = float(val)
    return val if val > 0 else None


def _accept(item: dict, received_at: float) -> dict:
    """One `accepts` entry -> the fields the server actually stated.

    Unknown keys are dropped on purpose (the record is our parsed view, not
    a passthrough); a malformed value is omitted rather than repaired; the
    derived ``expires_at`` appears only when ``maxTimeoutSeconds`` was a
    usable number — receipt time + window, nothing else invented."""
    out: dict = {}
    for key in _ACCEPT_KEYS:
        if key in item and isinstance(item[key], (str, int, float)) \
                and not isinstance(item[key], bool):
            out[key] = item[key]
    amount = None
    for key in _AMOUNT_KEYS:
        if key in item and isinstance(item[key], (str, int)) \
                and not isinstance(item[key], bool):
            amount = item[key]
            break
    if amount is not None:
        out["amount"] = amount
    if "extra" in item and isinstance(item["extra"], dict):
        out["extra"] = item["extra"]
    window = _number(item.get("maxTimeoutSeconds"))
    if window is not None:
        out["maxTimeoutSeconds"] = window
        out["expires_at"] = received_at + window
    return out


def parse_challenge(status: int, headers: dict, body: str, *,
                    received_at: float | None = None) -> dict:
    """HTTP response -> the structured payment challenge.

    Requires status 402 (anything else is an honest refusal naming the
    status — a 200 means the endpoint served without payment and there is
    nothing to quote). The challenge is read from the ``payment-required``
    header first, the v1 ``payment-req`` header second, a JSON body third.
    Every field the server omitted stays omitted."""
    if status != 402:
        raise X402Error(f"endpoint answered HTTP {status} — no payment "
                        "challenge to quote")
    source = None
    doc = None
    hdrs = _lower(headers)
    for header in ("payment-required", "payment-req"):
        raw = hdrs.get(header)
        if isinstance(raw, str) and raw:
            if len(raw) > MAX_CHALLENGE_HEADER:
                raise X402Error("payment challenge header too large to parse")
            doc = _decode_json(raw)
            if isinstance(doc, dict):
                source = "header"
                break
    if not isinstance(doc, dict):
        doc = _decode_json(body)
        if isinstance(doc, dict):
            source = "body"
    if not isinstance(doc, dict):
        raise X402Error("402 response carried no parseable payment challenge")
    raw_accepts = doc.get("accepts")
    if not isinstance(raw_accepts, list) or not raw_accepts:
        raise X402Error("payment challenge listed no acceptable payment "
                        "requirements")
    received = time.time() if received_at is None else received_at
    accepts = [_accept(item, received) for item in raw_accepts
               if isinstance(item, dict)]
    if not accepts:
        raise X402Error("payment challenge listed no usable payment "
                        "requirements")
    challenge: dict = {"accepts": accepts, "source": source}
    for key in _TOP_KEYS:
        if key in doc:
            challenge[key] = doc[key]
    return challenge


# ----------------------------------------------------------- audit store ---

def _store_path(state_dir: str | Path | None = None) -> Path:
    root = Path(state_dir) if state_dir else pp.state_dir()
    return Path(root) / QUOTE_STORE_NAME


def _load_store(path: Path) -> dict:
    """Reader: missing/corrupt file = EMPTY store (fail-closed for reads:
    no record -> nothing quoted, never a crash)."""
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        doc = {}
    quotes = doc.get("quotes") if isinstance(doc, dict) else None
    return {"quotes": quotes if isinstance(quotes, dict) else {}}


def _save_store(path: Path, store: dict) -> None:
    """Atomic write: a reader never observes a half-written record file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(store, ensure_ascii=True, indent=1,
                              sort_keys=True), encoding="utf-8")
    os.replace(tmp, path)


def _insert(store: dict, record: dict) -> None:
    quotes = store["quotes"]
    quotes[record["id"]] = record
    if len(quotes) > QUOTE_MAX:
        for qid in sorted(quotes,
                          key=lambda q: _created(quotes.get(q)))[
                              :len(quotes) - QUOTE_MAX]:
            quotes.pop(qid, None)


def _created(rec) -> float:
    val = rec.get("created_at") if isinstance(rec, dict) else None
    return val if isinstance(val, (int, float)) and not isinstance(val, bool) \
        else 0.0


# ------------------------------------------------------------------ quote --

def quote(url: str, *, transport: Transport | None = None,
          timeout: float = DEFAULT_TIMEOUT, settings: dict | None = None,
          state_dir: str | Path | None = None) -> str:
    """W3 DRY RUN: request one owner-allow-listed endpoint, parse the 402
    challenge, record the quote, return what WOULD be paid.

    Gate order (every gate fires BEFORE the request): settings enabled (real
    True) -> URL on the owner's endpoint list -> one GET -> challenge parse
    -> audit record. Nothing is signed, nothing is sent, and no code in this
    module can do either — the tool result says so out loud.

    ``settings`` and ``transport`` are test seams; production callers pass
    neither and get the settings file plus the policy-bound GET."""
    if not isinstance(url, str) or not url.strip():
        raise X402Error("url is required for action=quote")
    url = url.strip()
    cfg = settings_block(settings)
    if not cfg["enabled"]:
        raise X402Error("x402 is disabled — set x402.enabled true and list "
                        "the endpoint in x402.endpoints (settings), then ask "
                        "again; no request was made")
    if url not in cfg["endpoints"]:
        raise X402Error("endpoint is not on the owner's x402.endpoints "
                        "allow-list — add it to the settings first; no "
                        "request was made")
    fetch = transport or _fetch
    status, headers, body = fetch(url, timeout)
    challenge = parse_challenge(status, headers, body)
    accepts = challenge["accepts"]
    expiries = [a["expires_at"] for a in accepts
                if isinstance(a.get("expires_at"), (int, float))]
    record = {
        "id": "x4_" + secrets.token_hex(6),
        "url": url,
        "created_at": time.time(),
        "status": "dry-run",
        "source": challenge.get("source"),
        "challenge": {k: challenge[k] for k in _TOP_KEYS if k in challenge},
        "accepts": accepts,
        "earliest_expiry": min(expiries) if expiries else None,
    }
    path = _store_path(state_dir)
    with _store_lock:
        store = _load_store(path)
        _insert(store, record)
        try:
            _save_store(path, store)
        except OSError as e:
            raise X402Error(
                f"audit store write failed: {type(e).__name__}") from None
    return _format_quote(url, record)


def _iso(ts) -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _format_quote(url: str, rec: dict) -> str:
    lines = [
        "x402 DRY RUN — challenge parsed; nothing was signed or sent",
        f"endpoint: {url} (HTTP 402, challenge source={rec['source']})",
        f"quote {rec['id']} recorded — status=dry-run, "
        f"store={QUOTE_STORE_NAME}",
    ]
    for i, acc in enumerate(rec["accepts"], 1):
        amount = acc.get("amount")
        asset = acc.get("asset")
        network = acc.get("network")
        pay_to = acc.get("payTo")
        scheme = acc.get("scheme")
        lines.append(
            f"would pay[{i}]: {amount if amount is not None else 'amount not stated'}"
            f" (atomic units) of {asset if asset is not None else 'asset not stated'}"
            f" on {network if network is not None else 'network not stated'}"
            f" -> {pay_to if pay_to is not None else 'payTo not stated'}"
            + (f" (scheme={scheme})" if scheme is not None else ""))
        exp = acc.get("expires_at")
        window = acc.get("maxTimeoutSeconds")
        if exp is not None and window is not None:
            lines.append(f"  valid until {_iso(exp)} (server stated "
                         f"maxTimeoutSeconds={window:g}; expiry derived "
                         "from receipt time)")
        else:
            lines.append("  no expiry stated by the server")
        for key in ("resource", "description"):
            if acc.get(key):
                lines.append(f"  {key}: {acc[key]}")
    lines.append("NOTHING WAS PAID — no signature, no payment payload, no "
                 "second request; this pilot has no send path at all.")
    return "\n".join(lines)


def quotes_list(*, state_dir: str | Path | None = None) -> str:
    """Read-only audit view: the recorded dry-run quotes, newest first."""
    path = _store_path(state_dir)
    with _store_lock:
        store = _load_store(path)
        records = [r for r in store["quotes"].values() if isinstance(r, dict)]
    records.sort(key=_created, reverse=True)
    if not records:
        return ("no x402 quotes recorded yet — every record is a DRY RUN "
                "line of history; none of them was ever paid")
    lines = [f"{len(records)} x402 quote record(s), all status=dry-run "
             "(nothing was ever paid):"]
    for rec in records[:LIST_MAX_LINES]:
        exp = rec.get("earliest_expiry")
        lines.append(f"{rec.get('id', '?')} {_iso(_created(rec))} "
                     f"{rec.get('url', '?')} accepts={len(rec.get('accepts') or [])} "
                     + (f"earliest_expiry={_iso(exp)}" if isinstance(
                         exp, (int, float)) else "expiry=not stated"))
    if len(records) > LIST_MAX_LINES:
        lines.append(f"... [{len(records) - LIST_MAX_LINES} older records "
                     f"not shown; full trail in {QUOTE_STORE_NAME}]")
    return "\n".join(lines)
