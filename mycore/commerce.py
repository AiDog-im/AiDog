"""Read-only / draft commerce adapter interface (SSOT Phase D E-COMM-1).

Default-disabled adapter surface for official platform APIs. No payment,
refund automation or fund movement is implemented: read/report/list orders
and create drafts only; publishing, price changes and refunds require owner
approval and an injected transport. No credentials live in this module.
"""
from __future__ import annotations

import time

ACTIONS = ("report", "list_orders", "draft", "publish", "price", "refund")
READ_ONLY = ("report", "list_orders")
APPROVAL_REQUIRED = ("publish", "price", "refund")
DEFAULT_DISABLED = True


class CommerceError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


class CommerceAdapter:
    def __init__(self, transport=None, *, enabled: bool = False, now=None):
        self.transport = transport
        self.enabled = bool(enabled)
        self._now = now or time.time
        self._audit: list[dict] = []

    def status(self) -> dict:
        return {"ok": True, "enabled": self.enabled,
                "actions": list(ACTIONS),
                "approval_required": list(APPROVAL_REQUIRED),
                "fund_movement": False,
                "audit_count": len(self._audit)}

    def _note(self, action: str, decision: str) -> None:
        self._audit.append({"at": round(float(self._now()), 3),
                            "action": action, "decision": decision})
        self._audit = self._audit[-100:]

    def call(self, action: str, params: dict | None = None, *,
             approved: bool = False) -> dict:
        act = str(action or "").strip()
        if act not in ACTIONS:
            raise CommerceError("unknown_action")
        if not self.enabled:
            raise CommerceError("commerce_disabled")
        params = params if isinstance(params, dict) else {}
        if act in APPROVAL_REQUIRED and not approved:
            self._note(act, "needs_approval")
            raise CommerceError("approval_required")
        if act == "refund":
            # Refund is never automatic; even approved it requires an explicit
            # order id and amount check is delegated to the operator adapter.
            if not params.get("order_id"):
                raise CommerceError("order_id_required")
        if self.transport is None:
            self._note(act, "transport_unavailable")
            return {"ok": False, "error": "transport_unavailable",
                    "action": act, "enabled": True}
        try:
            res = self.transport(act, params)
        except Exception as exc:  # noqa: BLE001
            self._note(act, "transport_error")
            return {"ok": False, "error": type(exc).__name__,
                    "action": act}
        if not isinstance(res, dict):
            return {"ok": False, "error": "bad_transport_response",
                    "action": act}
        self._note(act, "ok" if res.get("ok") else "failed")
        return {"ok": bool(res.get("ok")), "action": act, **res}

    def audit(self) -> list[dict]:
        return list(self._audit)
