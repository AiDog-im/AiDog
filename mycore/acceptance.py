"""Local Phase C acceptance ledger (SSOT Phase C evidence summary).

Records what is verified by local automated tests and what still requires a
real Windows/macOS machine (screen recording/accessibility/camera/mic/QR,
real app windows). Statuses are honest: local_verified means covered by unit
or fixture tests only; needs_device means it cannot be proven here.
No secrets, no machine identifiers. English source.
"""
from __future__ import annotations

ITEMS = (
    {"id": "desktop-loop", "area": "desktop",
     "status": "local_verified",
     "evidence": ["mycore/computer_loop.py", "test_computer_loop"]},
    {"id": "desktop-input-adapter", "area": "desktop",
     "status": "local_verified",
     "evidence": ["mycore/desktop_takeover.py", "test_desktop_takeover"]},
    {"id": "desktop-yield-and-resume", "area": "desktop",
     "status": "local_verified",
     "evidence": ["test_desktop_takeover", "test_takeover_config"]},
    {"id": "safety-gate-and-approval-pause", "area": "safety",
     "status": "local_verified",
     "evidence": ["mycore/safety_gate.py", "test_safety_gate"]},
    {"id": "overlay-glow-and-bar", "area": "desktop",
     "status": "local_verified",
     "evidence": ["desktop/app/takeover.js", "test_takeover_overlay"]},
    {"id": "annotations-overlay", "area": "visual",
     "status": "local_verified",
     "evidence": ["mycore/guide.py", "test_screen_annotations",
                  "test_annotations_ui"]},
    {"id": "camera-preview-qr-vision", "area": "camera",
     "status": "needs_device",
     "evidence": ["desktop/app/camera.js", "test_camera_page"]},
    {"id": "totp-light-approval", "area": "auth",
     "status": "local_verified",
     "evidence": ["mycore/totp.py", "test_totp_card"]},
    {"id": "key-qr-high-approval", "area": "auth",
     "status": "needs_device",
     "evidence": ["mycore/ckxk.py", "test_ckxk", "test_phone_key_card"]},
    {"id": "voice-full-duplex", "area": "voice",
     "status": "needs_device",
     "evidence": ["web/static/app.js", "test_voice_streaming_loop"]},
    {"id": "team-rooms", "area": "teams",
     "status": "local_verified",
     "evidence": ["mycore/teamrooms.py", "test_teamrooms", "test_team_card"]},
    {"id": "device-gateway", "area": "devices",
     "status": "local_verified",
     "evidence": ["mycore/device_registry.py", "test_device_registry"]},
    {"id": "plan-dag-and-mission-link", "area": "missions",
     "status": "local_verified",
     "evidence": ["mycore/plan_graph.py", "mycore/mission_plan.py",
                  "test_plan_graph", "test_mission_plan"]},
    {"id": "real-mac-desktop-actions", "area": "hardware",
     "status": "real_verified",
     "evidence": ["macOS 26.5.2 arm64 with Screen Recording + Accessibility: "
                  "2880x1800 screenshot, AX 60 elements, TextEdit launch/CMD+N/"
                  "type verified, release_inputs ok"]},
    {"id": "real-mac-camera-microphone", "area": "hardware",
     "status": "real_verified",
     "evidence": ["macOS 26.5.2 with Terminal Camera+Microphone grants: "
                  "live 1280x720 camera frame captured; 1.5s audio recording "
                  "written (temp file deleted)"]},
    {"id": "real-mac-windows-actions", "area": "hardware",
     "status": "needs_device",
     "evidence": ["Windows real screen/mouse/keyboard acceptance still pending"]},
)


def _matrix_summary() -> dict:
    """Honest roll-up of the SSOT engineering/acceptance matrix when present."""
    import json
    from pathlib import Path
    path = Path(__file__).resolve().parent.parent / "docs" / "acceptance" / "ssot_matrix.json"
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"present": False}
    eng = doc.get("engineering") if isinstance(doc.get("engineering"), list) else []
    acc = (doc.get("acceptance") if isinstance(doc.get("acceptance"), list) else []) + \
          (doc.get("matrix_t") if isinstance(doc.get("matrix_t"), list) else [])
    eng_open = [x for x in eng if str(x.get("status")) != "real_verified"]
    acc_open = [x for x in acc if str(x.get("status")) != "real_verified"]
    return {"present": True, "engineering_total": len(eng),
            "engineering_open": len(eng_open),
            "acceptance_total": len(acc), "acceptance_open": len(acc_open),
            "complete": not eng_open and not acc_open}


def report() -> dict:
    rows = [dict(x, evidence=list(x["evidence"])) for x in ITEMS]
    local = sum(1 for x in rows if x["status"] == "local_verified")
    real = sum(1 for x in rows if x["status"] == "real_verified")
    device = sum(1 for x in rows if x["status"] == "needs_device")
    matrix = _matrix_summary()
    return {"ok": True, "items": rows, "total": len(rows),
            "local_verified": local, "real_verified": real,
            "needs_device": device, "complete": device == 0,
            "matrix": matrix}
