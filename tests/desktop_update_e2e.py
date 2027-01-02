#!/usr/bin/env python3
"""Real Desktop auto-update E2E driver (v0.5.214).

Drives the actual running AiDog Desktop window over Chrome DevTools Protocol:
1. verifies the preflight state (console health + shell/console versions);
2. enables settings.update.auto and reloads the window so the window's own
   boot path (`maybeAutoUpdateDesktop`) performs the portable-folder update
   and the shell self-update;
3. watches the local console until health/version reports the target release
   and, when the shell relaunched with its debug port, verifies the new shell
   version through CDP as well.

The bearer token is read from the environment (`AIDOG_WEB_TOKEN`) and is never
printed. Run against a window started with `--remote-debugging-port=N`:

  AIDOG_WEB_TOKEN=... python3 tests/desktop_update_e2e.py \
      --cdp http://127.0.0.1:9222 --api http://127.0.0.1:19167 \
      --from 0.5.213 --to 0.5.214

On macOS the swap helper relaunches the .app without the debug switch, so the
post-update shell version is verified from Info.plist by the release script;
the console/API transition is still asserted here. English output.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def _req(url: str, token: str = "", method: str = "GET", body=None, timeout=10):
    data = None
    headers = {"Accept": "application/json"}
    if token:
        headers["Authorization"] = "Bearer " + token
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as res:
            return res.status, json.loads(res.read().decode("utf-8") or "{}")
    except urllib.error.HTTPError as e:
        try:
            payload = json.loads(e.read().decode("utf-8") or "{}")
        except Exception:
            payload = {}
        return e.code, payload
    except Exception as e:
        return 0, {"error": type(e).__name__}


def _version_doc(api: str):
    return _req(api + "/api/version?fresh=1", timeout=30)


def _health(api: str):
    return _req(api + "/api/health", timeout=5)


def _connect(cdp: str, app_host: str):
    from playwright.sync_api import sync_playwright
    pw = sync_playwright().start()
    browser = pw.chromium.connect_over_cdp(cdp, timeout=20000)
    pages = []
    for ctx in browser.contexts:
        pages.extend(ctx.pages)
    want = None
    for page in pages:
        try:
            if app_host in page.url and page.url.rstrip("/").endswith("/app"):
                want = page
                break
        except Exception:
            continue
    if want is None:
        # Prefer the main console window over the HUD page (/app/hud.html):
        # only the main renderer owns the auto-update boot path.
        for page in pages:
            try:
                u = page.url.split("?")[0].rstrip("/")
                if app_host in u and not u.endswith("/app/hud.html"):
                    want = page
                    break
            except Exception:
                continue
    if want is None:
        for page in pages:
            try:
                if app_host in page.url and "/app/hud.html" not in page.url:
                    want = page
                    break
            except Exception:
                continue
    return pw, browser, want


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--cdp", default="http://127.0.0.1:9222")
    ap.add_argument("--api", default="http://127.0.0.1:19167")
    ap.add_argument("--from", dest="start", required=True)
    ap.add_argument("--to", dest="want", required=True)
    ap.add_argument("--timeout", type=int, default=900)
    ap.add_argument("--token-env", default="AIDOG_WEB_TOKEN")
    ap.add_argument("--allow-no-cdp-after", action="store_true",
                    help="macOS/mac swap relaunch loses the debug switch")
    ap.add_argument("--version-file", default="",
                    help="path to the installed shell version file (checked after swap)")
    args = ap.parse_args()
    token = os.environ.get(args.token_env, "")
    if not token:
        print("FAIL: missing WEB token in env", file=sys.stderr)
        return 2

    code, health = _health(args.api)
    if code != 200 or health.get("status") != "ok":
        print("FAIL: console health", code, health)
        return 1
    code, ver = _version_doc(args.api)
    if code != 200 or not isinstance(ver, dict):
        print("FAIL: version endpoint", code, ver)
        return 1
    installed = str(ver.get("installed") or "")
    latest = str(ver.get("latest") or "")
    print(f"before: console={health.get('version')} installed={installed} latest={latest}")
    shell_only = False
    if installed != args.start:
        if health.get("version") == args.want:
            shell_only = True
            print("note: console already at target; verifying shell-only update")
        else:
            print(f"FAIL: console is {installed}, expected {args.start}")
            return 1

    pw, browser, page = _connect(args.cdp, "127.0.0.1")
    try:
        if page is None:
            print("FAIL: no Electron /app page on CDP")
            return 1
        shell_before = page.evaluate(
            "async () => { const r = await window.aidogShell.getVersion();"
            " return (r && r.version) || String(r || ''); }")
        print(f"before: shell={shell_before}")
        if str(shell_before) != args.start:
            print(f"FAIL: shell is {shell_before}, expected {args.start}")
            return 1
        code, settings_doc = _req(args.api + "/api/settings", token)
        if code != 200:
            print("FAIL: settings read", code)
            return 1
        settings = settings_doc.get("settings") if isinstance(
            settings_doc.get("settings"), dict) else settings_doc
        old_auto = bool(((settings or {}).get("update") or {}).get("auto"))
        code, out = _req(args.api + "/api/settings", token, "POST",
                         {"update": {"auto": True}})
        if code != 200:
            print("FAIL: enabling update.auto", code, out)
            return 1
        print("auto-update enabled; reloading the Desktop window")
        try:
            page.evaluate("(t) => localStorage.setItem('aidog_token', t)", token)
            page.add_init_script(
                "try{localStorage.setItem('aidog_token', %s);}catch(e){}"
                % json.dumps(token))
        except Exception as e:
            print("token seed failed:", type(e).__name__)
        try:
            page.reload(timeout=15000)
        except Exception as e:
            print("reload disconnected during update:", type(e).__name__)
    finally:
        try:
            browser.close()
        except Exception:
            pass
        try:
            pw.stop()
        except Exception:
            pass

    deadline = time.time() + args.timeout
    moved = False
    last = ""
    installed_after = ""
    while time.time() < deadline:
        code, health = _health(args.api)
        code_v, ver_now = _version_doc(args.api)
        installed_after = str((ver_now or {}).get("installed") or "")
        if (code == 200 and health.get("version") == args.want
                and code_v == 200 and (shell_only or installed_after == args.want)):
            moved = True
            break
        cur = (f"health={code}:{health.get('version', health.get('error', ''))} "
               f"installed={installed_after}")
        if cur != last:
            print("waiting:", cur)
            last = cur
        time.sleep(3)
    if not moved:
        print(f"FAIL: console/shell never reached {args.want}")
        return 1
    print(f"after: console={health.get('version')} installed={installed_after}")

    # The API is back; wait for the installed shell version file when given,
    # or for a CDP target (Windows keeps the debug switch across relaunch).
    shell_verified = ""
    if args.version_file:
        vf_deadline = time.time() + 180
        while time.time() < vf_deadline:
            try:
                with open(args.version_file, "r", encoding="utf-8") as fh:
                    v_now = fh.read().strip()
                if v_now == args.want:
                    shell_verified = v_now
                    break
            except OSError:
                pass
            time.sleep(2)
    if not shell_verified:
        shell_after = ""
        shell_deadline = time.time() + 300
        while time.time() < shell_deadline:
            try:
                pw2, browser2, page2 = _connect(args.cdp, "127.0.0.1")
            except Exception:
                time.sleep(2)
                continue
            try:
                if page2 is not None:
                    shell_after = page2.evaluate(
                        "async () => { const r = await window.aidogShell.getVersion();"
                        " return (r && r.version) || String(r || ''); }")
                    if shell_after:
                        break
            except Exception:
                pass
            finally:
                try:
                    browser2.close()
                except Exception:
                    pass
                try:
                    pw2.stop()
                except Exception:
                    pass
            time.sleep(2)
        if shell_after:
            shell_verified = str(shell_after)
        elif args.version_file:
            try:
                with open(args.version_file, "r", encoding="utf-8") as fh:
                    shell_verified = fh.read().strip()
            except OSError:
                shell_verified = ""
        elif not args.allow_no_cdp_after:
            print("FAIL: could not reconnect to the relaunched shell over CDP")
            return 1
    if shell_verified:
        print(f"after: shell={shell_verified}")
        if shell_verified != args.want:
            print(f"FAIL: shell still {shell_verified}, expected {args.want}")
            return 1
    else:
        print("after: shell CDP unavailable (verify bundle Info.plist)")

    # Restore the user's original update.auto switch.
    code, out = _req(args.api + "/api/settings", token, "POST",
                     {"update": {"auto": old_auto}})
    if code != 200:
        print("WARN: could not restore update.auto", code)
    print(f"UPDATE E2E OK: {args.start} -> {args.want}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
