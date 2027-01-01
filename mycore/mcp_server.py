"""Minimal local MCP server exposing Aidog desktop takeover tools.

Served over stdio (newline-delimited JSON-RPC 2.0). External agents such as
Claude Code, Codex or Cursor can observe the current desktop, query takeover
status, start a bounded job and pause/resume/cancel/steer it. There is no
approve tool: risky actions still wait for the owner through the console /
desktop approval surface, and the server never accepts raw coordinate or
keystroke injection. `.enabled` gates in settings are checked on every call.
English source.
"""
from __future__ import annotations

import json
import sys

SERVER_NAME = "aidog-desktop"
DEFAULT_PROTOCOL = "2025-06-18"

TOOLS = [
    {
        "name": "aidog_desktop_status",
        "description": "Read the current desktop takeover job status (read-only).",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "aidog_desktop_observe",
        "description": "Read the focused window and its accessible controls without acting.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1,
                                     "maximum": 60}},
        },
    },
    {
        "name": "aidog_desktop_start",
        "description": "Start one bounded desktop takeover job for a goal.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "goal": {"type": "string"},
                "max_steps": {"type": "integer", "minimum": 1,
                              "maximum": 60},
                "mode": {"type": "string", "enum": ["drive", "dry_run", "guide", "background"]},
            },
            "required": ["goal"],
        },
    },
    {
        "name": "aidog_desktop_control",
        "description": "Pause, yield, resume, cancel or steer the active job. It cannot approve risky actions.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string",
                           "enum": ["status", "pause", "yield", "resume",
                                    "cancel", "steer"]},
                "text": {"type": "string"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "aidog_desktop_numbers",
        "description": "Number current controls on the on-screen Guide overlay.",
        "inputSchema": {
            "type": "object",
            "properties": {"limit": {"type": "integer", "minimum": 1,
                                     "maximum": 12}},
        },
    },
    {
        "name": "aidog_desktop_click_number",
        "description": "Click an item from the last numbered overlay (risky clicks still need owner approval).",
        "inputSchema": {
            "type": "object",
            "properties": {"number": {"type": "integer", "minimum": 1,
                                      "maximum": 99}},
            "required": ["number"],
        },
    },
]


class McpToolError(Exception):
    pass


def _start_gate(mode: str) -> dict:
    from mycore import computer_use as cu
    from mycore import eyes as _eyes
    cfg = cu.read_settings()
    if not cfg.get("enabled"):
        raise McpToolError("desktop control is switched off in settings")
    if not cfg.get("input_enabled"):
        raise McpToolError("desktop input is switched off in settings")
    try:
        ey_cfg, _err = _eyes.live_settings()
        if not ey_cfg.get("enabled"):
            raise McpToolError("screen reading (Eyes) is switched off in settings")
    except McpToolError:
        raise
    except Exception:  # noqa: BLE001
        pass
    return cfg


def _observe(limit: int = 40) -> dict:
    from mycore import desktop_takeover as dt
    obs = dt._default_observe()
    rows = []
    for row in (obs.get("elements") or [])[:limit]:
        if not isinstance(row, dict):
            continue
        item = {"role": str(row.get("role") or ""),
                "name": str(row.get("name") or "")[:120]}
        for k in ("x", "y"):
            if isinstance(row.get(k), int):
                item[k] = row[k]
        if isinstance(row.get("rect"), dict):
            item["rect"] = row["rect"]
        if isinstance(row.get("value"), str) and row["value"]:
            item["value"] = row["value"][:160]
        if row.get("focused") is True:
            item["focused"] = True
        rows.append(item)
    return {"window": str(obs.get("window") or "")[:120],
            "app": str(obs.get("app") or "")[:120],
            "windows": [str(w)[:120] for w in (obs.get("windows") or [])[:12]],
            "screen": [obs.get("screen_width"), obs.get("screen_height")],
            "shot_note": str(obs.get("shot_note") or ""),
            "look_note": str(obs.get("look_note") or ""),
            "elements": rows, "count": len(rows)}


def call_tool(name: str, args: dict | None) -> dict:
    args = args if isinstance(args, dict) else {}
    if name == "aidog_desktop_status":
        from mycore import takeover_service as ts
        st = ts.get_service().status()
        return {"active": bool(st.get("active")),
                "status": str(st.get("status") or ""),
                "goal": str(st.get("goal") or "")[:200],
                "paused": bool(st.get("paused")),
                "pause_reason": str(st.get("pause_reason") or ""),
                "mode": str(st.get("mode") or "drive"),
                "steps": st.get("steps") or [],
                "evidence": st.get("evidence") or [],
                "audit": st.get("audit") or []}
    if name == "aidog_desktop_observe":
        lim = args.get("limit", 40)
        if isinstance(lim, bool) or not isinstance(lim, int):
            lim = 40
        lim = max(1, min(60, lim))
        return _observe(lim)
    if name == "aidog_desktop_start":
        goal = str(args.get("goal") or "").strip()
        if not goal or len(goal) > 500:
            raise McpToolError("goal must be 1..500 characters")
        mode = str(args.get("mode") or "drive").strip().lower()
        if mode not in ("drive", "dry_run", "guide", "background"):
            raise McpToolError("mode must be drive|dry_run|guide|background")
        _start_gate(mode)
        ms = args.get("max_steps")
        if isinstance(ms, bool) or not isinstance(ms, int):
            ms = None
        else:
            ms = max(1, min(60, ms))
        from mycore import takeover_service as ts
        res = ts.get_service().start(goal, max_steps=ms, mode=mode)
        if not res.get("ok"):
            raise McpToolError(str(res.get("error") or "takeover start failed"))
        return {"ok": True, "status": str(res.get("status") or ""),
                "goal": goal[:200], "mode": mode}
    if name == "aidog_desktop_control":
        action = str(args.get("action") or "").strip().lower()
        if action in ("approve", "confirm", "allow"):
            raise McpToolError("approval stays with the owner; this tool cannot approve")
        if action not in ("status", "pause", "yield", "resume", "cancel",
                          "steer"):
            raise McpToolError("action must be status|pause|yield|resume|cancel|steer")
        from mycore import takeover_service as ts
        svc = ts.get_service()
        if action == "status":
            return svc.status()
        res = svc.control(action, text=str(args.get("text") or ""))
        if not res.get("ok"):
            raise McpToolError(str(res.get("error") or "takeover control failed"))
        return {"ok": True, "action": action,
                "status": str(res.get("status") or "")}
    if name == "aidog_desktop_numbers":
        _start_gate("drive")
        lim = args.get("limit", 12)
        if isinstance(lim, bool) or not isinstance(lim, int):
            lim = 12
        lim = max(1, min(12, lim))
        from mycore import takeover_service as ts
        res = ts.show_numbers(_raw_observe(), limit=lim)
        if not res.get("ok"):
            raise McpToolError(str(res.get("error") or "numbering failed"))
        return res
    if name == "aidog_desktop_click_number":
        _start_gate("drive")
        num = args.get("number")
        if isinstance(num, bool) or not isinstance(num, int):
            raise McpToolError("number must be an integer")
        from mycore import takeover_service as ts
        res = ts.click_number(num)
        if not res.get("ok"):
            err = str(res.get("error") or "click failed")
            if err == "approval_required":
                raise McpToolError("this target needs owner approval in the console")
            raise McpToolError(err)
        return res
    raise McpToolError("unknown tool")


def _raw_observe() -> dict:
    from mycore import desktop_takeover as dt
    return dt._default_observe()


def handle_request(doc: object) -> dict | None:
    """Handle one JSON-RPC request; notifications return None."""
    if not isinstance(doc, dict) or doc.get("jsonrpc") != "2.0":
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": -32600, "message": "invalid request"}}
    rid = doc.get("id")
    method = str(doc.get("method") or "")
    params = doc.get("params") if isinstance(doc.get("params"), dict) else {}
    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": rid, "result": {
            "protocolVersion": str(params.get("protocolVersion")
                                   or DEFAULT_PROTOCOL),
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": SERVER_NAME, "version": "1.0.0"},
        }}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": rid, "result": {}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": rid, "result": {"tools": TOOLS}}
    if method == "tools/call":
        name = str(params.get("name") or "")
        args = params.get("arguments") if isinstance(params.get("arguments"), dict) else {}
        try:
            out = call_tool(name, args)
            text = json.dumps(out, ensure_ascii=False)
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": text}],
                "isError": False}}
        except McpToolError as e:
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text", "text": str(e)}],
                "isError": True}}
        except Exception as e:  # noqa: BLE001
            return {"jsonrpc": "2.0", "id": rid, "result": {
                "content": [{"type": "text",
                             "text": "tool failed: " + type(e).__name__}],
                "isError": True}}
    return {"jsonrpc": "2.0", "id": rid,
            "error": {"code": -32601, "message": "method not found"}}


def main(argv: list[str] | None = None) -> int:
    del argv
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            doc = json.loads(line)
        except ValueError:
            resp = {"jsonrpc": "2.0", "id": None,
                    "error": {"code": -32700, "message": "parse error"}}
        else:
            resp = handle_request(doc)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
