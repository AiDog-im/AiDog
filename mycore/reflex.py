"""Local zero-model desktop commands for the voice reflex layer.

Fixed phrases ("scroll down", "save", "next tab", "open notepad", ...) run
locally with no model call, matching the instant-command layer of current
open-source Skydive alternatives. Arbitrary requests still go to the model
planner. Every reflex action passes the same computer_use permission gate
and safety_gate evaluation as planned actions; high-risk shortcuts are not
part of the grammar. English source.
"""
from __future__ import annotations

import json
import platform as _platform_mod
import re
import threading
import time
from pathlib import Path

_LAST_LOCK = threading.Lock()
_LAST = {"delta": 0, "ts": 0.0}
_LAST_TTL_S = 15.0


_ALIAS_FILE = "voice_aliases.json"
_MAX_ALIASES = 200
_ALIAS_MAX = 40


def _alias_path(state_dir=None) -> Path:
    if state_dir is not None:
        return Path(state_dir) / _ALIAS_FILE
    try:
        from lib import profile_paths as pp
        return pp.state_dir(Path(__file__).resolve().parent.parent) / _ALIAS_FILE
    except Exception:  # noqa: BLE001
        return Path("state") / _ALIAS_FILE


def load_aliases(state_dir=None) -> dict:
    try:
        doc = json.loads(_alias_path(state_dir).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    raw = doc.get("aliases") if isinstance(doc, dict) else None
    if not isinstance(raw, dict):
        return {}
    out = {}
    for k, v in list(raw.items())[:_MAX_ALIASES]:
        if (isinstance(k, str) and isinstance(v, str) and k.strip()
                and v.strip() and len(k) <= _ALIAS_MAX and len(v) <= _ALIAS_MAX):
            out[k.strip()] = v.strip()
    return out


def _save_aliases(aliases: dict, state_dir=None) -> None:
    path = _alias_path(state_dir)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.parent.chmod(0o700)
    except OSError:
        pass
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps({"aliases": aliases}, ensure_ascii=False,
                              indent=1, sort_keys=True) + "\n",
                   encoding="utf-8")
    try:
        tmp.chmod(0o600)
    except OSError:
        pass
    tmp.replace(path)


def _clean_alias_part(text: object) -> str:
    t = str(text or "").strip().strip("\"'\u201c\u201d\u2018\u2019\u3002\uff0c,.!?\uff01\uff1f")
    return t[:_ALIAS_MAX].strip()


def parse_alias_command(text: object) -> dict | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    low = raw.lower()
    for pre in ("remember that ", "remember ", "\u8bf7\u8bb0\u4f4f", "\u8bb0\u4f4f"):
        if low.startswith(pre) or raw.startswith(pre):
            rest = raw[len(pre):].strip(" ,\uff0c:\uff1a")
            for sep in ("=", "\u5c31\u662f", " means ", " is ",
                        "\u5c31\u662f ", "\u662f"):
                if sep in rest:
                    a, b = rest.split(sep, 1)
                    heard, correct = _clean_alias_part(a), _clean_alias_part(b)
                    if heard and correct and heard.lower() != correct.lower():
                        return {"kind": "remember_alias", "heard": heard,
                                "correct": correct}
            return None
    for pre in ("forget ", "\u5fd8\u6389", "\u5fd8\u8bb0"):
        if low.startswith(pre) or raw.startswith(pre):
            heard = _clean_alias_part(raw[len(pre):])
            if heard:
                return {"kind": "forget_alias", "heard": heard}
    return None


def remember_alias(heard: object, correct: object, state_dir=None) -> dict:
    h, c = _clean_alias_part(heard), _clean_alias_part(correct)
    if not h or not c or h.lower() == c.lower():
        return {"ok": False, "error": "bad_alias"}
    if any(w in h.lower() for w in ("password", "passwd", "secret",
                                     "\u5bc6\u7801", "token", "api key")):
        return {"ok": False, "error": "alias_refused_sensitive"}
    aliases = load_aliases(state_dir)
    aliases[h] = c
    if len(aliases) > _MAX_ALIASES:
        aliases = dict(list(aliases.items())[-_MAX_ALIASES:])
    _save_aliases(aliases, state_dir)
    return {"ok": True, "action": "remember_alias", "heard": h, "correct": c}


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    if abs(len(a) - len(b)) > 1:
        return 2
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b) if x != y)
    if len(a) > len(b):
        a, b = b, a
    i = j = diff = 0
    while i < len(a) and j < len(b):
        if a[i] == b[j]:
            i += 1
            j += 1
        else:
            diff += 1
            j += 1
            if diff > 1:
                return 2
    return diff + (len(b) - j)


def forget_alias(heard: object, state_dir=None) -> dict:
    h = _clean_alias_part(heard)
    aliases = load_aliases(state_dir)
    if not h:
        return {"ok": False, "error": "bad_alias"}
    removed = None
    for k in list(aliases):
        if k.lower() == h.lower() or (not h.isascii() and len(h) >= 2
                                      and _edit_distance(k, h) <= 1):
            removed = k
            aliases.pop(k, None)
            break
    if removed is None:
        return {"ok": False, "error": "alias_not_found"}
    _save_aliases(aliases, state_dir)
    return {"ok": True, "action": "forget_alias", "heard": removed}


def _pinyin_key(text: str) -> str:
    try:
        from pypinyin import lazy_pinyin
    except Exception:  # noqa: BLE001
        return ""
    try:
        parts = lazy_pinyin(text)
    except Exception:  # noqa: BLE001
        return ""
    norm = []
    for p in parts:
        x = str(p or "").lower()
        x = x.replace("zh", "z").replace("ch", "c").replace("sh", "s")
        if x.endswith("ng"):
            x = x[:-2] + "n"
        norm.append(x)
    return " ".join(norm)


def _alias_similar(window: str, heard: str) -> bool:
    if window == heard:
        return True
    if abs(len(window) - len(heard)) <= 1 and _edit_distance(window, heard) <= 1:
        return True
    if not (window.isascii() or heard.isascii()):
        ka, kb = _pinyin_key(window), _pinyin_key(heard)
        if ka and ka == kb:
            return True
    if len(heard) >= 3 and window and window[0] == heard[0]:
        common = sum((__import__("collections").Counter(window)
                      & __import__("collections").Counter(heard)).values())
        if common >= max(len(window), len(heard)) - 1:
            return True
    return False


def apply_aliases(text: object, *, state_dir=None) -> str:
    raw = str(text or "")
    if not raw or parse_alias_command(raw):
        return raw
    out = raw
    for heard, correct in load_aliases(state_dir).items():
        if heard.isascii():
            out = re.sub(r"(?<![A-Za-z0-9])" + re.escape(heard)
                         + r"(?![A-Za-z0-9])", correct, out,
                         flags=re.IGNORECASE)
        elif heard in out:
            out = out.replace(heard, correct)
    for heard, correct in load_aliases(state_dir).items():
        if heard.isascii() or len(heard) < 2 or heard in out:
            continue
        if any(ord(ch) > 127 and not ("\u4e00" <= ch <= "\u9fff") for ch in heard):
            continue
        n = len(heard)
        parts, i = [], 0
        while i < len(out):
            win = out[i:i + n]
            if len(win) == n and "\u4e00" <= win[0] <= "\u9fff":
                if (win != correct and win[0] == heard[0]
                        and _alias_similar(win, heard)):
                    parts.append(correct)
                    i += n
                    continue
            parts.append(out[i])
            i += 1
        out = "".join(parts)
    return out


def _norm(raw: object) -> str:
    text = str(raw or "").strip().lower()
    text = re.sub(r"[\s,.!?;:\u3002\uff0c\uff01\uff1f\uff1b\uff1a\u3001~\uff5e\u2026]+$", "", text)
    prefixes = ("please ", "can you ", "could you ", "hey aidog ", "aidog ",
                "\u8bf7\u4f60", "\u9ebb\u70e6\u4f60", "\u9ebb\u70e6", "\u5e2e\u6211", "\u8bf7")
    changed = True
    while changed:
        changed = False
        for p in prefixes:
            if text.startswith(p) and len(text) > len(p):
                text = text[len(p):].strip()
                changed = True
    return text


def _phrases(items: str) -> tuple[str, ...]:
    return tuple(x.strip().lower() for x in items.split("|") if x.strip())


_DOWN = _phrases("scroll down|scroll down a bit|scroll a bit down|scroll down slightly|"
                 "\u5f80\u4e0b\u6eda|\u5f80\u4e0b\u6ed1|\u5411\u4e0b\u6eda\u52a8|"
                 "\u5411\u4e0b\u6ed1|\u4e0b\u6ed1|\u5f80\u4e0b\u7ffb|\u5f80\u4e0b\u770b")
_UP = _phrases("scroll up|scroll up a bit|scroll a bit up|scroll up slightly|"
               "\u5f80\u4e0a\u6eda|\u5f80\u4e0a\u6ed1|\u5411\u4e0a\u6eda\u52a8|"
               "\u5411\u4e0a\u6ed1|\u4e0a\u6ed1|\u5f80\u4e0a\u7ffb|\u5f80\u4e0a\u770b")
_DOWN_PAGE = _phrases("page down|scroll down a page|next page|\u4e0b\u4e00\u9875|"
                      "\u5f80\u4e0b\u7ffb\u4e00\u9875")
_UP_PAGE = _phrases("page up|scroll up a page|previous page|\u4e0a\u4e00\u9875|"
                    "\u5f80\u4e0a\u7ffb\u4e00\u9875")
_TOP = _phrases("scroll to top|scroll to the top|go to the top|back to top|back to the top|"
                "top of the page|\u56de\u5230\u9876\u90e8|\u56de\u5230\u6700\u4e0a\u9762|"
                "\u56de\u5230\u6700\u4e0a|\u6ed1\u5230\u9876\u90e8|\u7ffb\u5230\u6700\u4e0a\u9762|"
                "\u5230\u9876")
_BOTTOM = _phrases("scroll to bottom|scroll to the bottom|go to the bottom|bottom of the page|"
                   "scroll to the end|\u56de\u5230\u5e95\u90e8|\u56de\u5230\u6700\u4e0b\u9762|"
                   "\u56de\u5230\u6700\u4e0b|\u6ed1\u5230\u5e95\u90e8|\u7ffb\u5230\u6700\u4e0b\u9762|"
                   "\u5230\u5e95")
_AGAIN = _phrases("again|do it again|one more time|once more|repeat|\u518d\u6765\u4e00\u6b21|"
                  "\u518d\u6765|\u91cd\u590d\u4e00\u6b21|\u91cd\u590d")
_NEXT_TAB = _phrases("next tab|go to the next tab|\u4e0b\u4e00\u4e2a\u6807\u7b7e|"
                     "\u4e0b\u4e00\u4e2a\u6807\u7b7e\u9875")
_PREV_TAB = _phrases("previous tab|prev tab|go to the previous tab|\u4e0a\u4e00\u4e2a\u6807\u7b7e|"
                     "\u4e0a\u4e00\u4e2a\u6807\u7b7e\u9875")
_NEW_TAB = _phrases("new tab|open a new tab|open new tab|\u65b0\u5efa\u6807\u7b7e|"
                    "\u65b0\u5efa\u6807\u7b7e\u9875|\u65b0\u6807\u7b7e\u9875")
_SAVE = _phrases("save|save it|save this|save that|\u4fdd\u5b58|\u4fdd\u5b58\u4e00\u4e0b|"
                 "\u4fdd\u5b58\u6587\u4ef6")
_COPY = _phrases("copy|copy that|copy this|copy it|\u590d\u5236|\u62f7\u8d1d")
_PASTE = _phrases("paste|paste it|paste that|paste it here|\u7c98\u8d34")
_SELECT_ALL = _phrases("select all|select everything|\u5168\u9009")
_UNDO = _phrases("undo|undo that|undo it|\u64a4\u9500|\u64a4\u56de\u4e0a\u4e00\u6b65")
_REDO = _phrases("redo|redo that|\u91cd\u505a")
_REFRESH = _phrases("refresh|refresh the page|refresh this page|reload|reload the page|"
                    "\u5237\u65b0|\u5237\u65b0\u9875\u9762|\u91cd\u65b0\u52a0\u8f7d")
_ENTER = _phrases("press enter|hit enter|press return|hit return|enter|\u56de\u8f66|\u6309\u56de\u8f66")
_ESCAPE = _phrases("press escape|escape|press esc|\u6309esc|\u9000\u51fa\u5f39\u7a97")
_TAB = _phrases("press tab|next field|\u6309tab|\u4e0b\u4e00\u4e2a\u8f93\u5165\u6846")

# Chinese app aliases map to the platform's executable/application name.
_APP_ALIASES_WIN = {
    "\u8bb0\u4e8b\u672c": "notepad",
    "\u8ba1\u7b97\u5668": "calc",
    "\u753b\u56fe": "mspaint",
    "\u8d44\u6e90\u7ba1\u7406\u5668": "explorer",
    "\u6587\u4ef6\u8d44\u6e90\u7ba1\u7406\u5668": "explorer",
    "\u547d\u4ee4\u63d0\u793a\u7b26": "cmd",
    "\u7ec8\u7aef": "wt",
    "browser": "msedge",
    "\u6d4f\u89c8\u5668": "msedge",
}
_APP_ALIASES_MAC = {
    "\u6587\u672c\u7f16\u8f91": "TextEdit",
    "\u8bb0\u4e8b\u672c": "TextEdit",
    "\u8ba1\u7b97\u5668": "Calculator",
    "\u8bbf\u8fbe": "Finder",
    "\u7ec8\u7aef": "Terminal",
    "\u5907\u5fd8\u5f55": "Notes",
    "\u65e5\u5386": "Calendar",
    "\u90ae\u4ef6": "Mail",
    "\u8bbe\u7f6e": "System Settings",
    "\u6d4f\u89c8\u5668": "Safari",
    "browser": "Safari",
}
_APP_NAME_RE = re.compile(r"^[A-Za-z0-9 ._+\-\u4e00-\u9fff]{1,64}$")
_SHOW_NUMBERS = _phrases("show numbers|show numbers on screen|number the screen|"
                         "number controls|\u663e\u793a\u7f16\u53f7|\u6807\u51fa\u7f16\u53f7|"
                         "\u7f16\u53f7|\u6807\u53f7")
_END_SESSION = _phrases("end session|end the session|dismissed|that is all|that's all|"
                        "goodbye|bye|\u9000\u4e0b|\u4f60\u9000\u4e0b|\u7ed3\u675f\u4f1a\u8bdd|"
                        "\u53ef\u4ee5\u9000\u4e0b\u4e86|\u6ca1\u4e8b\u4e86")
_MUTE_WORDS = _phrases("mute|mute yourself|stop listening|\u9759\u97f3|\u522b\u542c\u4e86")
_CLICK_NUM_RE = re.compile(
    r"^(?:click|press|tap|choose|select)\s+(?:number\s+)?(\d{1,2})(?:st|nd|rd|th)?$")
_CLICK_NUM_ZH_RE = re.compile(
    r"^(?:\u70b9\u51fb|\u70b9|\u6309|\u9009\u62e9)?\s*(?:\u7b2c)?\s*(\d{1,2})\s*(?:\u4e2a|\u53f7)?$")


def resolve_app_name(name: object, *, platform: str | None = None) -> str:
    """Map known localized aliases to a launchable app name per platform."""
    raw = str(name or "").strip()
    alt = raw.lower()
    aliases = _APP_ALIASES_MAC if _plat(platform) == "macos" else _APP_ALIASES_WIN
    if raw in aliases:
        return aliases[raw]
    if alt in aliases:
        return aliases[alt]
    for k, v in aliases.items():
        if k.lower() == alt:
            return v
    return raw


def _plat(platform: str | None = None) -> str:
    if platform:
        return "macos" if str(platform).lower().startswith("darwin") else str(platform).lower()
    if _platform_mod.system().lower().startswith("darwin"):
        return "macos"
    return "windows" if _platform_mod.system().lower().startswith("win") else "linux"


def _mod_key(platform: str, key: str) -> str:
    mod = "cmd" if platform == "macos" else "ctrl"
    return f"{mod}+{key}"


def parse(text: object, *, platform: str | None = None) -> dict | None:
    """Map a fixed local phrase to one bounded desktop action, or None."""
    alias_cmd = parse_alias_command(text)
    if alias_cmd:
        return alias_cmd
    raw = _norm(text)
    if not raw:
        return None
    plat = _plat(platform)
    if raw in _AGAIN:
        return {"kind": "again"}
    if raw in _SHOW_NUMBERS:
        return {"kind": "show_numbers"}
    if raw in _END_SESSION:
        return {"kind": "end_session"}
    if raw in _MUTE_WORDS:
        return {"kind": "mute"}
    m = _CLICK_NUM_RE.match(raw) or _CLICK_NUM_ZH_RE.match(raw)
    if m:
        n = int(m.group(1))
        if 1 <= n <= 99:
            return {"kind": "click_number", "number": n}
    if raw in _DOWN:
        return {"kind": "scroll", "delta": 120}
    if raw in _UP:
        return {"kind": "scroll", "delta": -120}
    if raw in _DOWN_PAGE:
        return {"kind": "scroll", "delta": 600}
    if raw in _UP_PAGE:
        return {"kind": "scroll", "delta": -600}
    if raw in _TOP:
        return {"kind": "scroll", "delta": -1200}
    if raw in _BOTTOM:
        return {"kind": "scroll", "delta": 1200}
    simple = {
        "next_tab": (_NEXT_TAB, "ctrl+tab"),
        "prev_tab": (_PREV_TAB, "ctrl+shift+tab"),
        "new_tab": (_NEW_TAB, _mod_key(plat, "t")),
        "save": (_SAVE, _mod_key(plat, "s")),
        "copy": (_COPY, _mod_key(plat, "c")),
        "paste": (_PASTE, _mod_key(plat, "v")),
        "select_all": (_SELECT_ALL, _mod_key(plat, "a")),
        "undo": (_UNDO, _mod_key(plat, "z")),
        "redo": (_REDO, _mod_key(plat, "shift+z")),
        "refresh": (_REFRESH, _mod_key(plat, "r")),
        "enter": (_ENTER, "enter"),
        "escape": (_ESCAPE, "escape"),
        "tab": (_TAB, "tab"),
    }
    for _name, (phrases, combo) in simple.items():
        if raw in phrases:
            return {"kind": "key", "combo": combo}
    # Website / URL intent: localized "open aidog.im" / "open aidog.im" /
    # "open https://example.com" — route to the browser opener, not launch_app.
    site = None
    for prefix in ("open website ", "open url ", "\u6253\u5f00\u7f51\u7ad9 ",
                   "\u6253\u5f00\u7f51\u9875 ", "open ", "\u6253\u5f00"):
        if raw.startswith(prefix):
            tail = raw[len(prefix):].strip()
            for suffix in (" \u8fd9\u4e2a\u7f51\u7ad9", " \u8fd9\u4e2a\u7f51\u9875",
                           " \u7f51\u7ad9", " \u7f51\u9875", " website", " url"):
                if tail.endswith(suffix):
                    tail = tail[:-len(suffix)].strip()
            if tail and " " not in tail and "." in tail and not tail.startswith("."):
                site = tail
            break
    if site:
        url = site if site.startswith(("http://", "https://")) else "https://" + site
        return {"kind": "browser_open", "url": url}
    for prefix in ("open ", "launch ", "switch to ", "\u6253\u5f00", "\u542f\u52a8", "\u5207\u5230"):
        if raw.startswith(prefix):
            app = raw[len(prefix):].strip()
            if not app:
                return None
            app = resolve_app_name(app, platform=plat)
            if not _APP_NAME_RE.match(app):
                return None
            return {"kind": "launch_app", "app": app}
    return None


def _gate(cmd: dict, settings: dict | None = None):
    from mycore import computer_use
    from mycore import safety_gate
    cur = settings if isinstance(settings, dict) else computer_use.read_settings()
    if not cur.get("enabled") or not cur.get("input_enabled"):
        return {"allow": False, "reason": "computer_use_disabled"}
    return safety_gate.evaluate_action(cmd, {})


def execute(cmd: object, *, adapter=None, settings: dict | None = None,
            now=None, platform: str | None = None) -> dict:
    """Run one parsed reflex action through the permission + safety gates."""
    if not isinstance(cmd, dict):
        return {"ok": False, "error": "bad_command"}
    kind = str(cmd.get("kind") or "")
    clock = now or time.time
    if kind == "remember_alias":
        return remember_alias(cmd.get("heard"), cmd.get("correct"),
                              state_dir=cmd.get("state_dir"))
    if kind == "forget_alias":
        return forget_alias(cmd.get("heard"), state_dir=cmd.get("state_dir"))
    if kind in ("end_session", "mute"):
        return {"ok": True, "action": kind}
    if kind == "show_numbers":
        from mycore import computer_use
        cur = settings if isinstance(settings, dict) else computer_use.read_settings()
        if not cur.get("enabled"):
            return {"ok": False, "error": "computer_use_disabled"}
        try:
            from mycore import takeover_service as _ts
            from mycore import desktop_takeover as _dt
            if adapter is not None and hasattr(adapter, "observe"):
                obs = adapter.observe()
            else:
                obs = _dt._default_observe()
            res = _ts.show_numbers(obs)
            return {"ok": bool(res.get("ok")), "action": "show_numbers",
                    "count": res.get("count", 0),
                    "error": str(res.get("error") or "")}
        except Exception as e:  # noqa: BLE001
            return {"ok": False, "error": type(e).__name__}
    if kind == "click_number":
        from mycore import computer_use
        cur = settings if isinstance(settings, dict) else computer_use.read_settings()
        if not cur.get("enabled") or not cur.get("input_enabled"):
            return {"ok": False, "error": "computer_use_disabled"}
        from mycore import takeover_service as _ts
        res = _ts.click_number(cmd.get("number"), adapter=adapter, settings=cur)
        return {"ok": bool(res.get("ok")), "action": "click_number",
                "error": str(res.get("error") or "")}
    if kind == "again":
        with _LAST_LOCK:
            last = dict(_LAST)
        if not last.get("delta") or clock() - float(last.get("ts") or 0) > _LAST_TTL_S:
            return {"ok": False, "error": "nothing_to_repeat"}
        cmd = {"kind": "scroll", "delta": int(last["delta"]) // 2 or int(last["delta"])}
        kind = "scroll"
    if kind not in ("scroll", "key", "launch_app", "browser_open"):
        return {"ok": False, "error": "unsupported_action"}
    verdict = _gate(cmd, settings)
    if not verdict.get("allow"):
        return {"ok": False, "error": str(verdict.get("reason") or "blocked")}
    try:
        if adapter is None:
            from mycore import desktop_takeover
            adapter = desktop_takeover.DesktopAdapter()
        adapter.act(cmd)
    except Exception as e:  # noqa: BLE001 - returned as short code, never raw
        code = getattr(e, "code", "") or getattr(e, "args", [""])[0] or type(e).__name__
        return {"ok": False, "error": str(code)[:80]}
    if kind == "scroll":
        with _LAST_LOCK:
            _LAST["delta"] = int(cmd.get("delta") or 0)
            _LAST["ts"] = float(clock())
    return {"ok": True, "action": kind}


def reset_last() -> None:
    with _LAST_LOCK:
        _LAST["delta"] = 0
        _LAST["ts"] = 0.0
