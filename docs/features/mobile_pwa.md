# Mobile access — the console on your phone, through a tunnel you own

Status: shipped in **v0.5.123** (2026-12-06, mobile S1 + S2). Design
authority: [../design/mobile_client_design.md](../design/mobile_client_design.md)
(options, measured defects, the S0–S4 staging).

**Two phone surfaces, no third one.** Telegram is the *conversation* client
(already running: full loop, voice notes, forum topics). The **console** is
the second surface, and it is a PWA you install from your own browser over a
tunnel you control. There is no cloud console, no relay and no account: the
server binds `127.0.0.1` only.

## 1. The ruling: the SSH tunnel is the only path

**Adjudicated in this car (delegated by the owner: "decide what needs
deciding"): a tunnel the user runs, never a relay.** A relay would mean the
product opens a new egress surface and depends on a third party to carry a
live-state console — that contradicts the loopback-only baseline every other
surface is built on (`docs/features/site_visibility.md` §console, the manifest
description, `site/index.html` platform card). Nothing in this car adds a
listener, a worker, or a public endpoint; the tunnel is an SSH client the user
already trusts.

## 2. The recipe (three steps, copy-paste)

Let `<host>` be the machine running AiDog, `<user>` your login there.

1. **Confirm the console is up on that machine**

   ```bash
   curl -s http://127.0.0.1:19167/api/health
   # {"status":"ok","version":"0.5.123",...}
   ```

   If that fails, start the stack first: `bash deploy/boot_services.sh start`.

2. **Forward the port to your phone.** Pick whichever shape you have:

   - **SSH client on the phone** (Termius, Blink, iSH, Android's `ssh`):
     ```bash
     ssh -N -L 19167:127.0.0.1:19167 <user>@<host>
     ```
     then open `http://127.0.0.1:19167` in the phone's browser. The phone's
     own `127.0.0.1:19167` is now the host's console — nothing is exposed to
     the network.
   - **A laptop on the same network as the host** (the phone is not the SSH
     peer): run the same forward on the laptop and browse
     `http://127.0.0.1:19167` there; for the phone, use the phone's own SSH
     client as above. **Never** point the phone at `http://<host-lan-ip>:19167`
     — nothing listens there, by design.
   - **HTTPS, if you want the install prompt**: a browser only offers
     "Add to Home Screen" in a secure context, and a plain `http://` forward
     is not one. Put your own trusted TLS certificate in front on the host
     (any local reverse proxy: Caddy, nginx, `socat`+stunnel) and forward
     *that* port instead — for example
     `ssh -N -L 19443:127.0.0.1:19443 <user>@<host>` with the proxy serving
     `19443`. The certificate must be one the phone already trusts; a
     self-signed one is not a secure context.

3. **Install it (HTTPS only) and unlock it**

   Browser menu → **Add to Home Screen** (iOS: Share → Add to Home Screen).
   The console then launches full screen (`display: standalone` from
   `web/static/manifest.webmanifest`, plus the iOS
   `apple-mobile-web-app-capable` meta for iOS < 16.4). Paste the access
   token once — `WEB_TOKEN` from `secrets.env`:

   ```bash
   ./aidog secrets shell-env WEB_TOKEN | sed 's/^export WEB_TOKEN=//'
   ```

   Settings → Access says the same thing in-product (and tells you where the
   install folder is). The Add-to-Home-Screen line there hides itself once
   you are running from the home screen.

## 3. Common snags (each one is a fact, not a guess)

| Symptom | Cause | What to do |
|---|---|---|
| No "Add to Home Screen" entry | the page is served over plain `http://` — browsers require a secure context | put a trusted TLS cert in front (step 2, third shape), or keep using the browser tab |
| The phone cannot reach `http://<host-lan-ip>:19167` | the server binds loopback only; no LAN listener exists | use the SSH forward (step 2) |
| Console opens but SAVE asks for a token | the phone is a new browser: the token lives in that browser's storage, not on the server | paste `WEB_TOKEN` once (step 3) |
| Installed app shows a notch/home-indicator overlap | a browser that reports no safe-area insets | the console insets its edge-anchored surfaces with `env(safe-area-inset-*)` at ≤760px; if it still overlaps, the browser is not reporting insets — report it rather than hack CSS |
| Nothing loads after the tunnel drops | the forward died (laptop slept, SSH timed out) | re-run the `ssh -N -L …` command; nothing on the host needs restarting |

## 4. What this deliberately does not do

- **No service worker, no offline copy.** The console reflects live local
  state; an offline copy of a truth-telling console is a lie waiting to
  happen (adjudicated in car G, comment in `web/static/index.html`).
- **No relay / no cloud endpoint.** See §1.
- **No native app.** A store build needs owner accounts, fees, signing-key
  custody, store review and a tunnel-vs-relay ruling — the honest per-option
  cost table is §2 of `docs/design/mobile_client_design.md` (stages S3/S4).

## 5. Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **4898/4898** ·
  `python3 tests/web_console_p3.py` → **1005/1005** · `python3
  tests/frontend_touch4.py` → **250/250** (legs M1–M8: installability head +
  first paint at 390/320 in both packs; legs SA1–SA7: safe-area insets on
  every edge-anchored surface, emulated 24px insets add no sideways scroll on
  either axis, and the Add-to-Home-Screen hint shows in a tab, hides when
  already installed, and is translated) · locale packs **2536** keys per pack.
- The server-side half of installability is pinned in the smoke suite
  (`W1-3`: manifest 200 + shape, both icons 200 PNG, head metas, hint ships
  hidden), so a broken static route cannot be masked by a browser stub.
