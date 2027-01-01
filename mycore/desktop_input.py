"""mycore.desktop_input — local first-class desktop input (owner-requested 2026-12-27).

Adds the desktop primitives the earlier accessibility-only hands deliberately
left out: screen capture, pointer move/click/scroll, global keyboard input and
shortcuts (type/key), and process list/terminate. Every primitive is local,
bounded and fail-closed:

  * ships OFF: `computer_use.input_enabled` must be true AND `computer_use.enabled`
    must be true;
  * high-risk actions (pointer coordinates, global keyboard/type, process kill,
    sensitive text) are marked high_risk by `mycore.computer_use` and require a
    fresh owner-approved plan (single use, bound to the exact steps);
  * screenshots are written under `<state>/desktop/shots/` with a small
    retention ring (20 files); no content leaves the machine;
  * process kill refuses PID <= 4 and the current process;
  * Windows uses built-in PowerShell/.NET; macOS uses built-in screencapture,
    osascript/JXA and ps/kill; other platforms answer honestly unavailable.

English-only source (repo i18n policy).
"""
from __future__ import annotations

import base64
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402

MAX_COORD = 10000
MAX_TEXT = 500
MAX_DELTA = 1200
MAX_COMBO = 6
SHOT_KEEP = 20
TIMEOUT = 20

MODIFIERS = {
    "ctrl": "CTRL", "control": "CTRL", "shift": "SHIFT", "alt": "ALT",
    "option": "ALT", "opt": "ALT", "win": "WIN", "meta": "WIN",
    "cmd": "CMD", "command": "CMD", "super": "CMD",
}
KEYS = {
    "enter": "ENTER", "return": "ENTER", "tab": "TAB", "esc": "ESC",
    "escape": "ESC", "space": "SPACE", "backspace": "BACKSPACE",
    "delete": "DELETE", "del": "DELETE", "insert": "INSERT",
    "up": "UP", "down": "DOWN", "left": "LEFT", "right": "RIGHT",
    "home": "HOME", "end": "END", "pageup": "PAGEUP", "pagedown": "PAGEDOWN",
    "plus": "+", "minus": "-", "comma": ",", "period": ".",
    "slash": "/", "backslash": "\\", "semicolon": ";", "quote": "'",
}
for _i in range(1, 13):
    KEYS["f" + str(_i)] = "F" + str(_i)
VK = {
    "CTRL": 0x11, "SHIFT": 0x10, "ALT": 0x12, "WIN": 0x5B,
    "ENTER": 0x0D, "TAB": 0x09, "ESC": 0x1B, "SPACE": 0x20,
    "BACKSPACE": 0x08, "DELETE": 0x2E, "INSERT": 0x2D,
    "UP": 0x26, "DOWN": 0x28, "LEFT": 0x25, "RIGHT": 0x27,
    "HOME": 0x24, "END": 0x23, "PAGEUP": 0x21, "PAGEDOWN": 0x22,
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73, "F5": 0x74,
    "F6": 0x75, "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79,
    "F11": 0x7A, "F12": 0x7B,
}
MAC_MOD = {"CTRL": "control down", "SHIFT": "shift down",
           "ALT": "option down", "WIN": "command down", "CMD": "command down"}
MAC_CODE = {
    "ENTER": 36, "TAB": 48, "ESC": 53, "SPACE": 49, "BACKSPACE": 51,
    "DELETE": 117, "INSERT": 114, "UP": 126, "DOWN": 125, "LEFT": 123,
    "RIGHT": 124, "HOME": 115, "END": 119, "PAGEUP": 116, "PAGEDOWN": 121,
    "F1": 122, "F2": 120, "F3": 99, "F4": 118, "F5": 96, "F6": 97,
    "F7": 98, "F8": 100, "F9": 101, "F10": 109, "F11": 103, "F12": 111,
}


class InputError(Exception):
    """A refusal/failure shown verbatim."""


def _platform(sys_platform: str | None = None) -> str:
    plat = (sys_platform or sys.platform).lower()
    if plat.startswith("win"):
        return "windows"
    if plat.startswith("darwin"):
        return "macos"
    return plat or "unknown"


def mac_permissions() -> dict:
    """Preflight macOS TCC permissions (None = could not be measured)."""
    out = {"screen_recording": None, "accessibility": None}
    if not sys.platform.lower().startswith("darwin"):
        return out
    try:
        import ctypes
        cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
        cg.CGPreflightScreenCaptureAccess.restype = ctypes.c_bool
        out["screen_recording"] = bool(cg.CGPreflightScreenCaptureAccess())
    except Exception:  # noqa: BLE001
        pass
    try:
        import ctypes
        ax = ctypes.CDLL("/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices")
        ax.AXIsProcessTrusted.restype = ctypes.c_bool
        out["accessibility"] = bool(ax.AXIsProcessTrusted())
    except Exception:  # noqa: BLE001
        pass
    return out


def capability(sys_platform: str | None = None, which=shutil.which) -> dict:
    plat = _platform(sys_platform)
    if plat == "windows":
        ok = bool(which("powershell.exe") or which("powershell"))
        return {"platform": "windows", "backend": "win32-input", "available": ok,
                "takeover": True,
                "why": "" if ok else "PowerShell was not found"}
    if plat == "macos":
        ok = bool(which("osascript")) and bool(which("screencapture"))
        out = {"platform": "macos", "backend": "macos-quartz", "available": ok,
               "takeover": True,
               "why": "" if ok else "osascript/screencapture was not found",
               "permissions": mac_permissions()}
        return out
    return {"platform": plat, "backend": "", "available": False,
            "why": "desktop input is implemented for Windows and macOS only"}


def _coords(obj: dict) -> tuple[int, int]:
    x, y = obj.get("x"), obj.get("y")
    if isinstance(x, bool) or isinstance(y, bool) \
            or not isinstance(x, int) or not isinstance(y, int):
        raise InputError("x and y must be integers")
    if not (0 <= x <= MAX_COORD and 0 <= y <= MAX_COORD):
        raise InputError(f"x and y must be within 0..{MAX_COORD}")
    return x, y


def parse_combo(combo: object) -> tuple[list[str], str]:
    """'ctrl+shift+s' -> (['CTRL','SHIFT'], 'S'). Validated, closed grammar."""
    if not isinstance(combo, str) or not combo.strip():
        raise InputError("combo must be a non-empty string like CTRL+S")
    parts = [p.strip() for p in combo.split("+") if p.strip()]
    if not parts or len(parts) > MAX_COMBO:
        raise InputError(f"combo must have 1..{MAX_COMBO} parts")
    mods: list[str] = []
    for raw in parts[:-1]:
        m = MODIFIERS.get(raw.lower())
        if not m:
            raise InputError(f"unknown modifier: {raw[:20]}")
        if m not in mods:
            mods.append(m)
    key_raw = parts[-1]
    low = key_raw.lower()
    if low in KEYS:
        key = KEYS[low]
    elif len(key_raw) == 1 and key_raw.isalnum():
        key = key_raw.upper()
    else:
        raise InputError(f"unknown key: {key_raw[:20]}")
    if key in ("CTRL", "SHIFT", "ALT", "WIN", "CMD"):
        raise InputError("a modifier cannot be the only key")
    return mods, key


def _check_text(text: object) -> str:
    if not isinstance(text, str) or not text:
        raise InputError("text must be a non-empty string")
    if len(text) > MAX_TEXT:
        raise InputError(f"text may be at most {MAX_TEXT} characters")
    return text


def _check_pid(pid: object) -> int:
    if isinstance(pid, bool) or not isinstance(pid, int):
        raise InputError("pid must be an integer")
    if pid <= 4:
        raise InputError("refusing to signal PID 4 or lower")
    if pid == os.getpid():
        raise InputError("refusing to signal this process")
    if pid > 4_194_304:
        raise InputError("pid is out of range")
    return pid


def _run(argv: list[str], env: dict | None = None, runner=None,
         timeout: float = TIMEOUT):
    if runner is None:
        try:
            proc = subprocess.run(argv, capture_output=True, text=True,
                                  encoding="utf-8", errors="replace",
                                  timeout=timeout, env=env)
            return (int(proc.returncode or 0), proc.stdout or "",
                    proc.stderr or "")
        except subprocess.TimeoutExpired:
            return 124, "", "timeout"
        except OSError as e:
            return 127, "", type(e).__name__
    try:
        try:
            out = runner(argv, env)
        except TypeError:
            out = runner(argv)
    except subprocess.TimeoutExpired:
        return 124, "", "timeout"
    if isinstance(out, tuple):
        parts = tuple(out) + ("", "", "")
        return int(parts[0] or 0), str(parts[1] or ""), str(parts[2] or "")
    return (int(getattr(out, "returncode", 0) or 0),
            str(getattr(out, "stdout", "") or ""),
            str(getattr(out, "stderr", "") or ""))


def _ps(argv, env, runner=None):
    exe = shutil.which("powershell.exe") or shutil.which("powershell")
    if not exe and runner is None:
        raise InputError("PowerShell was not found")
    return _run([exe or "powershell", "-NoProfile", "-NonInteractive",
                 "-EncodedCommand", argv], env=env, runner=runner)


def _encoded(script: str) -> str:
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


PS_SHOT = r"""
$ProgressPreference='SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms,System.Drawing
if (-not ('DinCap' -as [type])) {
Add-Type @"
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Runtime.InteropServices;
public class DinCap {
  public delegate bool EnumProc(IntPtr hWnd, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool EnumWindows(EnumProc cb, IntPtr lParam);
  [DllImport("user32.dll")] public static extern bool IsWindowVisible(IntPtr hWnd);
  [DllImport("user32.dll")] public static extern uint GetWindowThreadProcessId(IntPtr hWnd, out uint pid);
  [DllImport("user32.dll")] public static extern bool SetWindowDisplayAffinity(IntPtr hWnd, uint affinity);
  public static IntPtr[] Protect() {
    var pids = new HashSet<uint>();
    try {
      foreach (var p in Process.GetProcesses()) {
        try {
          string n = p.ProcessName;
          if (n.StartsWith("AiDog", StringComparison.OrdinalIgnoreCase)) pids.Add((uint)p.Id);
        } catch {}
      }
    } catch {}
    var hits = new List<IntPtr>();
    if (pids.Count == 0) return hits.ToArray();
    EnumWindows((h, l) => {
      if (!IsWindowVisible(h)) return true;
      uint pid; GetWindowThreadProcessId(h, out pid);
      if (pids.Contains(pid)) {
        if (SetWindowDisplayAffinity(h, 0x11)) hits.Add(h);
      }
      return true;
    }, IntPtr.Zero);
    return hits.ToArray();
  }
  public static void Restore(IntPtr[] hits) {
    foreach (var h in hits) {
      try { SetWindowDisplayAffinity(h, 0); } catch {}
    }
  }
}
"@
}
$hits=@()
try {
  $hits=[DinCap]::Protect()
  $b=[System.Windows.Forms.SystemInformation]::VirtualScreen
  $bmp=New-Object System.Drawing.Bitmap $b.Width,$b.Height
  $g=[System.Drawing.Graphics]::FromImage($bmp)
  $g.CopyFromScreen($b.Left,$b.Top,0,0,$b.Size)
  $bmp.Save($env:AIDOG_DIN_PATH,[System.Drawing.Imaging.ImageFormat]::Png)
  $g.Dispose(); $bmp.Dispose()
  Write-Output ("DONE`t{0}`t{1}" -f $b.Width,$b.Height)
} finally {
  if ($hits -ne $null -and $hits.Length -gt 0) { [DinCap]::Restore($hits) }
}
"""

PS_MOUSE = r"""
$ProgressPreference='SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms
if (-not ('Din' -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Din {
  [DllImport("user32.dll")] public static extern bool SetCursorPos(int x,int y);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f,uint dx,uint dy,int data,UIntPtr extra);
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk,byte scan,uint flags,UIntPtr extra);
}
"@
}
function Ev($k){ $v=[Environment]::GetEnvironmentVariable($k); if($v -eq $null){''}else{[string]$v} }
$x=[int](Ev 'AIDOG_DIN_X'); $y=[int](Ev 'AIDOG_DIN_Y')
$act=Ev 'AIDOG_DIN_ACTION'; $delta=[int](Ev 'AIDOG_DIN_DELTA')
$hasXY=((Ev 'AIDOG_DIN_HASXY') -eq '1')
if ($hasXY) { [void][Din]::SetCursorPos($x,$y); Start-Sleep -Milliseconds 40 }
if ($act -eq 'move') { Write-Output 'DONE' }
elseif ($act -eq 'click' -or $act -eq 'double_click' -or $act -eq 'right_click' -or $act -eq 'middle_click') {
  $f = 2; $fu = 4
  if ($act -eq 'right_click') { $f=8; $fu=16 }
  elseif ($act -eq 'middle_click') { $f=32; $fu=64 }
  $times = 2; if ($act -eq 'click' -or $act -eq 'right_click' -or $act -eq 'middle_click') { $times = 1 }
  for ($i=0; $i -lt $times; $i++) {
    [Din]::mouse_event($f,0,0,0,[UIntPtr]::Zero)
    Start-Sleep -Milliseconds 40
    [Din]::mouse_event($fu,0,0,0,[UIntPtr]::Zero)
    if ($i+1 -lt $times) { Start-Sleep -Milliseconds 80 }
  }
  Write-Output 'DONE'
} elseif ($act -eq 'scroll') {
  [Din]::mouse_event(0x0800,0,0,$delta,[UIntPtr]::Zero)
  Write-Output 'DONE'
} else { Write-Output ('ERR`tunknown_mouse_action'); exit 0 }
"""

PS_KEY = r"""
$ProgressPreference='SilentlyContinue'
Add-Type -AssemblyName System.Windows.Forms
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Kin {
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk,byte scan,uint flags,UIntPtr extra);
}
"@
function Ev($k){ $v=[Environment]::GetEnvironmentVariable($k); if($v -eq $null){''}else{[string]$v} }
$kind=Ev 'AIDOG_DIN_KIND'
if ($kind -eq 'combo') {
  $codes=(Ev 'AIDOG_DIN_CODES').Split(',')
  foreach ($c in $codes) { if($c){ [Kin]::keybd_event([byte][int]$c,0,0,[UIntPtr]::Zero); Start-Sleep -Milliseconds 20 } }
  [array]::Reverse($codes)
  foreach ($c in $codes) { if($c){ [Kin]::keybd_event([byte][int]$c,0,2,[UIntPtr]::Zero); Start-Sleep -Milliseconds 15 } }
  Write-Output 'DONE'
} elseif ($kind -eq 'text') {
  $t=Ev 'AIDOG_DIN_TEXT'
  $t=$t.Replace('{','{{}').Replace('}','{}}').Replace('+','{+}').Replace('^','{^}').Replace('%','{%}').Replace('~','{~}').Replace('(','{(}').Replace(')','{)}').Replace('[','{[').Replace(']','{]}')
  $t=$t.Replace("`r`n",'{ENTER}').Replace("`n",'{ENTER}').Replace("`r",'{ENTER}').Replace("`t",'{TAB}')
  [System.Windows.Forms.SendKeys]::SendWait($t)
  Write-Output 'DONE'
} else { Write-Output ('ERR`tunknown_key_kind'); }
"""

MAC_SHOT = "screencapture -x {path}"

MAC_MOUSE_JS = r'''
ObjC.import('Cocoa'); ObjC.import('CoreGraphics');
function run(argv){
  var act=argv[0]||'', x=Number(argv[1]||0), y=Number(argv[2]||0), delta=Number(argv[3]||0);
  try {
    var pt=$.CGPointMake(x,y);
    if (act==='move') {
      $.CGWarpMouseCursorPosition(pt);
    } else if (act==='scroll') {
      var ev=$.CGEventCreateScrollWheelEvent(null,$.kCGScrollEventUnitLine,1,Math.round(delta/120));
      $.CGEventPost($.kCGHIDEventTap,ev);
    } else if (act==='click'||act==='double_click'||act==='right_click'||act==='middle_click') {
      var right=act==='right_click', mid=act==='middle_click';
      var down=right?$.kCGEventRightMouseDown:(mid?$.kCGEventOtherMouseDown:$.kCGEventLeftMouseDown);
      var up=right?$.kCGEventRightMouseUp:(mid?$.kCGEventOtherMouseUp:$.kCGEventLeftMouseUp);
      var n=act==='double_click'?2:1;
      $.CGWarpMouseCursorPosition(pt);
      for(var i=0;i<n;i++){
        var e1=$.CGEventCreateMouseEvent(null,down,pt,mid?$.kCGMouseButtonCenter:$.kCGMouseButtonLeft);
        var e2=$.CGEventCreateMouseEvent(null,up,pt,mid?$.kCGMouseButtonCenter:$.kCGMouseButtonLeft);
        $.CGEventPost($.kCGHIDEventTap,e1);
        delay(0.04);
        $.CGEventPost($.kCGHIDEventTap,e2);
        if(i+1<n) delay(0.08);
      }
    } else { return 'ERR\tunknown_mouse_action'; }
    return 'DONE';
  } catch(e){ return 'ERR\t'+String(e).slice(0,120); }
}
'''

MAC_KEY_JS = r'''
function run(argv){
  var kind=argv[0]||'', text=argv[1]||'', mods=argv[2]||'', code=argv[3]||'';
  var se=Application('System Events');
  try {
    if (kind==='text') { se.keystroke(text); return 'DONE'; }
    var using=[];
    if (mods) using=mods.split(',').filter(function(m){return m.length>0;});
    if (code) { se.keyCode(Number(code), using?{using:using}:{}); }
    else if (text) { se.keystroke(text, using?{using:using}:{}); }
    else { return 'ERR\tmissing_key'; }
    return 'DONE';
  } catch(e){ return 'ERR\t'+String(e).slice(0,120); }
}
'''

PS_LIST = r"""
$ProgressPreference='SilentlyContinue'
Get-Process | Sort-Object Id | ForEach-Object {
  $t=''
  try { $t=[string]$_.MainWindowTitle } catch {}
  $t=$t -replace "[`r`n`t]",' '
  Write-Output ("{0}`t{1}`t{2}" -f $_.Id,$_.ProcessName,$t)
}
"""

PS_KILL = r"""
$ProgressPreference='SilentlyContinue'
function Ev($k){ $v=[Environment]::GetEnvironmentVariable($k); if($v -eq $null){''}else{[string]$v} }
$pidTarget=[int](Ev 'AIDOG_DIN_PID')
$p=Get-Process -Id $pidTarget -ErrorAction SilentlyContinue
if ($p -eq $null) { Write-Output 'ERR`tprocess_not_found'; exit 0 }
Stop-Process -Id $pidTarget -Force -ErrorAction Stop
Write-Output ('DONE`t' + $pidTarget)
"""


def _shots_dir() -> Path:
    d = pp.state_dir(REPO) / "desktop" / "shots"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _shot_files() -> list[Path]:
    files: list[Path] = []
    for pat in ("shot-*.png", "shot-*.jpg"):
        try:
            files.extend(_shots_dir().glob(pat))
        except OSError:
            pass
    return files


def _prune_shots(keep: int = SHOT_KEEP) -> None:
    try:
        files = sorted(_shot_files(), key=lambda p: p.stat().st_mtime)
        for old in files[:-max(1, keep)]:
            try:
                old.unlink()
            except OSError:
                pass
    except OSError:
        pass


def screenshot(path: str | Path | None = None, *, sys_platform: str | None = None,
               runner=None, which=shutil.which) -> dict:
    """Capture through the configured backend (built-in by default)."""
    from . import desk_backend
    return desk_backend.capture(path=path, sys_platform=sys_platform,
                                runner=runner, which=which)


def _screenshot_builtin(path: str | Path | None = None, *,
                        sys_platform: str | None = None,
                        runner=None, which=shutil.which) -> dict:
    plat = _platform(sys_platform)
    cap = capability(sys_platform, which)
    if not cap["available"]:
        raise InputError(cap["why"] or "desktop screenshot unavailable")
    if path is None:
        name = f"shot-{time.strftime('%Y%m%d-%H%M%S')}-{os.getpid()}-{int(time.time()*1000)%1000}.png"
        path = _shots_dir() / name
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    if plat == "windows":
        script = _encoded(PS_SHOT)
        rc, out, err = _ps(script, {**_env(), "AIDOG_DIN_PATH": str(p)},
                           runner=runner)
        if rc != 0 or "DONE" not in out:
            raise InputError("screen capture failed: "
                             + ((err or out or "no output").strip().splitlines()[-1:] or [""])[0][:120])
        dims = ""
        for ln in out.splitlines():
            if ln.startswith("DONE\t"):
                parts = ln.split("\t")
                dims = "x".join(parts[1:3])
        result = {"ok": True, "path": str(p), "width": None, "height": None}
        if "x" in dims:
            try:
                w, h = dims.split("x")[:2]
                result["width"], result["height"] = int(w), int(h)
            except ValueError:
                pass
    else:
        rc, out, err = _run(["screencapture", "-x", str(p)],
                            env=_env(), runner=runner)
        if rc != 0:
            detail = (err or out or f"exit {rc}").strip()
            if "could not create image from display" in detail.lower():
                raise InputError(
                    "screen recording permission is not granted to this "
                    "process (System Settings > Privacy & Security > "
                    "Screen Recording; enable AiDog or its terminal/Python "
                    "and restart AiDog)")
            raise InputError("screencapture failed: " + detail[:160])
        result = {"ok": True, "path": str(p), "width": None, "height": None}
    if not p.is_file() or p.stat().st_size <= 0:
        # A runner in tests may have answered DONE without writing a file; the
        # production path always requires bytes on disk.
        if runner is None:
            raise InputError("screen capture produced no file")
    result["bytes"] = p.stat().st_size if p.is_file() else 0
    _prune_shots()
    return result


def _env() -> dict:
    return dict(os.environ)


def mouse(action: str, x: int | None = None, y: int | None = None,
          *, delta: int = 0, sys_platform: str | None = None,
          runner=None, which=shutil.which) -> dict:
    act = str(action or "").strip().lower()
    if act not in ("move", "click", "double_click", "right_click",
                   "middle_click", "scroll"):
        raise InputError("mouse action must be move|click|double_click|"
                         "right_click|middle_click|scroll")
    plat = _platform(sys_platform)
    cap = capability(sys_platform, which)
    if not cap["available"]:
        raise InputError(cap["why"] or "desktop mouse unavailable")
    has_xy = x is not None or y is not None
    if has_xy:
        x, y = _coords({"x": x, "y": y})
    elif act != "scroll":
        raise InputError("x and y are required for this mouse action")
    if act == "scroll":
        if isinstance(delta, bool) or not isinstance(delta, int) \
                or not -MAX_DELTA <= delta <= MAX_DELTA:
            raise InputError(f"delta must be an integer -{MAX_DELTA}..{MAX_DELTA}")
    env = {**_env(), "AIDOG_DIN_ACTION": act, "AIDOG_DIN_X": str(x or 0),
           "AIDOG_DIN_Y": str(y or 0), "AIDOG_DIN_DELTA": str(delta),
           "AIDOG_DIN_HASXY": "1" if has_xy else "0"}
    if plat == "windows":
        rc, out, err = _ps(_encoded(PS_MOUSE), env, runner=runner)
    else:
        argv = ["osascript", "-l", "JavaScript", "-e", MAC_MOUSE_JS,
                act, str(x or 0), str(y or 0), str(delta)]
        rc, out, err = _run(argv, env=env, runner=runner)
    if rc != 0 or "DONE" not in out:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
        raise InputError("mouse action failed: " + msg[0][:120])
    return {"ok": True, "done": True, "action": act}


def keyboard(kind: str, *, text: str | None = None, combo: str | None = None,
             sys_platform: str | None = None, runner=None,
             which=shutil.which) -> dict:
    k = str(kind or "").strip().lower()
    if k not in ("type", "key"):
        raise InputError("keyboard kind must be type|key")
    plat = _platform(sys_platform)
    cap = capability(sys_platform, which)
    if not cap["available"]:
        raise InputError(cap["why"] or "desktop keyboard unavailable")
    env = _env()
    if k == "type":
        payload = _check_text(text)
        if plat == "windows":
            # Clipboard paste avoids the active IME/SendKeys swallowing
            # spaces or converting Latin letters (observed on Chinese
            # Windows: Latin spaces were eaten and letters turned into CJK).
            clipboard_write(payload, sys_platform=plat, runner=runner,
                            which=which)
            codes = [VK["CTRL"], ord("V")]
            rc, out, err = _ps(_encoded(PS_KEY), {
                **env, "AIDOG_DIN_KIND": "combo",
                "AIDOG_DIN_CODES": ",".join(str(c) for c in codes)},
                runner=runner)
        else:
            argv = ["osascript", "-l", "JavaScript", "-e", MAC_KEY_JS,
                    "text", payload, "", ""]
            rc, out, err = _run(argv, env=env, runner=runner)
    else:
        mods, key = parse_combo(combo)
        if plat == "windows":
            codes = [VK[m] for m in mods]
            if key in VK:
                codes.append(VK[key])
            elif len(key) == 1 and key.isalnum():
                codes.append(ord(key))
            else:
                raise InputError(f"key has no virtual key code: {key}")
            rc, out, err = _ps(_encoded(PS_KEY), {
                **env, "AIDOG_DIN_KIND": "combo",
                "AIDOG_DIN_CODES": ",".join(str(c) for c in codes)},
                runner=runner)
        else:
            mac_mods = [MAC_MOD[m] for m in mods]
            if key in MAC_CODE:
                argv = ["osascript", "-l", "JavaScript", "-e", MAC_KEY_JS,
                        "key", "", ",".join(mac_mods), str(MAC_CODE[key])]
            elif len(key) == 1 and key.lower() in "abcdefghijklmnopqrstuvwxyz0123456789":
                argv = ["osascript", "-l", "JavaScript", "-e", MAC_KEY_JS,
                        "key", key.lower(), ",".join(mac_mods), ""]
            elif len(key) == 1 and key in "+-.,/;'\\":
                argv = ["osascript", "-l", "JavaScript", "-e", MAC_KEY_JS,
                        "key", key, ",".join(mac_mods), ""]
            else:
                raise InputError(f"key has no macOS code: {key}")
            rc, out, err = _run(argv, env=env, runner=runner)
    if rc != 0 or "DONE" not in out:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
        raise InputError("keyboard action failed: " + msg[0][:120])
    return {"ok": True, "done": True, "kind": k}


def parse_process_lines(text: object, limit: int = 100) -> list[dict]:
    rows: list[dict] = []
    for line in str(text or "").splitlines():
        parts = line.strip("\r\n").split("\t")
        if len(parts) < 2:
            continue
        pid_s = parts[0].strip()
        if not pid_s.isdigit():
            continue
        title = parts[2].strip()[:120] if len(parts) > 2 else ""
        name = parts[1].strip()[:80]
        rows.append({"pid": int(pid_s), "name": name, "title": title})
        if len(rows) >= max(1, int(limit)):
            break
    return rows


def processes(action: object = "list", *, pid: object = None,
              limit: int = 100, sys_platform: str | None = None,
              runner=None, which=shutil.which) -> dict:
    act = str(action or "").strip().lower()
    if act not in ("list", "kill"):
        raise InputError("process action must be list|kill")
    plat = _platform(sys_platform)
    cap = capability(sys_platform, which)
    if not cap["available"]:
        raise InputError(cap["why"] or "desktop process control unavailable")
    if act == "kill":
        target = _check_pid(pid)
        if plat == "windows":
            rc, out, err = _ps(_encoded(PS_KILL),
                               {**_env(), "AIDOG_DIN_PID": str(target)},
                               runner=runner)
        else:
            rc, out, err = _run(["kill", "-TERM", str(target)],
                                env=_env(), runner=runner)
        if rc != 0 or (plat == "windows" and "DONE" not in out):
            msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
            raise InputError("process kill failed: " + msg[0][:120])
        return {"ok": True, "done": True, "pid": target}
    cap_n = max(1, min(200, int(limit or 100)))
    if plat == "windows":
        rc, out, err = _ps(_encoded(PS_LIST), _env(), runner=runner)
    else:
        rc, out, err = _run(["ps", "-axo", "pid=,comm="], env=_env(),
                            runner=runner)
    if rc != 0:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
        raise InputError("process list failed: " + msg[0][:120])
    if plat == "macos":
        # ps lines are "pid command path" (spaces, no tab): normalize.
        norm = []
        for line in out.splitlines():
            m = re.match(r"^\s*(\d+)\s+(.*)$", line)
            if m:
                norm.append(f"{m.group(1)}\t{m.group(2).split('/')[-1]}")
        out = "\n".join(norm)
    rows = parse_process_lines(out, cap_n)
    return {"ok": True, "processes": rows, "count": len(rows)}


# ------------------------------------------------ screenshot list / OCR ----
def shots_dir() -> Path:
    return _shots_dir()


def list_shots(limit: int = 12) -> list[dict]:
    """Recent screenshots (newest first): name, bytes, ts only (no path)."""
    try:
        files = sorted(_shot_files(),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        return []
    out = []
    for p in files[:max(1, min(int(limit or 12), SHOT_KEEP))]:
        try:
            st = p.stat()
            out.append({"name": p.name, "bytes": st.st_size,
                        "ts": round(st.st_mtime, 3)})
        except OSError:
            continue
    return out


def latest_shot() -> Path | None:
    shots = list_shots(1)
    if not shots:
        return None
    p = _shots_dir() / shots[0]["name"]
    return p if p.is_file() else None


def resolve_shot(name: object) -> Path:
    """Validate a screenshot name (no paths) and return its file under shots/."""
    text = str(name or "").strip()
    if not re.fullmatch(r"shot-[A-Za-z0-9._-]{1,80}\.(?:png|jpg)", text):
        raise InputError("invalid screenshot name")
    p = (_shots_dir() / text).resolve()
    if _shots_dir().resolve() not in p.parents or not p.is_file():
        raise InputError("screenshot not found")
    return p


def ocr(path: str | Path | None = None, *, lang: str = "eng",
        runner=None, which=shutil.which, max_chars: int = 4000) -> dict:
    """Optional local OCR with tesseract (if installed). Honest refusal else."""
    if not re.fullmatch(r"[A-Za-z0-9_+.-]{1,40}", str(lang or "")):
        raise InputError("lang must look like eng or eng+chi_sim")
    if path is None:
        p = latest_shot()
        if p is None:
            raise InputError("no screenshot yet")
    else:
        p = Path(path)
        try:
            p = resolve_shot(p.name) if p.parent.name != "shots" else p
        except InputError:
            if not p.is_file():
                raise InputError("screenshot not found") from None
    if not p.is_file():
        raise InputError("screenshot not found")
    exe = (os.environ.get("AIDOG_TESSERACT") or "").strip() or which("tesseract")
    if not exe:
        raise InputError("OCR engine missing: install tesseract locally "
                         "(no download was attempted)")
    rc, out, err = _run([exe, str(p), "stdout", "-l", str(lang)],
                        env=_env(), runner=runner, timeout=30)
    if rc != 0:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
        raise InputError("OCR failed: " + msg[0][:120])
    text = " ".join(str(out or "").split())
    cap = max(100, min(4000, int(max_chars or 4000)))
    return {"ok": True, "text": text[:cap], "chars": len(text),
            "truncated": len(text) > cap, "engine": "tesseract"}


def _monitor_capability(sys_platform: str | None = None,
                        which=shutil.which) -> dict:
    plat = _platform(sys_platform)
    if plat == "windows":
        return {"platform": "windows", "available": bool(
            which("powershell.exe") or which("powershell")),
            "backend": "sapi", "why": ""}
    if plat == "macos":
        return {"platform": "macos", "available": bool(which("say")),
                "backend": "say", "why": "" if which("say")
                else "say was not found"}
    return {"platform": plat, "available": False, "backend": "",
            "why": "monitor narration is Windows/macOS only"}


def monitor_narrate(text: object, out: str | Path, *,
                    sys_platform: str | None = None,
                    runner=None, which=shutil.which) -> dict:
    """Synthesize a spoken clip to a WAV file (Windows SAPI / macOS say)."""
    body = str(text or "").strip()
    if not body or len(body) > 3000:
        raise InputError("narration text must be 1..3000 characters")
    plat = _platform(sys_platform)
    cap = _monitor_capability(sys_platform, which=which)
    if not cap["available"]:
        raise InputError(cap["why"] or "speech engine unavailable")
    dest = Path(out)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if plat == "windows":
        ps = r"""
$ProgressPreference='SilentlyContinue'
Add-Type -AssemblyName System.Speech
$s=New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.SetOutputToWaveFile($env:AIDOG_DIN_PATH)
$s.Speak($env:AIDOG_DIN_TEXT)
$s.Dispose()
Write-Output 'DONE'
"""
        rc, o, e = _ps(_encoded(ps), {
            **_env(), "AIDOG_DIN_PATH": str(dest),
            "AIDOG_DIN_TEXT": body}, runner=runner)
        if rc != 0 or "DONE" not in o:
            msg = (e or o or f"exit {rc}").strip().splitlines()[-1:] or [""]
            raise InputError("narration failed: " + msg[0][:120])
    else:
        tmp = dest.with_suffix(".txt")
        tmp.write_text(body, encoding="utf-8")
        try:
            rc, o, e = _run([which("say") or "say", "-o", str(dest),
                             "--file-format=WAVE",
                             "--data-format=LEI16@22050", "-f", str(tmp)],
                            env=_env(), runner=runner, timeout=40)
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        if rc != 0:
            raise InputError("narration failed: " + (e or o or str(rc))[:120])
    if not dest.is_file() or dest.stat().st_size <= 0:
        if runner is None:
            raise InputError("narration produced no audio")
    return {"ok": True, "path": str(dest),
            "bytes": dest.stat().st_size if dest.is_file() else 0}


def narrate_capability(sys_platform: str | None = None, *,
                       which=shutil.which) -> dict:
    """Public capability report for host speaker alerts."""
    return _monitor_capability(sys_platform, which=which)


def play_audio(path: str | Path, *, sys_platform: str | None = None,
               runner=None, which=shutil.which) -> dict:
    """Play a local audio file through this computer's speakers."""
    src = Path(path)
    if not src.is_file():
        raise InputError("audio file not found")
    plat = _platform(sys_platform)
    if plat == "windows":
        ps = r"""
$ProgressPreference='SilentlyContinue'
$sp=New-Object Media.SoundPlayer $env:AIDOG_DIN_PATH
$sp.PlaySync()
Write-Output 'DONE'
"""
        rc, o, e = _ps(_encoded(ps), {**_env(),
                                      "AIDOG_DIN_PATH": str(src)},
                       runner=runner)
        if rc != 0 or "DONE" not in o:
            msg = (e or o or f"exit {rc}").strip().splitlines()[-1:] or [""]
            raise InputError("audio playback failed: " + msg[0][:120])
        return {"ok": True, "bytes": src.stat().st_size, "engine": "windows"}
    if plat == "macos":
        exe = which("afplay")
        if not exe:
            raise InputError("audio playback unavailable: afplay was not found")
        rc, o, e = _run([exe, str(src)], env=_env(), runner=runner, timeout=120)
        if rc != 0:
            msg = (e or o or f"exit {rc}").strip().splitlines()[-1:] or [""]
            raise InputError("audio playback failed: " + msg[0][:120])
        return {"ok": True, "bytes": src.stat().st_size, "engine": "afplay"}
    for name in ("paplay", "aplay"):
        exe = which(name)
        if exe:
            rc, o, e = _run([exe, str(src)], env=_env(), runner=runner,
                            timeout=120)
            if rc == 0:
                return {"ok": True, "bytes": src.stat().st_size,
                        "engine": name}
            msg = (e or o or f"exit {rc}").strip().splitlines()[-1:] or [""]
            raise InputError("audio playback failed: " + msg[0][:120])
    raise InputError("audio playback unavailable: no player was found")


_SPEAK_LOCK = None


def _speak_lock():
    global _SPEAK_LOCK
    if _SPEAK_LOCK is None:
        import threading
        _SPEAK_LOCK = threading.Lock()
    return _SPEAK_LOCK


def speak(text: object, out: str | Path | None = None, *,
          sys_platform: str | None = None, runner=None,
          which=shutil.which) -> dict:
    """Synthesize and play one short host sentence (bounded, single flight)."""
    body = " ".join(str(text or "").split())
    if not body:
        raise InputError("nothing to speak")
    if len(body) > 600:
        body = body[:600]
    lock = _speak_lock()
    if not lock.acquire(blocking=False):
        raise InputError("speech is already playing")
    try:
        dest = Path(out) if out is not None else (
            pp.state_dir(REPO) / "desktop" / "alerts" / "alert.wav")
        made = monitor_narrate(body, dest, sys_platform=sys_platform,
                               runner=runner, which=which)
        played = play_audio(dest, sys_platform=sys_platform, runner=runner,
                            which=which)
        return {"ok": True, "path": made["path"], "bytes": made["bytes"],
                "played": bool(played.get("ok")), "engine": played.get("engine")}
    finally:
        lock.release()


PS_RELEASE = r"""
$ProgressPreference='SilentlyContinue'
if (-not ('Rel' -as [type])) {
Add-Type @"
using System;
using System.Runtime.InteropServices;
public class Rel {
  [DllImport("user32.dll")] public static extern void keybd_event(byte vk,byte scan,uint flags,UIntPtr extra);
  [DllImport("user32.dll")] public static extern void mouse_event(uint f,uint dx,uint dy,int data,UIntPtr extra);
}
"@
}
foreach($vk in @(0x10,0x11,0x12,0x5B,0x5C,0xA0,0xA1,0xA2,0xA3,0xA4,0xA5)){
  try { [Rel]::keybd_event([byte]$vk,0,2,[UIntPtr]::Zero) } catch {}
}
foreach($fu in @(0x0004,0x0010,0x0020)){
  try { [Rel]::mouse_event([uint32]$fu,0,0,0,[UIntPtr]::Zero) } catch {}
}
Write-Output 'RELEASED'
"""


def input_marker(sys_platform: str | None = None) -> float | None:
    """Last physical/synthetic input time (epoch seconds), or None when this
    platform cannot report it. A later marker means new input arrived; callers
    compare against the marker taken right after their OWN synthetic action,
    so a human move/press between automated steps is detected as takeover."""
    plat = _platform(sys_platform)
    if plat == "windows":
        try:
            import ctypes
            from ctypes import wintypes

            class _LII(ctypes.Structure):
                _fields_ = [("cbSize", wintypes.UINT),
                            ("dwTime", wintypes.DWORD)]

            li = _LII()
            li.cbSize = ctypes.sizeof(_LII)
            if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
                return None
            tick = ctypes.windll.kernel32.GetTickCount()
            age_ms = (int(tick) - int(li.dwTime)) & 0xFFFFFFFF
            return time.time() - (age_ms / 1000.0)
        except Exception:  # noqa: BLE001
            return None
    if plat == "macos":
        try:
            import ctypes
            cg = ctypes.CDLL("/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics")
            fn = cg.CGEventSourceSecondsSinceLastEventType
            fn.restype = ctypes.c_double
            fn.argtypes = [ctypes.c_uint32, ctypes.c_uint32]
            age = float(fn(0, 0xFFFFFFFF))
            if age < 0 or age > 1e12:
                return None
            return time.time() - age
        except Exception:  # noqa: BLE001
            return None
    return None


def release_inputs(sys_platform: str | None = None, *, runner=None,
                   which=shutil.which) -> dict:
    """Emergency release of held modifier keys and mouse buttons (physical
    takeover / stop). Best-effort, never raises; returns {ok, platform}."""
    plat = _platform(sys_platform)
    if plat == "windows":
        try:
            rc, out, err = _ps(_encoded(PS_RELEASE), _env(), runner=runner)
            return {"ok": rc == 0 and "RELEASED" in out, "platform": plat}
        except Exception:  # noqa: BLE001
            return {"ok": False, "platform": plat}
    if plat == "macos":
        exe = which("osascript")
        if not exe:
            return {"ok": False, "platform": plat}
        script = ("ObjC.import('CoreGraphics'); "
                  "var src=$.CGEventSourceCreate($.kCGEventSourceStateHIDSystemState); "
                  "[55,56,58,59].forEach(function(c){ "
                  "var e=$.CGEventCreateKeyboardEvent(src,c,false); "
                  "$.CGEventPost($.kCGHIDEventTap,e); }); 'DONE';")
        try:
            rc, out, err = _run([exe, "-l", "JavaScript", "-e", script],
                                env=_env(), runner=runner, timeout=8)
            return {"ok": rc == 0, "platform": plat}
        except Exception:  # noqa: BLE001
            return {"ok": False, "platform": plat}
    return {"ok": False, "platform": plat}


def clipboard_write(text: object, *, sys_platform: str | None = None,
                    runner=None, which=shutil.which) -> dict:
    """Set the system clipboard (max 20000 chars). Never echoes the text."""
    if not isinstance(text, str) or len(text) > 20000:
        raise InputError("clipboard text must be a string of up to 20000 chars")
    plat = _platform(sys_platform)
    if plat == "windows":
        script = "Set-Clipboard -Value $env:AIDOG_DIN_TEXT; 'DONE'"
        rc, out, err = _ps(_encoded(script),
                           {**_env(), "AIDOG_DIN_TEXT": text}, runner=runner)
    elif plat == "macos":
        rc, out, err = _run(
            ["osascript", "-e", "on run argv",
             "-e", "set the clipboard to (item 1 of argv)",
             "-e", "end run", text], env=_env(), runner=runner)
        out = "DONE" if rc == 0 else out
    else:
        raise InputError("clipboard is implemented for Windows and macOS only")
    if rc != 0 or "DONE" not in out:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
        raise InputError("clipboard write failed: " + msg[0][:120])
    return {"ok": True, "chars": len(text)}


def clipboard_read(*, sys_platform: str | None = None, runner=None,
                   which=shutil.which, max_chars: int = 4000) -> dict:
    """Read the clipboard (bounded). Callers must redact before logging."""
    plat = _platform(sys_platform)
    if plat == "windows":
        rc, out, err = _ps(_encoded(
            "$v = Get-Clipboard -Raw; if ($null -eq $v) { $v = '' }; $v"),
            _env(), runner=runner)
    elif plat == "macos":
        rc, out, err = _run(["pbpaste"], env=_env(), runner=runner)
    else:
        raise InputError("clipboard is implemented for Windows and macOS only")
    if rc != 0:
        msg = (err or out or f"exit {rc}").strip().splitlines()[-1:] or [""]
        raise InputError("clipboard read failed: " + msg[0][:120])
    limit = max(1, min(int(max_chars or 4000), 20000))
    body = str(out or "")
    return {"ok": True, "text": body[:limit], "chars": len(body),
            "truncated": len(body) > limit}
