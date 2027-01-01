"""mycore.macdesktop — macOS accessibility backend for gated desktop batches.

Reads and acts on a named window through macOS Accessibility / System Events
via `osascript` (JXA). The same trust boundary as the Windows path applies:
no coordinate clicks, no global keystrokes, no process kills — only an
accessibility element resolved by window + role + control name, with a
unique-match requirement before any action.

Capabilities are reported honestly: without `osascript` or without the
Accessibility permission in System Settings the backend answers unavailable
with a sentence and never pretends a screen was read.

English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys

DEFAULT_LIMIT = 40
MAX_LIMIT = 200
MAX_NAME = 80
MAX_WINDOW = 120
TIMEOUT = 15

ROLE_MAP = {
    "AXButton": "Button", "AXTextField": "Edit", "AXTextArea": "Edit",
    "AXStaticText": "Text", "AXMenuItem": "MenuItem", "AXMenuBarItem": "MenuItem",
    "AXLink": "Hyperlink", "AXCheckBox": "CheckBox", "AXRadioButton": "RadioButton",
    "AXPopUpButton": "ComboBox", "AXComboBox": "ComboBox", "AXTabGroup": "TabItem",
    "AXRow": "ListItem", "AXCell": "ListItem", "AXSlider": "Slider",
    "AXOutline": "TreeItem", "AXDisclosureTriangle": "TreeItem",
}
KEEP_ROLES = frozenset({"Button", "Edit", "Text", "MenuItem", "Hyperlink",
                        "CheckBox", "RadioButton", "ComboBox", "TabItem",
                        "ListItem", "TreeItem", "Slider"})


class MacDesktopError(RuntimeError):
    """Honest refusal from the macOS desktop backend."""


def _call(argv, runner=None, timeout=TIMEOUT):
    """-> (rc, stdout, stderr). Accepts proc-like or tuple runners."""
    if runner is None:
        try:
            proc = subprocess.run(argv, capture_output=True, text=True,
                                  timeout=timeout)
            return proc.returncode, proc.stdout or "", proc.stderr or ""
        except subprocess.TimeoutExpired:
            return 124, "", "timeout"
        except FileNotFoundError:
            return 127, "", "osascript not found"
    try:
        out = runner(argv, timeout)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    except TypeError:
        out = runner(argv)
    if isinstance(out, tuple):
        return (out + ("", "", ""))[:3]
    return (getattr(out, "returncode", 0), getattr(out, "stdout", "") or "",
            getattr(out, "stderr", "") or "")


def probe(platform: str | None = None, which=shutil.which, runner=None) -> dict:
    plat = (platform if platform is not None else sys.platform).lower()
    if not plat.startswith("darwin"):
        return {"platform": plat or "unknown", "backend": "", "available": False,
                "why": "macOS accessibility backend is only for macOS"}
    if not which("osascript"):
        return {"platform": "macos", "backend": "", "available": False,
                "why": "osascript was not found, so the macOS accessibility tree "
                       "cannot be read"}
    rc, out, err = _call([
        "osascript", "-e",
        'tell application "System Events" to get UI elements enabled'], runner)
    text = (out or "").strip().lower()
    if rc == 0 and text == "true":
        return {"platform": "macos", "backend": "macos-ax", "available": True,
                "why": ""}
    return {"platform": "macos", "backend": "", "available": False,
            "why": "macOS Accessibility permission is not granted to AiDog "
                   "(System Settings > Privacy & Security > Accessibility)"}


def _clean(text: object, cap: int) -> str:
    return " ".join(str(text or "").split())[:cap]


def parse_tree(text: object, limit: int = DEFAULT_LIMIT) -> dict:
    """Parse tab-separated WINDOW/ROW lines from the JXA reader."""
    rows: list[dict] = []
    window = ""
    app = ""
    seen = 0
    for line in str(text or "").splitlines():
        parts = line.split("\t")
        if not parts:
            continue
        if parts[0] == "APP":
            app = _clean(parts[1] if len(parts) > 1 else "", MAX_WINDOW)
        elif parts[0] == "WINDOW":
            window = _clean(parts[1] if len(parts) > 1 else "", MAX_WINDOW)
        elif parts[0] == "ROW" and len(parts) >= 3:
            role = ROLE_MAP.get(parts[1], parts[1])
            if role not in KEEP_ROLES:
                continue
            name = _clean(parts[2], MAX_NAME)
            row = {"role": role, "name": name}
            if len(parts) >= 7 and all(str(f).strip().lstrip("-").isdigit()
                                       for f in parts[3:7]):
                x, y, w, h = (int(f) for f in parts[3:7])
                if w > 0 and h > 0:
                    row["rect"] = {"x": x, "y": y, "w": w, "h": h}
                    row["x"] = x + w // 2
                    row["y"] = y + h // 2
            if len(parts) >= 8 and str(parts[7]).strip():
                row["value"] = _clean(parts[7], 160)
            if len(parts) >= 9 and str(parts[8]).strip() == "1":
                row["focused"] = True
            rows.append(row)
            seen += 1
    cap = max(1, min(MAX_LIMIT, int(limit or DEFAULT_LIMIT)))
    truncated = len(rows) > cap
    out = {"window": window, "rows": rows[:cap], "seen": seen,
           "truncated": truncated, "backend": "macos-ax"}
    if app:
        out["app"] = app
    if not window:
        out["window"] = ""
        out["why"] = "no window has focus"
    return out


LOOK_JS = r'''
function run(argv) {
  const want = (argv[0] || "").toLowerCase();
  const limit = Number(argv[1] || 40);
  const se = Application("System Events");
  let procs = se.processes();
  let chosen = null;
  if (want) {
    for (let i = 0; i < procs.length; i++) {
      try {
        let wins = procs[i].windows();
        for (let j = 0; j < wins.length; j++) {
          let title = String(wins[j].name() || "");
          if (title.toLowerCase().indexOf(want) >= 0 && wins[j].attributes.byName('AXMinimized').value() !== true) {
            chosen = procs[i]; break;
          }
        }
      } catch (e) {}
      if (chosen) break;
    }
  } else {
    for (let i = 0; i < procs.length; i++) {
      try {
        if (procs[i].frontmost() === true) {
          if (procs[i].windows().length > 0) { chosen = procs[i]; break; }
        }
      } catch (e) {}
    }
  }
  if (!chosen) { return "NOWINDOW"; }
  let win = null;
  try {
    let wins = chosen.windows();
    for (let j = 0; j < wins.length; j++) {
      let title = String(wins[j].name() || "");
      if (want) {
        if (title.toLowerCase().indexOf(want) >= 0) { win = wins[j]; break; }
      } else { win = wins[j]; break; }
    }
  } catch (e) {}
  if (!win) { return "NOWINDOW"; }
  let appName = "";
  try { appName = String(chosen.name() || ""); } catch (e) {}
  let out = ["APP\t" + appName, "WINDOW\t" + String(win.name() || "")];
  let count = 0;
  let seen = 0;
  function walk(el, depth) {
    if (count >= limit || depth > 12) return;
    let role = "";
    try { role = String(el.role() || ""); } catch (e) { return; }
    let name = "";
    try { name = String(el.name() || el.description() || el.value() || ""); } catch (e) {}
    if (role && role !== "AXWindow" && role !== "AXApplication") {
      seen++;
      if (["AXButton","AXTextField","AXTextArea","AXStaticText","AXMenuItem","AXMenuBarItem","AXLink","AXCheckBox","AXRadioButton","AXPopUpButton","AXComboBox","AXTabGroup","AXRow","AXCell","AXSlider","AXOutline","AXDisclosureTriangle"].indexOf(role) >= 0) {
        let bx = "", by = "", bw = "", bh = "";
        try {
          let pos = el.position();
          let sz = el.size();
          if (pos && pos.length >= 2 && sz && sz.length >= 2) {
            let x = Math.round(Number(pos[0])), y = Math.round(Number(pos[1]));
            let w = Math.round(Number(sz[0])), h = Math.round(Number(sz[1]));
            if (isFinite(x) && isFinite(y) && w > 0 && h > 0) {
              bx = String(x); by = String(y); bw = String(w); bh = String(h);
            }
          }
        } catch (e2) {}
        let val = "";
        if (role === "AXTextArea" || role === "AXTextField" || role === "AXStaticText" || role === "AXComboBox") {
          try { val = String(el.value() || "").replace(/\t|\n|\r/g, " ").slice(0, 160); } catch (e3) {}
        }
        let foc = "";
        try {
          if (el.attributes.byName("AXFocused").value() === true) { foc = "1"; }
        } catch (e4) {}
        out.push("ROW\t" + role + "\t" + name.replace(/\t|\n|\r/g, " ") +
                 "\t" + bx + "\t" + by + "\t" + bw + "\t" + bh + "\t" + val +
                 "\t" + foc);
        count++;
      }
    }
    let kids = [];
    try { kids = el.uiElements(); } catch (e) { kids = []; }
    if (!kids || !kids.length) {
      try { kids = el.groups(); } catch (e2) { kids = []; }
    }
    for (let i = 0; i < kids.length && count < limit; i++) walk(kids[i], depth + 1);
  }
  let kids = [];
  try { kids = win.uiElements(); } catch (e) { kids = []; }
  if (!kids || !kids.length) { try { kids = win.groups(); } catch (e2) { kids = []; } }
  for (let i = 0; i < kids.length && count < limit; i++) walk(kids[i], 0);
  return out.join("\n");
}
'''

SCREEN_JS = r'''
ObjC.import("AppKit");
try {
  const s = $.NSScreen.mainScreen.frame;
  String(Math.round(Number(s.size.width))) + "x" + String(Math.round(Number(s.size.height)));
} catch (e) { ""; }
'''


FIND_JS = r'''
function run(argv) {
  const wantWin = (argv[0] || "");
  const wantRole = (argv[1] || "");
  const wantName = (argv[2] || "");
  const doIt = (argv[3] || "0") === "1";
  const verb = (argv[4] || "activate");
  const value = (argv[5] || "");
  const se = Application("System Events");
  let procs = se.processes();
  let win = null;
  for (let i = 0; i < procs.length && !win; i++) {
    let wins = [];
    try { wins = procs[i].windows(); } catch (e) { continue; }
    for (let j = 0; j < wins.length; j++) {
      let title = "";
      try { title = String(wins[j].name() || ""); } catch (e) {}
      if (title.toLowerCase().indexOf(wantWin.toLowerCase()) >= 0) { win = wins[j]; break; }
    }
  }
  if (!win) { return "ERROR\tnot_found"; }
  const roleFor = function(r) {
    var map = {"Button":"AXButton","Edit":"AXTextField","Text":"AXStaticText",
      "MenuItem":"AXMenuItem","Hyperlink":"AXLink","CheckBox":"AXCheckBox",
      "RadioButton":"AXRadioButton","ComboBox":"AXPopUpButton",
      "TabItem":"AXTabGroup","ListItem":"AXRow","TreeItem":"AXOutline",
      "Slider":"AXSlider"};
    return map[r] || r;
  };
  wantRole = roleFor(wantRole);
  let hits = [];
  function walk(el, depth) {
    if (hits.length > 5 || depth > 12) return;
    let role = "";
    try { role = String(el.role() || ""); } catch (e) { return; }
    let name = "";
    try { name = String(el.name() || el.description() || el.value() || ""); } catch (e) {}
    if (role && role !== "AXWindow" && role !== "AXApplication") {
      let roles = [role];
      if (role === "AXTextArea") roles.push("AXTextField");
      let matchRole = roles.indexOf(wantRole) >= 0;
      if (wantRole === "AXTextField" && role === "AXTextField") matchRole = true;
      if (matchRole && wantName && name.indexOf(wantName) >= 0) hits.push({el: el, role: role, name: name});
      else if (matchRole && !wantName) hits.push({el: el, role: role, name: name});
    }
    let kids = [];
    try { kids = el.uiElements(); } catch (e) { kids = []; }
    if (!kids || !kids.length) { try { kids = el.groups(); } catch (e2) { kids = []; } }
    for (let i = 0; i < kids.length && hits.length <= 5; i++) walk(kids[i], depth + 1);
  }
  let kids = [];
  try { kids = win.uiElements(); } catch (e) { kids = []; }
  if (!kids || !kids.length) { try { kids = win.groups(); } catch (e2) { kids = []; } }
  for (let i = 0; i < kids.length && hits.length <= 5; i++) walk(kids[i], 0);
  if (hits.length === 0) { return "ERROR\tnot_found"; }
  if (hits.length > 1) { return "ERROR\tambiguous\t" + String(hits.length); }
  let hit = hits[0];
  if (!doIt) { return "OK\t" + hit.role + "\t" + String(hit.name).replace(/\t|\n/g, " "); }
  try {
    if (verb === "setvalue") {
      hit.el.value = value;
    } else {
      let acts = [];
      try { acts = hit.el.actions(); } catch (e) {}
      let pressed = false;
      for (let k = 0; k < acts.length; k++) {
        try {
          let nm = String(acts[k].name() || "");
          if (nm === "AXPress" || !pressed) { acts[k].perform(); pressed = true; if (nm === "AXPress") break; }
        } catch (e) {}
      }
      if (!pressed) { return "ERROR\tno_action"; }
    }
    return "DONE\t" + verb + "\t" + hit.role + "\t" + String(hit.name).replace(/\t|\n/g, " ");
  } catch (e) { return "ERROR\tact_failed"; }
}
'''


def _jxa(script: str, args: list[str], runner=None) -> tuple[int, str, str]:
    argv = ["osascript", "-l", "JavaScript", "-e", script] + list(args)
    return _call(argv, runner)


def screen_size(runner=None) -> tuple[int, int] | None:
    """Return the main display size in points (fallback when capture is off)."""
    rc, out, err = _jxa(SCREEN_JS, [], runner)
    if rc != 0:
        return None
    text = (out or "").strip().splitlines()
    raw = text[-1].strip() if text else ""
    if "x" not in raw:
        return None
    try:
        w, h = raw.split("x", 1)
        wv, hv = int(w), int(h)
    except ValueError:
        return None
    if wv <= 0 or hv <= 0:
        return None
    return wv, hv


def _err_from(out: str, err: str, rc: int) -> str:
    low = (out + " " + err).lower()
    if "not allowed assistive access" in low or "-1719" in low or "-25211" in low:
        return ("macOS Accessibility permission is not granted to AiDog "
                "(System Settings > Privacy & Security > Accessibility)")
    text = (out or err or "").strip().splitlines()
    return text[-1][:160] if text else f"osascript failed (exit {rc})"


def look(window: str = "", limit: int = DEFAULT_LIMIT, runner=None) -> dict:
    cap = max(1, min(MAX_LIMIT, int(limit or DEFAULT_LIMIT)))
    rc, out, err = _jxa(LOOK_JS, [_clean(window, MAX_WINDOW), str(cap)], runner)
    if rc != 0:
        raise MacDesktopError(_err_from(out, err, rc))
    if out.strip() == "NOWINDOW":
        return {"window": "", "rows": [], "seen": 0, "truncated": False,
                "backend": "macos-ax", "why": "no window has focus"}
    parsed = parse_tree(out, cap)
    if not parsed["window"]:
        parsed["why"] = "no matching window"
    return parsed


def _find_args(window: str, role: str, name: str, verb: str,
               value=None) -> list[str]:
    return [_clean(window, MAX_WINDOW), str(role or ""), _clean(name, MAX_NAME),
            "0", str(verb or "activate"), str(value or "")]


def _parse_find(out: str, err: str, rc: int) -> dict:
    line = (out or "").strip().splitlines()
    first = line[-1] if line else ""
    parts = first.split("\t")
    if rc != 0:
        return {"ok": False, "error": _err_from(out, err, rc)}
    if parts and parts[0] == "OK":
        return {"ok": True, "role": parts[1] if len(parts) > 1 else "",
                "name": parts[2] if len(parts) > 2 else "", "matches": 1}
    if parts and parts[0] == "DONE":
        return {"ok": True, "done": True,
                "verb": parts[1] if len(parts) > 1 else "",
                "role": parts[2] if len(parts) > 2 else "",
                "name": parts[3] if len(parts) > 3 else "", "matches": 1}
    code = parts[1] if len(parts) > 1 else "failed"
    return {"ok": False, "error": code, "matches": 0 if code == "not_found"
            else int(parts[2]) if len(parts) > 2 and str(parts[2]).isdigit()
            else 0}


def plan(window: str, role: str, name: str, verb: str = "activate",
         value=None, runner=None) -> dict:
    role = str(role or "")
    rc, out, err = _jxa(FIND_JS, _find_args(window, role, name, verb, value),
                        runner)
    res = _parse_find(out, err, rc)
    res["backend"] = "macos-ax"
    res["value_len"] = len(str(value or "")) if verb == "setvalue" else 0
    return res


def act(window: str, role: str, name: str, verb: str = "activate",
        value=None, yes: bool = False, runner=None) -> dict:
    if not yes:
        out = plan(window, role, name, verb=verb, value=value, runner=runner)
        out["done"] = False
        out["why"] = ("nothing was touched: this is a plan, and performing it "
                      "needs yes=True")
        return out
    args = _find_args(window, role, name, verb, value)
    args[3] = "1"
    rc, out, err = _jxa(FIND_JS, args, runner)
    res = _parse_find(out, err, rc)
    res["backend"] = "macos-ax"
    res["done"] = bool(res.get("done"))
    if res.get("ok") and not res.get("done"):
        res["ok"] = False
        res["error"] = res.get("error") or "act_failed"
    return res
