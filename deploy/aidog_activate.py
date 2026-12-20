#!/usr/bin/env python3
"""CLI bridge for lib.stack_activate (called by watchdog restarts too)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


def main(argv: list[str] | None = None) -> int:
    args = list(argv if argv is not None else sys.argv[1:])
    cmd = args[0] if args else "start"
    sys.path.insert(0, str(REPO))
    from lib import stack_activate  # noqa: PLC0415
    if cmd == "check-service":
        _ready, code = stack_activate.service_check(REPO)
        return code
    if cmd == "status":
        print(json.dumps(stack_activate.status(REPO), ensure_ascii=True))
        return 0
    if cmd in ("start", "activate"):
        res = stack_activate.activate(REPO, start_console=True)
        print(json.dumps(res, ensure_ascii=True))
        return 0 if res.get("ok") else 1
    print("usage: aidog_activate.py [start|status|check-service]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
