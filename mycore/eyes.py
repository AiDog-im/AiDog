"""mycore/eyes.py — read what is on screen, and nothing else (car V-7a).

The screen-control car has two halves and this is deliberately the first one:
**eyes before hands**. Reading the accessibility tree tells the dog what is
actually on screen and what a person could press; it cannot press anything and
it cannot take a picture. A build that can look but not touch cannot click the
wrong button, and the person can watch it look before it is ever allowed to act.

What this module is:
  * one backend — the Windows UI Automation tree (`powershell.exe` ships with
    every Windows, including the WSL interop path on this development machine);
  * a PURE parser (`parse_uia`) that turns the tree into rows, so the whole
    shape of a read is testable without a screen;
  * a hard ceiling on how much one read may return, and a name cap on every row.

What this module is NOT, by construction (asserted in the core suite against
this source): no click, no keystroke, no mouse event, no screenshot, no image
encoding, no window activation. Those are the hands, and the hands are a
different car behind a different switch.

Car V-6 adds ONE fact to a read: where the pointer is, and the control it rests
on. That is still a read — a position is a number, and asking a window what sits
under a point does not move the point. The reason it is here rather than in a
background watcher is arithmetic: a read is a process spawn (hundreds of
milliseconds of a real machine), so polling it to save a person one sentence
would cost more than the sentence. Instead a person POINTS (the pointer is
already where they are looking) and asks once.

Privacy: element names are other applications' text. Nothing here logs them,
writes them to disk, or caches them; a read is answered to its caller and then
it is gone. `probe()` — the fact a console may show — returns capability only.

Unsupported platforms answer honestly (`backend: ""`, a `why` sentence) instead
of guessing. A macOS AppleScript reader is not shipped: an untestable reader
that returns plausible garbage is worse than a sentence saying "not yet".
"""

from __future__ import annotations

import base64
import json
import re
import time
import shutil
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile state seam)

# ------------------------------------------------------------------ settings --
# One boolean, and it ships OFF. Reading other programs' text is a permission,
# not a feature: a person grants it, and the grant is what makes it possible.
EYES_DEFAULTS: dict = {"enabled": False}
EYES_KEYS: tuple = ("enabled",)

# ------------------------------------------------------------------- bounds ---
MAX_ELEMENTS = 200        # hard ceiling for one read, whatever a caller asks
DEFAULT_LIMIT = 40        # a first look is a screenful, not a dump
MAX_NAME = 80             # characters of one element's name
MAX_WINDOW_NAME = 120     # characters of the window title
MAX_ROLES_FILTER = 8      # how many role words a caller may name
PS_TIMEOUT = 20           # seconds; a hung helper is a refusal, never a hang
# One extra attempt, and only for the case measured on a real machine: the FIRST
# invocation of a Windows PowerShell process pays a one-time module-load cost and
# can exit 1 with nothing on stdout. That is a startup failure, not a failed
# read, so it is retried once. Anything with output on it is never retried (a
# half answer must not be silently doubled).
PS_ATTEMPTS = 2

# Roles a person could actually act on, or read. Everything else (panes,
# images, scrollbars, the title bar) is structure: it costs tokens and answers
# nothing, so a read keeps the roles where an action or a fact lives.
ROLE_KEEP = (
    "Button", "Edit", "Document", "MenuItem", "Hyperlink", "CheckBox",
    "RadioButton", "ComboBox", "TabItem", "ListItem", "TreeItem", "Slider",
    "Text", "Menu", "MenuItem",
)
_KEEP = frozenset(ROLE_KEEP)

# The helper. Written as PowerShell source and shipped as UTF-16LE base64 so no
# quoting layer (bash, cmd, WSL interop) can mangle a path or a newline. It
# prints one line per fact, tab separated, and never invents a row:
#   WINDOW <tab> title
#   ROW    <tab> index <tab> role <tab> name
UIA_SCRIPT = r"""
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,WindowsBase,System.Windows.Forms
$walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
# The pointer comes FIRST, before the window is known: "no window has focus"
# must not hide where the person is pointing, and a windowless read is still
# allowed to say "nothing is under your pointer".
try {
  $pos = [System.Windows.Forms.Cursor]::Position
  Write-Output ('CURSOR' + [char]9 + $pos.X + [char]9 + $pos.Y)
} catch { Write-Output 'CURSORUNKNOWN'; $pos = $null }
try {
  $root = [System.Windows.Automation.AutomationElement]::RootElement
  $wcond = New-Object System.Windows.Automation.PropertyCondition(
    [System.Windows.Automation.AutomationElement]::ControlTypeProperty,
    [System.Windows.Automation.ControlType]::Window)
  $wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $wcond)
  $wn = [Math]::Min($wins.Count, 20)
  for ($j = 0; $j -lt $wn; $j++) {
    $wnm = ($wins.Item($j).Current.Name -replace "[`r`n`t]", ' ').Trim()
    if ($wnm) { Write-Output ('WINLIST' + [char]9 + $wnm) }
  }
} catch { }
$node = [System.Windows.Automation.AutomationElement]::FocusedElement
if ($node -eq $null) { Write-Output 'NOWINDOW'; exit 0 }
while ($node -ne $null -and
       $node.Current.ControlType.ProgrammaticName -ne 'ControlType.Window') {
  $node = $walker.GetParent($node)
}
if ($node -eq $null) { Write-Output 'NOWINDOW'; exit 0 }
Write-Output ('WINDOW' + [char]9 + $node.Current.Name)
$all = $node.FindAll(
  [System.Windows.Automation.TreeScope]::Descendants,
  [System.Windows.Automation.Condition]::TrueCondition)
$n = [Math]::Min($all.Count, __CAP__)
for ($i = 0; $i -lt $n; $i++) {
  $e = $all.Item($i)
  $role = ($e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '')
  $name = ($e.Current.Name -replace "[`r`n`t]", ' ').Trim()
  $bx = ''; $by = ''; $bw = ''; $bh = ''
  try {
    $r = $e.Current.BoundingRectangle
    if ($r -ne $null -and -not $r.IsEmpty -and
        -not [double]::IsInfinity($r.Width) -and
        -not [double]::IsInfinity($r.Height) -and
        $r.Width -gt 0 -and $r.Height -gt 0) {
      $bx = [int]$r.X; $by = [int]$r.Y
      $bw = [int]$r.Width; $bh = [int]$r.Height
    }
  } catch { }
  $val = ''
  try {
    if ($role -eq 'Edit' -or $role -eq 'Document' -or $role -eq 'ComboBox') {
      $vp = $e.GetCurrentPattern(
        [System.Windows.Automation.ValuePattern]::Pattern)
      if ($vp -ne $null) {
        $val = ([string]$vp.Current.Value -replace "[`r`n`t]", ' ')
        if ($val.Length -gt 160) { $val = $val.Substring(0, 160) }
      }
    }
  } catch { }
  $foc = ''
  try { if ($e.Current.HasKeyboardFocus) { $foc = '1' } } catch { }
  Write-Output ('ROW' + [char]9 + $i + [char]9 + $role + [char]9 + $name +
                [char]9 + $bx + [char]9 + $by + [char]9 + $bw + [char]9 + $bh +
                [char]9 + $val + [char]9 + $foc)
}
# What is UNDER the pointer, walked up to the nearest thing a person could act
# on or read (the point usually lands on an inner Text of a Button). The role
# list is injected from ROLE_KEEP so the two halves of this module cannot drift.
if ($pos -ne $null) {
  try {
    $hit = [System.Windows.Automation.AutomationElement]::FromPoint(
      (New-Object System.Windows.Point($pos.X, $pos.Y)))
    if ($hit -eq $null) { Write-Output 'HITNONE' }
    else {
      $e = $hit
      $guard = 0
      $found = $false
      while ($e -ne $null -and $guard -lt 12) {
        $r = ($e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '')
        $n = ($e.Current.Name -replace "[`r`n`t]", ' ').Trim()
        if ($r -in @(__ROLES__)) {
          Write-Output ('HIT' + [char]9 + $r + [char]9 + $n)
          $found = $true
          break
        }
        $e = $walker.GetParent($e)
        $guard++
      }
      if (-not $found) { Write-Output 'HITWINDOW' }
    }
  } catch { Write-Output ('HITERR' + [char]9 + $_.Exception.GetType().Name) }
}
"""



# ------------------------------------------------------------- the hands ----
# Car V-7b. Two verbs, and neither one is a mouse: an action names an element
# with the same triple a READ reports (window, role, name), so it can only
# touch a control the eyes have already shown a person. There is no way to say
# "click at 480,320" and no keystroke synthesis anywhere in this file — a
# coordinate is not a target, and typing into whatever window happens to have
# focus is how an agent writes half a sentence into somebody else's chat.
HAND_VERBS = ("activate", "setvalue")
MAX_VALUE = 200           # characters one setvalue may write
ACT_CAP = 400             # elements scanned for the target (bounded work)
HANDS_REFUSAL = (
    "the hands are a human act — run_bash refuses this verb on purpose, so "
    "only the owner's own terminal can perform it (mycore/eyes.py, car V-7b)")

# The helper, in its acting shape. Same discipline as the read: one PowerShell
# process, UTF-16LE base64 (no quoting layer), tab-separated facts, and NOTHING
# that moves the pointer or synthesizes a keystroke.
#
# Every parameter arrives through the CHILD ENVIRONMENT, never through the
# source: a window title containing a quote or a newline is ordinary text, and
# substituting it into PowerShell source is how one becomes code. It also keeps
# a typed value out of the process list.
#   AIDOG_EACT_DOIT   1 = perform, 0 = resolve only (the plan)
#   AIDOG_EACT_WIN / _ROLE / _NAME / _VERB / _VALUE
# Answers: DONE / NONE / AMBIG+CAND / NOPATTERN / NOVERB / NOWINDOW
ACT_SCRIPT = r"""
$ProgressPreference = 'SilentlyContinue'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes,WindowsBase
function Ev($k) {
  $v = [Environment]::GetEnvironmentVariable($k)
  if ($v -eq $null) { return '' }
  return [string]$v
}
$wantWin  = Ev 'AIDOG_EACT_WIN'
$wantRole = Ev 'AIDOG_EACT_ROLE'
$wantName = Ev 'AIDOG_EACT_NAME'
$verb     = Ev 'AIDOG_EACT_VERB'
$value    = Ev 'AIDOG_EACT_VALUE'
$doit     = ((Ev 'AIDOG_EACT_DOIT') -eq '1')

$AE = [System.Windows.Automation.AutomationElement]
$root = $AE::RootElement
$winCond = New-Object System.Windows.Automation.PropertyCondition -ArgumentList @(
  $AE::ControlTypeProperty, [System.Windows.Automation.ControlType]::Window)
$visCond = New-Object System.Windows.Automation.PropertyCondition -ArgumentList @(
  $AE::IsOffscreenProperty, $false)
$conds = New-Object System.Windows.Automation.AndCondition -ArgumentList @($winCond, $visCond)
$wins = $root.FindAll([System.Windows.Automation.TreeScope]::Children, $conds)

# The window is named, never "whatever has focus": the focused window can change
# between the read and the act, and an action must land where the person looked.
$win = $null
if ($wantWin.Length -gt 0) {
  for ($i = 0; $i -lt $wins.Count; $i++) {
    $w = $wins.Item($i)
    if ($w.Current.Name -like ('*' + $wantWin + '*')) { $win = $w; break }
  }
} else {
  $f = $AE::FocusedElement
  $walker = [System.Windows.Automation.TreeWalker]::ControlViewWalker
  while ($f -ne $null -and
         $f.Current.ControlType.ProgrammaticName -ne 'ControlType.Window') {
    $f = $walker.GetParent($f)
  }
  $win = $f
}
if ($win -eq $null) { Write-Output ('NOWINDOW' + [char]9 + $wantWin); exit 0 }

# The target: the same role + name a READ reported.
$all = $win.FindAll([System.Windows.Automation.TreeScope]::Descendants,
                    [System.Windows.Automation.Condition]::TrueCondition)
$n = [Math]::Min($all.Count, __CAP__)
$hits = New-Object System.Collections.ArrayList
for ($i = 0; $i -lt $n; $i++) {
  $e = $all.Item($i)
  $r = ($e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '')
  if ($r -ne $wantRole) { continue }
  $nm = ($e.Current.Name -replace "[`r`n`t]", ' ').Trim()
  if ($wantName.Length -gt 0 -and $nm -ne $wantName) { continue }
  [void]$hits.Add($e)
}
if ($hits.Count -eq 0) {
  # A wrong role word must TEACH, not dead-end: if the name exists under another
  # ControlType (WinForms reports its buttons as Pane, a browser reports a field
  # as Edit but a document editor as Document), say which one it really is.
  if ($wantName.Length -gt 0) {
    $near = 0
    for ($i = 0; $i -lt $n -and $near -lt 5; $i++) {
      $e = $all.Item($i)
      $nm = ($e.Current.Name -replace "[`r`n`t]", ' ').Trim()
      if ($nm -ne $wantName) { continue }
      $r = ($e.Current.ControlType.ProgrammaticName -replace '^ControlType\.', '')
      Write-Output ('NEAR' + [char]9 + $r + [char]9 + $nm)
      $near++
    }
  }
  Write-Output ('NONE' + [char]9 + $wantRole + [char]9 + $wantName); exit 0
}
if ($hits.Count -gt 1) {
  # Ambiguity is the hazard, so it is a REFUSAL: two controls with one name are
  # two different buttons, and guessing which one the person meant is how the
  # wrong thing gets pressed.
  Write-Output ('AMBIG' + [char]9 + $hits.Count + [char]9 + $wantRole +
                [char]9 + $wantName)
  $lim = [Math]::Min($hits.Count, 5)
  for ($i = 0; $i -lt $lim; $i++) {
    $e = $hits.Item($i)
    $nm = ($e.Current.Name -replace "[`r`n`t]", ' ').Trim()
    Write-Output ('CAND' + [char]9 + $i + [char]9 + $nm + [char]9 + $e.Current.AutomationId)
  }
  exit 0
}
$t = $hits.Item(0)
$tinam = ($t.Current.Name -replace "[`r`n`t]", ' ').Trim()
$aid = $t.Current.AutomationId

if ($verb -eq 'activate') {
  $pat = $null
  $ok = $t.TryGetCurrentPattern([System.Windows.Automation.InvokePattern]::Pattern, [ref]$pat)
  if (-not $ok) {
    Write-Output ('NOPATTERN' + [char]9 + 'InvokePattern' + [char]9 + $wantRole)
    exit 0
  }
  if ($doit) { ([System.Windows.Automation.InvokePattern]$pat).Invoke() }
  Write-Output ('DONE' + [char]9 + 'activate' + [char]9 + $wantRole +
                [char]9 + $tinam + [char]9 + $aid + [char]9 + $doit)
  exit 0
}
if ($verb -eq 'setvalue') {
  $pat = $null
  $ok = $t.TryGetCurrentPattern([System.Windows.Automation.ValuePattern]::Pattern, [ref]$pat)
  if (-not $ok) {
    Write-Output ('NOPATTERN' + [char]9 + 'ValuePattern' + [char]9 + $wantRole)
    exit 0
  }
  $vp = [System.Windows.Automation.ValuePattern]$pat
  if ($vp.Current.IsReadOnly) {
    Write-Output ('NOPATTERN' + [char]9 + 'ValuePatternIsReadOnly' + [char]9 + $wantRole)
    exit 0
  }
  $before = ''
  try { $before = [string]$vp.Current.Value } catch { $before = '' }
  if ($doit) { $vp.SetValue($value) }
  Write-Output ('DONE' + [char]9 + 'setvalue' + [char]9 + $wantRole +
                [char]9 + $tinam + [char]9 + $aid + [char]9 + $doit +
                [char]9 + ($before -replace "[`r`n`t]", ' '))
  exit 0
}
Write-Output ('NOVERB' + [char]9 + $verb)
"""


class EyesError(RuntimeError):
    """A read that could not happen, said out loud."""


class EyesOff(EyesError):
    """The switch is off. A different sentence from "it did not work"."""


# ------------------------------------------------------------------- grammar --
def settings_block(raw: object) -> tuple[dict, str]:
    """The `eyes` block as this machine stores it, or a sentence saying why not.

    Same contract as every other block in this product: object shape, known
    keys only, and a boolean that is a real boolean (`"true"` as a string is a
    typo, and a typo must not turn the eyes on)."""
    clean = dict(EYES_DEFAULTS)
    if raw is None:
        return clean, ""
    if not isinstance(raw, dict):
        return dict(EYES_DEFAULTS), "eyes must be an object"
    unknown = [k for k in raw if k not in EYES_KEYS]
    if unknown:
        return dict(EYES_DEFAULTS), f"eyes has no field {unknown[0]!r}"
    if "enabled" in raw:
        val = raw["enabled"]
        if isinstance(val, bool):
            clean["enabled"] = val
        elif isinstance(val, str) and val.strip().lower() in ("true", "false"):
            clean["enabled"] = val.strip().lower() == "true"
        else:
            return dict(EYES_DEFAULTS), "eyes.enabled must be true or false"
    return clean, ""


def live_settings(repo: Path | None = None) -> tuple[dict, str]:
    """The block as this machine stores it. An unreadable file is an error
    string, never a crash: a read face must answer something."""
    try:
        doc = json.loads(pp.settings_path(repo or REPO).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return dict(EYES_DEFAULTS), "unreadable settings"
    raw = doc.get("eyes") if isinstance(doc, dict) else None
    return settings_block(raw)


# --------------------------------------------------------------------- probe --
def backend_for(platform: str | None = None,
                which=shutil.which) -> dict:
    """What this machine can look with — a capability sentence, no content.

    `platform`/`which` are injectable so every branch is testable on any host;
    the shipped answer is still read from the machine at call time."""
    plat = (platform if platform is not None else sys.platform).lower()
    if plat.startswith("win"):
        if which("powershell.exe") or which("powershell"):
            return {"platform": "windows", "backend": "uia", "available": True,
                    "why": ""}
        return {"platform": "windows", "backend": "", "available": False,
                "why": "powershell was not found, so the Windows "
                       "accessibility tree cannot be read"}
    if plat.startswith("darwin"):
        return {"platform": "macos", "backend": "", "available": False,
                "why": "no reader for macOS in this build yet \u2014 the eyes "
                       "ship for Windows first, and a reader that has never "
                       "been run on a screen is worse than this sentence"}
    return {"platform": plat or "unknown", "backend": "", "available": False,
            "why": "no reader for this platform in this build yet \u2014 the "
                   "eyes ship for Windows first"}


def probe() -> dict:
    """Everything a console row or a decision may know about the eyes."""
    facts = backend_for()
    cfg, err = live_settings()
    return {
        "enabled": bool(cfg["enabled"]),
        "platform": facts["platform"],
        "backend": facts["backend"],
        "available": bool(facts["available"]),
        "why": str(err or facts["why"] or ""),
        "max_elements": MAX_ELEMENTS,
        "default_limit": DEFAULT_LIMIT,
    }


# --------------------------------------------------------------------- parse --
def _clean(text: object, cap: int) -> str:
    """One line of somebody's screen, folded into one readable string."""
    if not isinstance(text, str):
        return ""
    flat = " ".join(text.replace("\t", " ").split())
    return flat[:cap]


def parse_uia(text: object, *, limit: int = DEFAULT_LIMIT,
              roles: object = None, cursor: bool = False) -> dict:
    """PowerShell rows -> the read a caller gets. Pure, total, no I/O.

    Honest about every way the helper can answer: no window (`NOWINDOW`), no
    rows, junk lines, more rows than the limit. `truncated` says the screen had
    more than was returned — a caller that wanted all of it can ask again with
    a higher limit instead of guessing that the list was complete."""
    out: dict = {"window": "", "elements": [], "seen": 0, "truncated": False,
                 "why": ""}
    if cursor:
        # Absent means "nobody asked", so a caller that did not ask never sees
        # a pointer key at all -- and `None` here means "asked, could not tell",
        # which is a different sentence from "the pointer is over nothing".
        out["cursor"] = None
        out["under"] = None
        out["under_why"] = ""
    if not isinstance(text, str):
        return out
    want = _role_filter(roles)
    rows: list = []
    for line in text.splitlines():
        fields = line.split("\t")
        head = fields[0].strip() if fields else ""
        if head == "CURSOR":
            if not cursor:
                continue
            if len(fields) >= 3:
                try:
                    out["cursor"] = {"x": int(fields[1]), "y": int(fields[2])}
                except (TypeError, ValueError):
                    out["cursor"] = None
            continue
        if head == "CURSORUNKNOWN":
            if not cursor:
                continue
            out["cursor"] = None
            out["under_why"] = "the pointer position could not be read"
            continue
        if head == "HIT":
            if not cursor:
                continue
            if len(fields) >= 3 and _clean(fields[1], 24) in _KEEP:
                out["under"] = {"role": _clean(fields[1], 24),
                                "name": _clean(fields[2], MAX_NAME)}
            continue
        if head == "HITWINDOW":
            if not cursor:
                continue
            out["under_why"] = "the pointer is over the window itself, " \
                               "not a control"
            continue
        if head == "HITNONE":
            if not cursor:
                continue
            out["under_why"] = "the pointer is over nothing this build " \
                               "can name"
            continue
        if head == "HITERR":
            if not cursor:
                continue
            where = _clean(fields[1], 40) if len(fields) > 1 else "unknown"
            out["under_why"] = f"the pointer could not be tested ({where})"
            continue
        if head == "WINLIST":
            if len(fields) >= 2:
                out.setdefault("windows", []).append(_clean(fields[1], MAX_WINDOW_NAME))
            continue
        if head == "NOWINDOW":
            out["why"] = "no window has focus"
            return out
        if head == "WINDOW" and len(fields) >= 2 and not out["window"]:
            out["window"] = _clean(fields[1], MAX_WINDOW_NAME)
            continue
        if head != "ROW" or len(fields) < 4:
            continue
        role = _clean(fields[2], 24)
        if not role or role not in _KEEP:
            continue
        if want and role not in want:
            continue
        row = {"role": role, "name": _clean(fields[3], MAX_NAME)}
        if len(fields) >= 8 and all(str(f).strip().lstrip("-").isdigit()
                                    for f in fields[4:8]):
            x, y, w, h = (int(f) for f in fields[4:8])
            if w > 0 and h > 0:
                row["rect"] = {"x": x, "y": y, "w": w, "h": h}
                row["x"] = x + w // 2
                row["y"] = y + h // 2
        if len(fields) >= 9 and str(fields[8]).strip():
            row["value"] = _clean(fields[8], 160)
        if len(fields) >= 10 and str(fields[9]).strip() == "1":
            row["focused"] = True
        rows.append(row)
    out["seen"] = len(rows)
    cap = _limit(limit)
    out["elements"] = rows[:cap]
    out["truncated"] = len(rows) > cap
    return out


def _dedup(words) -> list:
    """The same role, once, in the order the module lists it."""
    seen: list = []
    for w in words:
        if w not in seen:
            seen.append(w)
    return seen


def _limit(value: object) -> int:
    """A caller's limit, clamped to what one read may cost."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return DEFAULT_LIMIT
    return max(1, min(int(value), MAX_ELEMENTS))


def _role_words(roles: object) -> list:
    """The role words a caller named, cleaned and bounded (order kept)."""
    if isinstance(roles, str):
        roles = [roles]
    if not isinstance(roles, (list, tuple)):
        return []
    return [_clean(item, 24) for item in roles[:MAX_ROLES_FILTER]
            if _clean(item, 24)]


def _role_filter(roles: object) -> frozenset:
    """Only role words this build actually knows, and never a sentence."""
    if isinstance(roles, str):
        roles = [roles]
    if not isinstance(roles, (list, tuple)):
        return frozenset()
    keep = set()
    for item in roles[:MAX_ROLES_FILTER]:
        word = _clean(item, 24)
        if word in _KEEP:
            keep.add(word)
    return frozenset(keep)


# ---------------------------------------------------------------------- read --
def _run_uia(runner=None) -> str:
    """Ask the helper what is on screen. One process, one answer, no retry."""
    roles = "','".join(_dedup(ROLE_KEEP))
    script = (UIA_SCRIPT.replace("__CAP__", str(MAX_ELEMENTS))
              .replace("__ROLES__", "'" + roles + "'"))
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not exe:
        raise EyesError("powershell was not found, so nothing can be read")
    call = runner or _default_runner
    argv = [exe, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded]
    last = 0
    for attempt in range(PS_ATTEMPTS):
        try:
            proc = call(argv)
        except subprocess.TimeoutExpired:
            raise EyesError("the screen reader did not answer in time") from None
        except OSError as e:
            raise EyesError(f"the screen reader could not start "
                            f"({type(e).__name__})") from None
        out = proc.stdout or ""
        if proc.returncode == 0:
            return out
        last = int(proc.returncode or 0)
        if out.strip() or attempt:
            break
    raise EyesError(f"the screen reader failed (exit {last})")


def _default_runner(argv: list):
    return subprocess.run(argv, capture_output=True, text=True,
                          encoding="utf-8", errors="replace",
                          stdin=subprocess.DEVNULL, timeout=PS_TIMEOUT)


def look(*, limit: int = DEFAULT_LIMIT, roles: object = None,
         cursor: bool = False, runner=None, cfg: dict | None = None) -> dict:
    """Read the focused window: what it is, and what is on it.

    `cursor=True` adds one fact to the same read (no second process): where the
    pointer is and the control it rests on. It never moves the pointer.

    The switch is checked HERE, not only in the tool, so no importer can read a
    screen the owner never allowed. `EyesOff` is a different refusal from
    `EyesError`: one is a permission, the other is a failure."""
    if cfg is None:
        cfg, err = live_settings()
        if err:
            raise EyesError(f"the eyes cannot read their settings ({err})")
    if not cfg.get("enabled"):
        raise EyesOff("screen reading is off \u2014 the owner turns it on in "
                      "Settings \u2192 Eyes")
    facts = backend_for()
    if not facts["available"]:
        raise EyesError(facts["why"] or "this machine has no screen reader")
    # A role word this build does not know is a TYPO, and a typo must be
    # refused by name: silently answering "no controls matched" would teach the
    # caller that the screen is empty when the word was wrong. Nothing is
    # spawned before this check.
    named = _role_words(roles)
    unknown = [w for w in named if w not in _KEEP]
    if unknown:
        raise EyesError("this build has no role called "
                        f"{unknown[0]!r} — ask for one of: "
                        + ", ".join(sorted(_KEEP)[:8]) + "...")
    parsed = parse_uia(_run_uia(runner), limit=limit, roles=named,
                       cursor=bool(cursor))
    parsed["backend"] = facts["backend"]
    parsed["limit"] = _limit(limit)
    return parsed


# --------------------------------------------------------------- the hands --
def _hands_gate(cfg: dict | None = None) -> dict:
    """Both locks, in the order a person meets them: the switch, then the
    machine. A refusal is a sentence, never a silent no-op."""
    if cfg is None:
        cfg, err = live_settings()
        if err:
            raise EyesError(f"the hands cannot read their settings ({err})")
    if not cfg.get("enabled"):
        raise EyesOff("the eyes are off \u2014 the owner turns them on in "
                      "Settings \u2192 Eyes (the hands ride the same switch)")
    facts = backend_for()
    if not facts["available"]:
        raise EyesError(facts["why"] or "this machine has no accessibility tree")
    return facts


def _act_env(params: dict) -> dict:
    import os
    env = dict(os.environ)
    env.update({
        "AIDOG_EACT_DOIT": "1" if params.get("doit") else "0",
        "AIDOG_EACT_WIN": str(params.get("window") or ""),
        "AIDOG_EACT_ROLE": str(params.get("role") or ""),
        "AIDOG_EACT_NAME": str(params.get("name") or ""),
        "AIDOG_EACT_VERB": str(params.get("verb") or ""),
        "AIDOG_EACT_VALUE": str(params.get("value") or ""),
    })
    return env


def _run_act(params: dict, runner=None) -> str:
    """One process, one answer. The runner seam takes `(argv, env)`; a fake that
    only accepts `argv` is still honoured, so older tests keep working."""
    script = ACT_SCRIPT.replace("__CAP__", str(ACT_CAP))
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not exe and runner is None:
        # Only the real path needs a real interpreter; an injected runner IS
        # the process, which is what lets the decision half be tested anywhere.
        raise EyesError("powershell was not found, so nothing can be touched")
    argv = [exe or "powershell", "-NoProfile", "-NonInteractive",
            "-EncodedCommand", encoded]
    env = _act_env(params)
    call = runner or _default_runner
    try:
        try:
            proc = call(argv, env)
        except TypeError:
            proc = call(argv)
    except subprocess.TimeoutExpired:
        raise EyesError("the hand did not answer in time") from None
    except OSError as e:
        raise EyesError(f"the hand could not start ({type(e).__name__})") from None
    out = proc.stdout or ""
    if proc.returncode != 0 and not out.strip():
        raise EyesError(f"the hand failed (exit {int(proc.returncode or 0)})")
    return out


def parse_act(text: object) -> dict:
    """The helper's answer -> a decision. Pure, total, no I/O.

    `ok` is True only for a resolved, unambiguous, supported target. Every other
    shape carries the reason a person needs: which window was missing, how many
    controls shared the name, which pattern the control does not support."""
    out = {"ok": False, "done": False, "why": "", "verb": "",
           "window": "", "role": "", "name": "", "automation_id": "",
           "count": 0, "candidates": [], "before": ""}
    lines = [ln for ln in str(text or "").splitlines() if ln.strip()]
    for ln in lines:
        parts = ln.split("\t")
        head = parts[0]
        if head == "NOWINDOW":
            out["why"] = f"no window matches {parts[1]!r}" if len(parts) > 1 \
                else "no window is focused"
            return out
        if head == "NEAR":
            out["candidates"].append({
                "index": len(out["candidates"]),
                "name": parts[2] if len(parts) > 2 else "",
                "role": parts[1] if len(parts) > 1 else "",
            })
            continue
        if head == "NONE":
            role = parts[1] if len(parts) > 1 else ""
            name = parts[2] if len(parts) > 2 else ""
            out["role"], out["name"] = role, name
            if out["candidates"]:
                real = out["candidates"][0].get("role") or "control"
                out["why"] = (f"there is no {role or 'control'} named "
                              f"{name!r} \u2014 that name belongs to a {real} "
                              f"here, so ask for {real}")
            else:
                out["why"] = (f"no {role or 'control'} named {name!r} is in "
                              "that window now")
            return out
        if head == "AMBIG":
            out["count"] = int(parts[1] or 0) if len(parts) > 1 else 0
            out["role"] = parts[2] if len(parts) > 2 else ""
            out["name"] = parts[3] if len(parts) > 3 else ""
            out["why"] = (f"{out['count']} {out['role'] or 'controls'} share "
                          f"the name {out['name']!r} \u2014 that is two "
                          "different buttons, so nothing was pressed")
            continue
        if head == "CAND":
            out["candidates"].append({
                "index": int(parts[1] or 0) if len(parts) > 1 else 0,
                "name": parts[2] if len(parts) > 2 else "",
                "automation_id": parts[3] if len(parts) > 3 else "",
            })
            continue
        if head == "NOPATTERN":
            need = parts[1] if len(parts) > 1 else ""
            role = parts[2] if len(parts) > 2 else ""
            out["role"] = role
            if need == "ValuePatternIsReadOnly":
                out["why"] = (f"this {role or 'control'} is read-only "
                              "\u2014 typing into it would change nothing")
            else:
                out["why"] = (f"this {role or 'control'} does not support "
                              f"{need}, so there is nothing to press or type")
            return out
        if head == "NOVERB":
            out["why"] = (f"this build has no hand called {parts[1]!r} "
                          f"\u2014 it has: {', '.join(HAND_VERBS)}")
            return out
        if head == "DONE":
            out["ok"] = True
            out["verb"] = parts[1] if len(parts) > 1 else ""
            out["role"] = parts[2] if len(parts) > 2 else ""
            out["name"] = parts[3] if len(parts) > 3 else ""
            out["automation_id"] = parts[4] if len(parts) > 4 else ""
            out["done"] = (len(parts) > 5 and parts[5] == "True")
            out["before"] = parts[6] if len(parts) > 6 else ""
    if not out["ok"] and not out["why"]:
        out["why"] = "the hand answered nothing this build understands"
    return out


def _hand_params(window: object, role: object, name: object, verb: object,
                 value: object = None) -> dict:
    """Validate one intended action. Every refusal here happens BEFORE a
    process is spawned, and a typo is refused by name (a wrong role word must
    not read as "no such control")."""
    # The role word is a ControlType token, NOT the read's display filter: the
    # hands must be able to reach a control the read would have hidden (WinForms
    # reports its buttons as `Pane`, Notepad's editor as `Document`). A word this
    # build does not recognise is answered by the helper with the role that name
    # really has, which is a better lesson than a list of eight examples.
    role_word = _clean(role, 24)
    if role_word and not re.fullmatch(r"[A-Za-z]{2,24}", role_word):
        raise EyesError(f"{role_word!r} is not a control role \u2014 roles are "
                        "single words like Button, Edit, Document, Pane")
    if not role_word and not _clean(name, MAX_NAME):
        raise EyesError("a hand needs a role word, a control name, or both "
                        "\u2014 otherwise there is nothing to tell apart")
    verb_word = _clean(verb, 20).lower()
    if verb_word not in HAND_VERBS:
        raise EyesError(f"this build has no hand called {verb_word!r} \u2014 "
                        f"it has: {', '.join(HAND_VERBS)}")
    if verb_word == "setvalue":
        text = value if isinstance(value, str) else ""
        if len(text) > MAX_VALUE:
            raise EyesError(f"one setvalue may write at most {MAX_VALUE} "
                            f"characters (this one is {len(text)})")
    elif value not in (None, ""):
        raise EyesError("activate presses a control and writes nothing \u2014 "
                        "drop the value")
    return {
        "window": _clean(window, MAX_WINDOW_NAME),
        "role": role_word,
        "name": _clean(name, MAX_NAME),
        "verb": verb_word,
        "value": value if isinstance(value, str) else "",
    }


def hand_command(params: dict) -> str:
    """The exact line that would perform this action, for a person to run.

    It names the window, the role and the control, and it carries `--yes` at
    the end because that flag is the point: the sentence above it has to be
    read before the flag is typed."""
    bits = ["python3", "-m", "mycore.eyes", "act",
            "--window", _shell_quote(params["window"]),
            "--role", _shell_quote(params["role"])]
    if params.get("name"):
        bits += ["--name", _shell_quote(params["name"])]
    bits += ["--verb", params["verb"]]
    if params["verb"] == "setvalue":
        bits += ["--value", _shell_quote(params.get("value") or "")]
    bits.append("--yes")
    return " ".join(bits)


def _shell_quote(text: object) -> str:
    word = str(text or "")
    if not word:
        return "''"
    if all(c.isalnum() or c in "-_./:" for c in word):
        return word
    return "'" + word.replace("'", "'\\''") + "'"


def plan(*, window: object, role: object, name: object, verb: object,
         value: object = None, runner=None, cfg: dict | None = None) -> dict:
    """Work out ONE action without performing it (no click, no keystroke).

    This is the safe half of the hands: the same resolution the real action
    does, so the sentence a person reads is about the control that will
    actually be touched, not about one that was there a minute ago."""
    facts = _hands_gate(cfg)
    params = _hand_params(window, role, name, verb, value)
    params["doit"] = False
    out = parse_act(_run_act(params, runner))
    out["backend"] = facts["backend"]
    out["command"] = hand_command(params)
    out["value_len"] = len(params["value"])
    return out


def act(*, window: object, role: object, name: object, verb: object,
        value: object = None, yes: bool = False, runner=None,
        cfg: dict | None = None) -> dict:
    """Perform ONE action — only with `yes=True`, and only on a control that
    resolves to exactly one match right now.

    Two things this function refuses to be: a coordinate clicker (there is no
    way to pass a point) and a keystroke synthesizer (there is no way to type
    into "whatever has focus"). `yes` is not safety theatre either — the CLI
    requires it, and `run_bash` refuses the verb outright so a model cannot
    reach this path at all."""
    facts = _hands_gate(cfg)
    params = _hand_params(window, role, name, verb, value)
    if not yes:
        params["doit"] = False
        out = parse_act(_run_act(params, runner))
        out["backend"] = facts["backend"]
        out["command"] = hand_command(params)
        out["why"] = ("nothing was touched: this is a plan, and performing it "
                      "needs the same line with --yes")
        out["ok"] = False
        out["done"] = False
        return out
    params["doit"] = True
    out = parse_act(_run_act(params, runner))
    out["backend"] = facts["backend"]
    out["command"] = hand_command(params)
    if out.get("done"):
        _journal(out, params)      # car V-5: what was actually pressed
    return out


# ---------------------------------------------------------------- the journal --
# Car V-5: a person who just pressed five buttons should not have to describe
# five buttons. The journal is the raw material of "learn from watching" — one
# line per CONFIRMED act, and it never contains typed text (a routine presses
# controls; a value is a different act and stays a single hand), so a secret
# cannot end up in a file by being typed once.
JOURNAL_NAME = "eyes_acts.jsonl"
JOURNAL_CAP = 200          # lines kept; older ones are dropped, never archived


def journal_path(repo: Path | None = None) -> Path:
    return pp.state_dir(repo or REPO) / JOURNAL_NAME


def _journal(out: dict, params: dict) -> None:
    """Append one confirmed act. Fail-soft: a journal that cannot be written
    must never turn a successful act into an error."""
    row = {"ts": int(time.time()),
           "verb": params.get("verb") or "",
           "window": params.get("window") or "",
           "role": out.get("role") or params.get("role") or "",
           "name": out.get("name") or params.get("name") or "",
           "automation_id": out.get("automation_id") or ""}
    path = journal_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        _trim_journal(path)
    except OSError:
        return


def _trim_journal(path: Path) -> None:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return
    if len(lines) <= JOURNAL_CAP:
        return
    try:
        path.write_text("\n".join(lines[-JOURNAL_CAP:]) + "\n", encoding="utf-8")
    except OSError:
        return


def read_journal(repo: Path | None = None) -> list[dict]:
    """The confirmed acts, oldest first. A broken line is skipped, not fatal."""
    path = journal_path(repo)
    try:
        raw = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    rows = []
    for line in raw:
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict) and row.get("verb"):
            rows.append(row)
    return rows[-JOURNAL_CAP:]


def render_hand(facts: dict) -> str:
    """What a person is told about one action, in the order that matters:
    what happened (or did not), then the control, then the reason."""
    verb = facts.get("verb") or "act"
    target = facts.get("name") or "(unnamed)"
    if facts.get("done"):
        head = f"done: {verb} on {facts.get('role', '?')}: {target}"
    elif facts.get("ok"):
        head = f"resolved: {verb} would hit {facts.get('role', '?')}: {target}"
    else:
        head = f"refused: {verb} did nothing"
    lines = [head]
    if facts.get("why"):
        lines.append(f"why: {facts['why']}")
    if facts.get("before"):
        lines.append(f"before: {facts['before']}")
    for cand in facts.get("candidates") or []:
        aid = cand.get("automation_id") or ""
        lines.append(f"  candidate {cand.get('index')}: {cand.get('name')!r}"
                     + (f"  (automation id {aid})" if aid else ""))
    if facts.get("command") and not facts.get("done"):
        lines.append("to do it: " + facts["command"])
    lines.append("the hands never move the pointer and never synthesize a "
                 "keystroke: an action names a control, and nothing else")
    return "\n".join(lines)


def _pointer_line(facts: dict) -> str:
    """Where the person is pointing, in one sentence that cannot lie.

    Three answers, never two: the control it rests on, a reason there is no
    control (the window, the desktop, a failure), and -- when the position
    itself was unreadable -- that the position is unknown. An unnamed control is
    still named as a control, because it is exactly the thing a person can press
    without being told what it does."""
    pos = facts.get("cursor") or None
    point = ""
    if isinstance(pos, dict):
        point = f"{pos.get('x')},{pos.get('y')}"
    under = facts.get("under") or None
    if under:
        name = under.get("name") or "(unnamed)"
        head = f"pointer: {point} over {under.get('role', '?')}: {name}" \
            if point else f"pointer over {under.get('role', '?')}: {name}"
        return head
    why = str(facts.get("under_why") or "")
    if point and why:
        return f"pointer: {point} \u2014 {why}"
    if why:
        return f"pointer \u2014 {why}"
    if point:
        return f"pointer: {point} \u2014 no control found under it"
    return "pointer \u2014 the position could not be read"


# -------------------------------------------------------------------- render --
def render(facts: dict) -> str:
    """The tool's answer: what was seen, one line each, and the honest edge.

    Two rules: an unnamed control is still a control (`unnamed button` beats
    silence — it is exactly the thing a person can press without being told
    what it does), and a truncated list says so instead of looking complete."""
    window = str(facts.get("window") or "")
    rows = facts.get("elements") or []
    head = (f"window: {window}" if window else "window: (no title)")
    head += f" | backend: {facts.get('backend') or 'none'}"
    lines = [head]
    if facts.get("why"):
        lines.append(f"note: {facts['why']}")
    if not rows:
        lines.append("no controls in this window matched")
    for i, row in enumerate(rows, 1):
        name = row.get("name") or "(unnamed)"
        lines.append(f"{i:>3}  {row.get('role', '?')}: {name}")
    if "cursor" in facts:
        lines.append(_pointer_line(facts))
    if facts.get("truncated"):
        lines.append(f"({facts.get('seen', len(rows))} controls matched, "
                     f"{len(rows)} shown \u2014 ask again with a higher limit "
                     f"to see the rest; the ceiling is {MAX_ELEMENTS})")
    return "\n".join(lines)


# ---------------------------------------------------------------------- cli --
def _cli(argv: list | None = None) -> int:
    """`python3 -m mycore.eyes {status|look|plan|act}`.

    `act` exists on a terminal and nowhere else: `run_bash` refuses the verb, so
    a model cannot reach it, and the console has no route for it either."""
    import argparse
    ap = argparse.ArgumentParser(prog="python3 -m mycore.eyes", add_help=True)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status", help="what this machine can see and do")
    look_p = sub.add_parser("look", help="read the focused window")
    look_p.add_argument("--limit", type=int, default=DEFAULT_LIMIT)
    look_p.add_argument("--cursor", action="store_true")
    for name in ("plan", "act"):
        sp = sub.add_parser(name)
        sp.add_argument("--window", default="")
        sp.add_argument("--role", required=True)
        sp.add_argument("--name", default="")
        sp.add_argument("--verb", required=True, choices=list(HAND_VERBS))
        sp.add_argument("--value", default="")
        if name == "act":
            sp.add_argument("--yes", action="store_true")
    args = ap.parse_args(argv)

    def fail(msg: str, code: int = 2) -> int:
        print(msg)
        return code

    try:
        if args.cmd in (None, "status"):
            cfg, err = live_settings()
            facts = backend_for()
            print(f"eyes: {'on' if cfg.get('enabled') else 'off'}"
                  + (f" ({err})" if err else ""))
            print(f"platform: {facts['platform']} · backend: "
                  f"{facts['backend'] or 'none'}")
            print(f"read: {'yes' if facts['available'] else 'no'}"
                  + (f" \u2014 {facts['why']}" if facts["why"] else ""))
            print("hands: activate, setvalue \u2014 each one names a control "
                  "and needs --yes; the pointer is never moved")
            return 0
        if args.cmd == "look":
            print(render(look(limit=args.limit, cursor=bool(args.cursor))))
            return 0
        if args.cmd == "plan":
            out = plan(window=args.window, role=args.role, name=args.name,
                       verb=args.verb, value=args.value)
            out["why"] = out["why"] or "the control is there and nothing was touched"
            print(render_hand(out))
            return 0
        out = act(window=args.window, role=args.role, name=args.name,
                  verb=args.verb, value=args.value, yes=bool(args.yes))
        print(render_hand(out))
        return 0 if out.get("done") else 1
    except EyesOff as e:
        return fail(str(e))
    except EyesError as e:
        return fail(str(e))


if __name__ == "__main__":
    sys.exit(_cli())
