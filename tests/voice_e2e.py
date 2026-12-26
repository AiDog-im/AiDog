#!/usr/bin/env python3
"""Real HTTP regression for /api/voice/session (v0.5.214).

Exercises the live console's half-duplex voice protocol without spending model
tokens: session create, state, approval request -> reject, invalid decision
keeps pending, cancel/close, closed-session refusal, and bearer/unknown-session
gates. `--turn` additionally sends one real transcript and waits for its turn
to settle, for machines with a configured model.

  AIDOG_WEB_TOKEN=... python3 tests/voice_e2e.py --base http://127.0.0.1:19167
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def call(base: str, token: str, path: str, body=None, method=None):
    data = None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(base + path, data=data, headers=headers,
                                 method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=15) as res:
            return res.status, json.loads(res.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            payload = {}
        return e.code, payload
    except Exception as e:
        return 0, {"error": type(e).__name__}


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:19167")
    ap.add_argument("--token-env", default="AIDOG_WEB_TOKEN")
    ap.add_argument("--turn", action="store_true")
    args = ap.parse_args()
    token = os.environ.get(args.token_env, "")
    if not token:
        print("FAIL: missing WEB token in env")
        return 2
    base = args.base.rstrip("/")
    fails: list[str] = []

    def ok(label, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + label + ("" if cond else f" ({detail})"))
        if not cond:
            fails.append(label)

    code, body = call(base, "", "/api/voice/session", {"action": "start"})
    ok("voice e2e: start requires bearer", code == 401, f"{code} {body}")

    code, started = call(base, token, "/api/voice/session", {"action": "start"})
    sid = str(started.get("session_id") or "")
    ok("voice e2e: start creates session and listens",
       code == 200 and started.get("ok") is True and sid
       and started.get("state") == "listening", f"{code} {started}")
    if not sid:
        return 1

    code, listed = call(base, token, "/api/voice/session?id=" + sid + "&since=0")
    ok("voice e2e: poll returns ready/state events",
       code == 200 and listed.get("session_id") == sid
       and any(e.get("type") == "ready" for e in listed.get("events", [])),
       str(listed)[:200])

    code, req = call(base, token, "/api/voice/session",
                     {"id": sid, "action": "approval_request",
                      "plan_id": "pl_voice_e2e", "summary": "e2e check"})
    code2, poll = call(base, token, "/api/voice/session?id=" + sid + "&since=0")
    pend = poll.get("pending_approval") or {}
    req_ev = next((e for e in poll.get("events", [])
                   if e.get("type") == "approval_request"), None)
    ok("voice e2e: approval request carries plan + expiry",
       code == 200 and req.get("ok") is True and pend.get("plan_id") == "pl_voice_e2e"
       and req_ev and isinstance((req_ev.get("data") or {}).get("expires_at"), (int, float)),
       str(poll)[:240])

    code, bad = call(base, token, "/api/voice/session",
                     {"id": sid, "action": "approval", "decision": "maybe"})
    code2, snap = call(base, token, "/api/voice/session?id=" + sid + "&since=0")
    ok("voice e2e: invalid decision refused, pending stays",
       bad.get("ok") is False and (snap.get("pending_approval") or {}).get("plan_id") == "pl_voice_e2e",
       str(bad))

    code, rej = call(base, token, "/api/voice/session",
                     {"id": sid, "action": "approval", "decision": "reject"})
    code2, poll2 = call(base, token, "/api/voice/session?id=" + sid + "&since=0")
    dec = next((e for e in poll2.get("events", [])
                if e.get("type") == "approval_decision"), None)
    ok("voice e2e: reject recorded and clears pending",
       rej.get("ok") is True and rej.get("decision") == "reject"
       and poll2.get("pending_approval") is None
       and dec and (dec.get("data") or {}).get("decision") == "reject",
       str((rej, dec)))

    code, cancel = call(base, token, "/api/voice/session",
                        {"id": sid, "action": "cancel"})
    ok("voice e2e: cancel moves state out of listening",
       cancel.get("ok") is True and cancel.get("state") == "cancelled", str(cancel))

    code, barge = call(base, token, "/api/voice/session",
                       {"id": sid, "action": "start_listening"})
    code, barge2 = call(base, token, "/api/voice/session",
                        {"id": sid, "action": "barge_in"})
    ok("voice e2e: barge-in interrupts and returns to listening",
       barge.get("ok") is True and barge2.get("ok") is True
       and barge2.get("state") == "listening", str((barge, barge2)))

    code, closed = call(base, token, "/api/voice/session",
                        {"id": sid, "action": "close"})
    code2, after = call(base, token, "/api/voice/session",
                        {"id": sid, "action": "transcript", "text": "late"})
    ok("voice e2e: closed session refuses new transcript",
       closed.get("ok") is True and closed.get("state") == "closed"
       and after.get("ok") is False and after.get("error") == "session_closed",
       str((closed, after)))

    code, unknown = call(base, token, "/api/voice/session",
                         {"id": "vdoesnotexist", "action": "cancel"})
    ok("voice e2e: unknown session answers 404", code == 404, f"{code} {unknown}")

    if args.turn:
        code, s2 = call(base, token, "/api/voice/session", {"action": "start"})
        sid2 = str(s2.get("session_id") or "")
        code, tr = call(base, token, "/api/voice/session",
                        {"id": sid2, "action": "transcript", "text": "Reply with the single word: pong"})
        ok("voice e2e: real transcript accepted",
           code == 200 and tr.get("ok") is True, str(tr))
        deadline = time.time() + 90
        seen = []
        while time.time() < deadline:
            time.sleep(1)
            _, poll = call(base, token, "/api/voice/session?id=" + sid2 + "&since=0")
            seen = poll.get("events", [])
            state = poll.get("state")
            if any(e.get("type") == "speak" for e in seen) or state in ("idle", "listening"):
                break
        ok("voice e2e: real turn emits reply/speak or honest error state",
           any(e.get("type") in ("reply", "speak", "error") for e in seen),
           str([e.get("type") for e in seen]))
        call(base, token, "/api/voice/session", {"id": sid2, "action": "close"})

    print(f"VOICE E2E: {'OK' if not fails else 'FAILED: ' + ', '.join(fails)}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
