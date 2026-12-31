"""High-level robot adapter interface (SSOT Phase D E-ROBOT-1).

Defines the bounded capability surface for future hardware adapters without
implementing any machine model. A transport is injected; no transport means
an honest offline adapter. Safety limits and emergency stop are enforced
here; motion/patrol/photo actions require explicit approval.
"""
from __future__ import annotations

import time

MAX_SPEED_MPS = 0.5
MAX_PATROL_RADIUS_M = 20.0
MIN_BATTERY_PCT = 15
ACTIONS = ("status", "stop", "return_home", "patrol_start", "patrol_stop",
           "capture", "move")
APPROVAL_REQUIRED = ("patrol_start", "return_home", "capture", "move")


class RobotError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class RobotAdapter:
    """Validated command layer over an optional transport callable."""

    def __init__(self, transport=None, *, robot_id: str = "robot",
                 now=None):
        self.transport = transport
        self.robot_id = str(robot_id or "robot")[:64]
        self._now = now or time.time
        self._stopped = False

    def status(self) -> dict:
        base = {"ok": True, "robot_id": self.robot_id,
                "connected": False, "battery_pct": None,
                "location": None, "mode": "offline",
                "emergency_stop": self._stopped,
                "limits": {"max_speed_mps": MAX_SPEED_MPS,
                           "max_patrol_radius_m": MAX_PATROL_RADIUS_M,
                           "min_battery_pct": MIN_BATTERY_PCT},
                "updated_at": round(float(self._now()), 3)}
        if self.transport is None:
            return base
        try:
            raw = self.transport("status", {})
        except Exception:
            return base
        if not isinstance(raw, dict):
            return base
        for key in ("connected", "battery_pct", "location", "mode"):
            if key in raw:
                base[key] = raw[key]
        base["connected"] = bool(base.get("connected"))
        return base

    def command(self, action: str, params: dict | None = None, *,
                approved: bool = False) -> dict:
        act = str(action or "").strip()
        if act not in ACTIONS:
            raise RobotError("unknown_action")
        params = params if isinstance(params, dict) else {}
        if act == "stop":
            self._stopped = True
            return self._send("stop", {}, approved=True)
        if self._stopped:
            raise RobotError("emergency_stop_active")
        if act in APPROVAL_REQUIRED and not approved:
            raise RobotError("approval_required")
        if act == "move":
            speed = params.get("speed_mps", 0.2)
            if isinstance(speed, bool) or not isinstance(speed, (int, float)):
                raise RobotError("bad_speed")
            if speed < 0 or speed > MAX_SPEED_MPS:
                raise RobotError("speed_limit")
            params = dict(params, speed_mps=float(speed))
        if act == "patrol_start":
            radius = params.get("radius_m", 0)
            if isinstance(radius, bool) or not isinstance(radius, (int, float)):
                raise RobotError("bad_radius")
            if radius < 0 or radius > MAX_PATROL_RADIUS_M:
                raise RobotError("patrol_limit")
        st = self.status()
        bat = st.get("battery_pct")
        if isinstance(bat, (int, float)) and not isinstance(bat, bool) \
                and bat < MIN_BATTERY_PCT and act in (
                    "move", "patrol_start", "return_home"):
            raise RobotError("battery_too_low")
        if not st.get("connected") and self.transport is not None:
            raise RobotError("disconnected")
        return self._send(act, params, approved=True)

    def _send(self, act: str, params: dict, *, approved: bool) -> dict:
        if self.transport is None:
            return {"ok": False, "error": "transport_unavailable",
                    "action": act, "robot_id": self.robot_id}
        try:
            res = self.transport(act, params)
        except Exception as exc:  # noqa: BLE001
            return {"ok": False, "error": type(exc).__name__,
                    "action": act, "robot_id": self.robot_id}
        if not isinstance(res, dict):
            return {"ok": False, "error": "bad_transport_response",
                    "action": act, "robot_id": self.robot_id}
        return {"ok": bool(res.get("ok")), "action": act,
                "robot_id": self.robot_id, **res}
