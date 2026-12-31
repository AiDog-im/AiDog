"""Common desktop app recipes (SSOT Phase C E-SKY-6).

Recipes are small, inspectable step lists built from the same bounded
actions TakeoverJob executes (launch/focus/key/text/wait). They never bypass
the loop's sensitive-surface block, yield, approval or evidence gates; a
recipe without a verifier ends unverified unless the caller supplies one.
Platform shortcuts use Mod = Cmd on macOS and Ctrl elsewhere.
"""
from __future__ import annotations

from pathlib import Path
import hashlib
import re

from mycore import computer_loop as cloop

MOD = {"windows": "Ctrl", "macos": "Cmd", "linux": "Ctrl"}
SENSITIVE_APPS = ("keepass", "1password", "bitwarden", "lastpass", "keychain")


def _app_name(app) -> str:
    name = str(app or "").strip()
    if not name or len(name) > 64 or any(c in name for c in "\"'`$;&|<>"):
        raise cloop.LoopError("bad_app_name")
    low = name.lower()
    if any(w in low for w in SENSITIVE_APPS):
        raise cloop.LoopError("sensitive_app_blocked")
    return name


def planner_from_steps(steps: list[dict]):
    """Turn a recipe step list into a TakeoverJob planner callback."""
    clean = []
    for i, raw in enumerate(steps):
        if not isinstance(raw, dict):
            raise cloop.LoopError("bad_recipe_step")
        a = dict(raw)
        a["id"] = str(a.get("id") or f"r{i + 1}")
        clean.append(a)

    def plan(goal, obs, completed, history):
        done = set(completed)
        for a in clean:
            if a["id"] not in done:
                return dict(a)
        return {"done": True}

    return plan


def build_note_recipe(app: str, text: str, *, platform: str = "windows",
                      save_path: str | None = None) -> dict:
    name = _app_name(app)
    body = str(text or "")
    if not body:
        raise cloop.LoopError("empty_text")
    mod = MOD.get(platform, "Ctrl")
    steps = [
        {"id": "launch", "kind": "launch_app", "app": name},
        {"id": "wait_open", "kind": "wait", "ms": 700},
        {"id": "focus", "kind": "focus_app", "app": name},
        {"id": "new_doc", "kind": "key", "combo": f"{mod}+N"},
        {"id": "wait_new", "kind": "wait", "ms": 300},
        {"id": "body", "kind": "text", "text": body},
    ]
    verify = None
    if save_path:
        path = str(save_path).strip()
        if not path or len(path) > 500:
            raise cloop.LoopError("bad_save_path")
        steps += [
            {"id": "save_as", "kind": "key", "combo": f"{mod}+Shift+S"},
            {"id": "wait_dialog", "kind": "wait", "ms": 500},
            {"id": "save_path", "kind": "text", "text": path},
            {"id": "save_enter", "kind": "key", "combo": "Enter"},
            {"id": "wait_save", "kind": "wait", "ms": 800},
        ]
        target = Path(path)

        def verify(goal, evidence, obs):
            return target.is_file() and target.stat().st_size > 0

        verify = verify
    return {"ok": True, "name": "note", "app": name, "steps": steps,
            "planner": planner_from_steps(steps), "verify_task": verify,
            "approval_required": False}


def build_music_recipe(app: str, query: str, *,
                       platform: str = "windows") -> dict:
    name = _app_name(app)
    q = str(query or "").strip()
    if not q or len(q) > 200:
        raise cloop.LoopError("bad_query")
    mod = MOD.get(platform, "Ctrl")
    steps = [
        {"id": "launch", "kind": "launch_app", "app": name},
        {"id": "wait_open", "kind": "wait", "ms": 900},
        {"id": "focus", "kind": "focus_app", "app": name},
        {"id": "search", "kind": "key", "combo": f"{mod}+F"},
        {"id": "wait_search", "kind": "wait", "ms": 300},
        {"id": "type_query", "kind": "text", "text": q},
        {"id": "enter", "kind": "key", "combo": "Enter"},
        {"id": "wait_result", "kind": "wait", "ms": 800},
    ]
    base_plan = planner_from_steps(steps)

    def _steer_query(goal: str) -> str:
        text = str(goal or "").strip()
        m = re.search(r"\u300a([^\u300b]{1,80})\u300b", text)
        if m:
            return m.group(1).strip()
        m = re.search(r"(?:\u6362\u6210|\u6362\u4e00\u9996|\u64ad\u653e|\u653e\u9996|\u6765\u9996)[\uff1a: ]*(.+)$", text)
        if m:
            return m.group(1).strip().strip("\u300b\u300a\"'")[:80]
        return q if q in text else ""

    def plan(goal, obs, completed, history):
        q2 = _steer_query(goal)
        if q2 and q2 != q:
            tag = hashlib.sha1(q2.encode("utf-8")).hexdigest()[:8]
            new_steps = []
            for a in steps:
                b = dict(a)
                b["id"] = tag + ":" + str(a.get("id") or "")
                if b.get("kind") == "text":
                    b["text"] = q2
                new_steps.append(b)
            return planner_from_steps(new_steps)(goal, obs, completed, history)
        return base_plan(goal, obs, completed, history)

    return {"ok": True, "name": "music_search", "app": name, "query": q,
            "steps": steps, "planner": plan,
            "verify_task": None, "approval_required": False}


def build_image_adjust_recipe(app: str, path: str, menu_actions: list[dict], *,
                              platform: str = "windows", save: bool = True,
                              verify: bool = True) -> dict:
    """Open an image, run caller-supplied menu actions, optionally save.

    `menu_actions` must be bounded safe actions (key/text/click/wait); no
    sensitive app names. With verify=True the recipe hashes the file before
    the run and only reports done when the saved file's hash changed.
    """
    import hashlib
    name = _app_name(app)
    target = Path(str(path or "").strip())
    if not str(path or "").strip() or not target.is_file():
        raise cloop.LoopError("image_not_found")
    if not isinstance(menu_actions, list) or not (1 <= len(menu_actions) <= 30):
        raise cloop.LoopError("bad_menu_actions")
    allowed = {"key", "text", "click", "double_click", "right_click", "wait"}
    clean_menu = []
    for i, raw in enumerate(menu_actions):
        if not isinstance(raw, dict):
            raise cloop.LoopError("bad_menu_actions")
        kind = str(raw.get("kind") or "")
        if kind not in allowed:
            raise cloop.LoopError("bad_menu_actions")
        step = dict(raw)
        step["kind"] = kind
        step["id"] = f"m{i + 1}"
        clean_menu.append(step)
    mod = MOD.get(platform, "Ctrl")
    before = hashlib.sha256(target.read_bytes()).hexdigest() if verify else ""
    steps = [
        {"id": "launch", "kind": "launch_app", "app": name},
        {"id": "wait_open", "kind": "wait", "ms": 800},
        {"id": "focus", "kind": "focus_app", "app": name},
        {"id": "open_key", "kind": "key", "combo": f"{mod}+O"},
        {"id": "wait_open_dialog", "kind": "wait", "ms": 500},
        {"id": "open_path", "kind": "text", "text": str(target)[:500]},
        {"id": "open_enter", "kind": "key", "combo": "Enter"},
        {"id": "wait_image", "kind": "wait", "ms": 700},
    ] + clean_menu
    if save:
        steps += [
            {"id": "save_key", "kind": "key", "combo": f"{mod}+S"},
            {"id": "wait_save", "kind": "wait", "ms": 700},
        ]
    verify_task = None
    if verify:
        def verify_task(goal, evidence, obs):
            if not target.is_file():
                return False
            return hashlib.sha256(target.read_bytes()).hexdigest() != before
    return {"ok": True, "name": "image_adjust", "app": name,
            "path": str(target), "steps": steps,
            "planner": planner_from_steps(steps),
            "verify_task": verify_task, "approval_required": False}


def build_chat_file_recipe(app: str, target: str, path: str, *,
                           platform: str = "windows",
                           search_combo: str | None = None) -> dict:
    """Prepare a chat app open for sending a file — never auto-sends.

    `app` is whichever chat client the owner has installed (for example
    Telegram, Feishu, WeChat, Signal, Slack). External send is a higher-risk
    action: this recipe only opens the chat with the named target and
    returns the explicit approval summary plus an honest note that attaching
    the file needs visual confirmation; it has no attach/send step and ends
    unverified without a caller verifier.
    """
    name = _app_name(app)
    who = str(target or "").strip()
    if not who or len(who) > 80:
        raise cloop.LoopError("bad_target")
    p = Path(str(path or "").strip())
    if not str(path or "").strip() or not p.is_file() or p.stat().st_size <= 0:
        raise cloop.LoopError("file_not_found")
    mod = MOD.get(platform, "Ctrl")
    combo = str(search_combo or f"{mod}+F").strip()
    if (not combo or len(combo) > 40 or any(c.isspace() for c in combo)
            or any(ord(c) < 0x21 or ord(c) > 0x7e for c in combo)):
        raise cloop.LoopError("bad_search_combo")
    steps = [
        {"id": "launch", "kind": "launch_app", "app": name},
        {"id": "wait_open", "kind": "wait", "ms": 900},
        {"id": "focus", "kind": "focus_app", "app": name},
        {"id": "search_key", "kind": "key", "combo": combo},
        {"id": "wait_search", "kind": "wait", "ms": 300},
        {"id": "search_target", "kind": "text", "text": who},
        {"id": "enter_chat", "kind": "key", "combo": "Enter"},
        {"id": "wait_chat", "kind": "wait", "ms": 600},
    ]
    return {"ok": True, "name": "chat_file_prepare", "app": name,
            "target": who, "path": str(p), "steps": steps,
            "planner": planner_from_steps(steps),
            "verify_task": None,
            "approval_required": True,
            "pending_visual_step": "attach_file",
            "approval_summary": f"Send file {p.name} to {who} via {name}",
            "note": "Chat opened only; attaching and sending need explicit "
                    "approval and visual confirmation."}

def build_open_file_recipe(app: str, path: str, *,
                           platform: str = "windows") -> dict:
    """Open an existing local file in an app via its Open dialog shortcut."""
    name = _app_name(app)
    target = Path(str(path or "").strip())
    if not str(path or "").strip() or not target.is_file():
        raise cloop.LoopError("file_not_found")
    mod = MOD.get(platform, "Ctrl")
    steps = [
        {"id": "launch", "kind": "launch_app", "app": name},
        {"id": "wait_open", "kind": "wait", "ms": 800},
        {"id": "focus", "kind": "focus_app", "app": name},
        {"id": "open_key", "kind": "key", "combo": f"{mod}+O"},
        {"id": "wait_dialog", "kind": "wait", "ms": 500},
        {"id": "type_path", "kind": "text", "text": str(target)[:500]},
        {"id": "confirm", "kind": "key", "combo": "Enter"},
        {"id": "wait_loaded", "kind": "wait", "ms": 700},
    ]
    return {"ok": True, "name": "open_file", "app": name,
            "path": str(target), "steps": steps,
            "planner": planner_from_steps(steps),
            "verify_task": None, "approval_required": False}

