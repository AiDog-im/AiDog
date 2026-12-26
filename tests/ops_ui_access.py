#!/usr/bin/env python3
"""Live UI/accessibility regression for the OPS overlay + voice approval bar.

Runs against a real local console (`--base http://127.0.0.1:19167`) using the
owner's WEB token from `AIDOG_WEB_TOKEN` (never printed):
  * console OPS dialog: ARIA dialog wiring, 11 sections, focus enters the
    dialog, Tab wraps inside it, Escape closes and restores focus, mobile
    viewport has no horizontal overflow inside the card;
  * Desktop /app: #aOps bridge attributes and the voice approval alertdialog
    (roles, labels, auto-expire, and an error response keeps the bar open
    with a visible failure line).

English output per repo i18n policy.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright


def chromium_path():
    for var in ("FLEET_TEST_CHROMIUM", "AIDOG_TEST_CHROMIUM"):
        env = os.environ.get(var)
        if env and Path(env).exists():
            return env
    root = Path.home() / ".cache" / "ms-playwright"
    best = None
    if root.is_dir():
        for entry in root.glob("chromium-*"):
            tail = entry.name.split("-")[-1]
            if not tail.isdigit():
                continue
            for rel in ("chrome-linux64/chrome", "chrome-linux/chrome"):
                cand = entry / rel
                if cand.exists() and (best is None or int(tail) > best[0]):
                    best = (int(tail), cand)
    return str(best[1]) if best else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default="http://127.0.0.1:19167")
    ap.add_argument("--token-env", default="AIDOG_WEB_TOKEN")
    ap.add_argument("--headed", action="store_true")
    args = ap.parse_args()
    token = os.environ.get(args.token_env, "")
    if not token:
        print("FAIL: missing WEB token in env", file=sys.stderr)
        return 2
    base = args.base.rstrip("/")
    base_host = base.split("//", 1)[-1].split("/", 1)[0]
    fails: list[str] = []
    errors: list[str] = []

    def ok(label, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + label + ("" if cond else f" ({detail})"))
        if not cond:
            fails.append(label)

    with sync_playwright() as pw:
        browser = pw.chromium.launch(
            executable_path=chromium_path(), headless=not args.headed,
            args=["--disable-background-networking"])
        try:
            ctx = browser.new_context(viewport={"width": 1280, "height": 860})
            ctx.add_init_script(
                "try { localStorage.setItem('aidog_token', %s); } catch (e) {}"
                % json.dumps(token))
            page = ctx.new_page()
            page.on("pageerror", lambda e: errors.append(str(e)))
            page.goto(base + "/", wait_until="domcontentloaded", timeout=30000)
            page.wait_for_selector("#opsBtn", timeout=20000)
            attrs = page.evaluate("""() => {
              const b = document.getElementById('opsBtn');
              return {haspopup: b.getAttribute('aria-haspopup'),
                      expanded: b.getAttribute('aria-expanded')};
            }""")
            ok("ops ui: #opsBtn announces a dialog and collapsed state",
               attrs["haspopup"] == "dialog" and attrs["expanded"] == "false",
               str(attrs))
            page.click("#opsBtn")
            page.wait_for_selector("#opsLayer:not([hidden]) #opsTitle", timeout=10000)
            page.wait_for_selector("#opsBody .ops-sec", timeout=10000)
            dialog = page.evaluate("""() => {
              const layer = document.getElementById('opsLayer');
              const card = layer.querySelector('.ops-card');
              const title = document.getElementById('opsTitle');
              return {
                hidden: layer.hidden,
                role: card.getAttribute('role'),
                modal: card.getAttribute('aria-modal'),
                labelledby: card.getAttribute('aria-labelledby'),
                titleId: title && title.id,
                title: title ? title.textContent.trim() : '',
                sections: layer.querySelectorAll('.ops-sec').length,
                expanded: document.getElementById('opsBtn').getAttribute('aria-expanded'),
                focusInside: !!(document.activeElement && card.contains(document.activeElement)),
                closeLabel: document.getElementById('opsClose').getAttribute('aria-label') || '',
              };
            }""")
            ok("ops ui: dialog role/modal/labelledby and title are wired",
               dialog["role"] == "dialog" and dialog["modal"] == "true"
               and dialog["labelledby"] == "opsTitle" and dialog["titleId"] == "opsTitle"
               and bool(dialog["title"]), str(dialog))
            ok("ops ui: all 11 sections render inside the dialog",
               dialog["sections"] == 11, str(dialog["sections"]))
            ok("ops ui: opening expands trigger and moves focus inside",
               dialog["expanded"] == "true" and dialog["focusInside"] is True,
               str(dialog))
            ok("ops ui: close button has an accessible name",
               bool(dialog["closeLabel"]), str(dialog["closeLabel"]))
            trap = page.evaluate("""() => {
              const card = document.querySelector('#opsLayer .ops-card');
              const list = [...card.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')]
                .filter(n => n.offsetParent !== null);
              return {first: list[0] && (list[0].id || list[0].textContent.trim().slice(0, 20)),
                      last: list[list.length - 1] && (list[list.length - 1].id || list[list.length - 1].textContent.trim().slice(0, 20))};
            }""")
            page.evaluate("""() => {
              const card = document.querySelector('#opsLayer .ops-card');
              const list = [...card.querySelectorAll('a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])')]
                .filter(n => n.offsetParent !== null);
              list[list.length - 1].focus();
            }""")
            page.keyboard.press("Tab")
            wrapped = page.evaluate("() => document.activeElement && (document.activeElement.id || '')")
            ok("ops ui: Tab from the last control wraps to the first (close)",
               wrapped == "opsClose", f"active={wrapped!r} trap={trap}")
            page.keyboard.press("Shift+Tab")
            back = page.evaluate("() => document.activeElement && (document.activeElement.id || document.activeElement.textContent.trim().slice(0, 20))")
            ok("ops ui: Shift+Tab from the first control wraps to the last",
               back == trap["last"], f"active={back!r} last={trap['last']!r}")
            page.keyboard.press("Escape")
            page.wait_for_timeout(120)
            closed = page.evaluate("""() => ({
              hidden: document.getElementById('opsLayer').hidden,
              expanded: document.getElementById('opsBtn').getAttribute('aria-expanded'),
              active: document.activeElement && document.activeElement.id,
            })""")
            ok("ops ui: Escape closes, resets aria-expanded and restores focus",
               closed["hidden"] is True and closed["expanded"] == "false"
               and closed["active"] == "opsBtn", str(closed))

            page.set_viewport_size({"width": 390, "height": 844})
            page.click("#opsBtn")
            page.wait_for_selector("#opsLayer:not([hidden]) .ops-sec", timeout=10000)
            mobile = page.evaluate("""() => {
              const card = document.querySelector('#opsLayer .ops-card');
              const r = card.getBoundingClientRect();
              return {w: r.width, h: r.height, vw: innerWidth, vh: innerHeight,
                      radius: getComputedStyle(card).borderRadius,
                      overflow: card.scrollWidth - card.clientWidth};
            }""")
            ok("ops ui: mobile card fills the viewport without horizontal overflow",
               mobile["w"] <= 390.5 and mobile["w"] >= 388
               and mobile["h"] <= 844.5 and mobile["radius"] == "0px"
               and mobile["overflow"] <= 2, str(mobile))
            page.keyboard.press("Escape")
            page.set_viewport_size({"width": 1280, "height": 860})
            page.close()

            # Desktop /app surface: #aOps bridge + voice approval bar
            desk = ctx.new_page()
            desk.on("pageerror", lambda e: errors.append(str(e)))
            desk.goto(base + "/app", wait_until="domcontentloaded", timeout=30000)
            desk.wait_for_selector("#aOps", state="attached", timeout=20000)
            ok("ops ui: Desktop /app loads with #aOps present",
               desk.locator("#aOps").count() == 1)
            desk.evaluate("() => { try { if (window.aidogShell) window.aidogShell = window.aidogShell; } catch (e) {} }")
            bar = desk.evaluate("""async () => {
              showVoiceApproval({plan_id: 'pl_ui', summary: 'ui check',
                expires_at: (Date.now() / 1000) + 30}, 'fake-session');
              const b = document.getElementById('voiceApprovalBar');
              const msg = document.getElementById('voiceApprovalMsg');
              const st = document.getElementById('voiceApprovalStatus');
              return {role: b && b.getAttribute('role'),
                      modal: b && b.getAttribute('aria-modal'),
                      labelledby: b && b.getAttribute('aria-labelledby'),
                      msgId: msg && msg.id,
                      msg: msg && msg.textContent,
                      status: st && st.textContent,
                      activeTag: document.activeElement && document.activeElement.tagName,
                      activeText: document.activeElement && document.activeElement.textContent};
            }""")
            ok("ops ui: voice approval bar is an alertdialog labelled by its message",
               bar["role"] == "alertdialog" and bar["modal"] == "false"
               and bar["labelledby"] == "voiceApprovalMsg" and bar["msgId"] == "voiceApprovalMsg"
               and "pl_ui" in (bar["msg"] or ""), str(bar))
            ok("ops ui: voice approval bar focuses Approve and shows expiry",
               bar["activeTag"] == "BUTTON" and bool(bar["activeText"])
               and bool(bar["status"]), str(bar))
            expired = desk.evaluate("""async () => {
              clearVoiceApproval();
              showVoiceApproval({plan_id: 'pl_ui2', summary: 'expire',
                expires_at: (Date.now() / 1000) + 1.2}, 'fake-session');
              await new Promise(r => setTimeout(r, 1800));
              return {bar: !!document.getElementById('voiceApprovalBar')};
            }""")
            ok("ops ui: voice approval bar auto-clears at its deadline",
               expired["bar"] is False, str(expired))
            failbar = desk.evaluate("""async () => {
              const orig = window.fetch;
              window.fetch = async (u, o) => {
                if (String(u).includes('/api/voice/session')) {
                  return new Response(JSON.stringify({ok: false, error: 'approval_expired'}),
                    {status: 409, headers: {'Content-Type': 'application/json'}});
                }
                return orig(u, o);
              };
              showVoiceApproval({plan_id: 'pl_ui3', summary: 'fail',
                expires_at: (Date.now() / 1000) + 30}, 'fake-session');
              const b = document.getElementById('voiceApprovalBar');
              b.querySelector('button').click();
              await new Promise(r => setTimeout(r, 350));
              const bar = document.getElementById('voiceApprovalBar');
              const st = document.getElementById('voiceApprovalStatus');
              const out = {bar: !!bar, status: st ? st.textContent : '', color: st ? st.style.color : ''};
              window.fetch = orig;
              clearVoiceApproval();
              return out;
            }""")
            ok("ops ui: failed approval keeps the bar and shows an error line",
               failbar["bar"] is True and bool(failbar["status"])
               and failbar["color"] == "rgb(155, 28, 28)", str(failbar))
            desk.close()
            ok("ops ui: zero page errors across both surfaces", not errors,
               str(errors[:3]))
        finally:
            browser.close()
    print(f"OPS UI/ACCESS: {'OK' if not fails else 'FAILED: ' + ', '.join(fails)}")
    return 0 if not fails else 1


if __name__ == "__main__":
    raise SystemExit(main())
