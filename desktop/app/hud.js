/* The HUD bar (design D, collapsed state).

   It only reports: are you free, what did today cost, is the gateway up, and is
   something waiting for a nod. No focus stealing, no ringing, no modal. */
"use strict";

const TOKEN_KEY = "aidog_token";
const $ = (id) => document.getElementById(id);

const state = {
  dict: {}, lang: "en", note: false, open: false, busy: false,
  pending: "", lastPending: "", lastUsage: null, gwOk: false,
  // Car HUB-22: the third size, and the clock that gets there.
  dot: false, autoHide: false, idleTimer: 0,
  // Car HUB-29: the explicit display mode the person picked (open/rest/dot),
  // remembered per browser. A pending ask still wins over a hidden mode.
  pref: "rest", autoOpen: false,
};

/* Car HUB-21: two widths, two jobs.
     rest (252) -- ambient: the ball, one line, one chevron. Nothing to click
                   by accident, nothing shouting in the corner;
     open (460) -- usable: today's cost, the screenshot button, the door to the
                   console, and the same chevron meaning "less".
   A waiting note forces the open width: something that wants a nod is worth
   more room than a number nobody asked for. Nothing moves on HOVER -- a window
   that opens because a pointer crossed it grows under the cursor and collapses
   when it leaves, which reads as a flicker, not as an answer. Click is the ask. */
const REST_WIDTH = 252;
const OPEN_WIDTH = 460;
/* Car HUB-22: the hidden size, and how long "nobody is using this" lasts.
   Thirty seconds is the owner's number. The dot is not a fourth width for its
   own sake: it is the answer to "may it get out of the way completely, with a
   handle to bring it back". A bar that can vanish with nothing left would be
   the one thing this widget must never be -- a companion you have to go find. */
const DOT_SIZE = 44;
const IDLE_MS = 30000;
const AUTOHIDE_KEY = "aidog_hud_autohide";
const MODE_KEY = "aidog_hud_mode";
const MODES = ["open", "rest", "dot"];

/* Car HUB-9: the bar speaks the person's language before they touch
   anything -- settings.language first (the shared server fact), then the
   browser's own language, then en. Same rule as the window. */
function browserLang() {
  const tags = (Array.isArray(navigator.languages) && navigator.languages.length)
    ? navigator.languages : [navigator.language || ""];
  for (const tag of tags) { if (/^zh\b/i.test(String(tag || ""))) return "zh"; }
  return "en";
}

function t(key, fallback) {
  const v = state.dict[key];
  return v === undefined || v === "" ? (fallback || key) : v;
}

async function api(path, opts) {
  const o = Object.assign({ headers: {} }, opts || {});
  const tok = localStorage.getItem(TOKEN_KEY) || "";
  if (tok) o.headers.Authorization = "Bearer " + tok;
  return fetch(path, o);
}

async function readJson(res) {
  try { return await res.json(); } catch (e) { return {}; }
}

function money(cny, usage) {
  const d = (usage && usage.display) || null;
  const symbol = (d && d.symbol) || "$";
  const rate = (d && Number(d.rate_cny_per_unit)) || 0;
  const value = rate > 0 ? Number(cny || 0) / rate : Number(cny || 0);
  const abs = Math.abs(value);
  return symbol + value.toFixed(abs >= 100 ? 0 : abs >= 10 ? 1 : 2);
}

function applyI18n() {
  for (const el of document.querySelectorAll("[data-i18n]")) {
    el.textContent = t(el.dataset.i18n, el.textContent);
  }
  for (const el of document.querySelectorAll("[data-i18n-t]")) {
    el.title = t(el.dataset.i18nT, el.title);
  }
  // Car HUB-21: the ball became a real button, so its ANNOUNCED name has to
  // follow the language too -- a Chinese bar whose screen-reader label is
  // "Speak" is the same defect car I18N-1 fixed in the window.
  for (const el of document.querySelectorAll("[data-i18n-aria]")) {
    el.setAttribute("aria-label", t(el.dataset.i18nAria, el.getAttribute("aria-label") || ""));
  }
  // Car HUB-9: the page states the language it is actually written in, so a
  // screen reader pronounces the bar the way the person set it.
  document.documentElement.lang = state.lang;
  trayLangSync();
}

/* Car HUB-28/29: the tray and HUD menu words are the page's locale pack. The
   console page already hands its labels over; the desktop page and the HUD
   must do the same or a Chinese Desktop gets an English tray. */
function trayLangSync() {
  try {
    const shell = window.aidogShell;
    if (!shell || typeof shell.setTrayLang !== "function") return;
    shell.setTrayLang({
      app: t("tray.open", "Open AiDog Desktop"),
      console: t("tray.console", "Open the console"),
      hud: t("tray.hud", "HUD controls"),
      onTop: t("tray.onTop", "Always on top"),
      shortcut: t("tray.shortcut", "Put a shortcut on my desktop"),
      autostart: t("tray.autostart", "Start with my computer"),
      quit: t("tray.quit", "Quit"),
    });
  } catch (e) { /* a browser or an older shell: stay quiet */ }
}

async function loadPack() {
  try {
    const res = await fetch("/static/i18n/" + state.lang + ".json");
    state.dict = res.ok ? await res.json() : {};
  } catch (e) {
    state.dict = {};
  }
}

/* Car HUB-18: the shell must know how tall this page is (bar alone, or bar +
   note) because the window is only as big as the page says.

   Car HUB-21 adds the width, and makes the page the ONLY authority on both.
   The old shell re-derived a height from the bar's nominal 64px and lost the
   10px the page keeps under the bar for its shadow -- which is exactly why the
   rounded top corners arrived on screen as square ones.

   The class is applied BEFORE the measure on purpose: setting it and then
   reading `scrollHeight` forces layout at the width the page is about to have,
   so the note card is measured where it will actually be drawn instead of
   being re-measured a frame later. */
/* How tall is the CONTENT? `body.scrollHeight` cannot answer that -- the body is
   `height:100%`, so it reports the window it is standing in and the bar could
   grow but never shrink back. The stack is bottom-anchored (`flex-end`), so the
   content's own height is the distance from the highest visible child to the
   bottom edge, whatever the window currently is. */
function measure() {
  const body = document.body;
  const bodyTop = body.getBoundingClientRect().top;
  let top = body.clientHeight;
  for (const el of body.children) {
    if (el.hidden) continue;
    // Car HUB-22: a child with no layout box is not part of the content. The
    // `<script>` element is `display:none` and its rect is 0x0 at the TOP of
    // the body, so it used to win this minimum and `measure()` reported the
    // window's current height -- the bar could grow but never shrink, which is
    // exactly what the 44px dot needs to do.
    if (!el.getClientRects().length) continue;
    const t = el.getBoundingClientRect().top - bodyTop;
    if (t < top) top = t;
  }
  return Math.ceil(body.clientHeight - top);
}

/* Measured NOW, not on the next animation frame. `measure()` reads layout, and
   a layout read flushes pending style and layout work synchronously -- so the
   numbers are already the ones the person is about to see. An rAF here bought
   nothing and cost something real: a window that never gets a BeginFrame (no
   animation, nothing repainting) never runs the callback either, and the bar
   then reported the PREVIOUS size -- the same one-state-behind class of bug
   that this car is fixing. */
function reportSize() {
  window.aidogShell?.hudResize?.({
    width: state.open ? OPEN_WIDTH : (state.dot ? DOT_SIZE : REST_WIDTH),
    height: measure(),
  });
}

/* One class decides both the stylesheet and the frame (`is-open`), so the page
   and the window can never disagree about which state they are in. The chevron
   and its label follow the same flag: in the resting bar it says "more" and
   points down; in the open bar it says "less" and points up. */
function syncWidth() {
  // The dot is only ever a substitute for the bar: an open bar, or anything
  // waiting for a nod, always wins (a hidden bar cannot hold an ask).
  const dot = state.dot && !state.open && !state.pending;
  state.dot = dot;
  document.body.classList.toggle("is-open", state.open);
  document.body.classList.toggle("is-dot", dot);
  const bar = $("dHud");
  if (bar) bar.hidden = dot;
  const dotBtn = $("dHudDotBtn");
  if (dotBtn) {
    dotBtn.hidden = !dot;
    const badge = $("dHudBadge");
    if (badge) badge.hidden = !state.pending;
  }
  const more = $("dHudMore");
  if (more) {
    more.setAttribute("aria-expanded", state.open ? "true" : "false");
    const key = state.open ? "hub.hud.less" : "hub.hud.more";
    const word = t(key, state.open ? "Show less" : "Show more");
    more.title = word;
    more.setAttribute("aria-label", word);
  }
  reportSize();
}

function readMode() {
  // Only the two ambient choices are remembered; a wide bar stays a session
  // state so every launch starts quiet instead of holding 460px forever.
  try { return localStorage.getItem(MODE_KEY) === "dot" ? "dot" : "rest"; }
  catch (e) { return "rest"; }
}

function writeMode(mode) {
  try { localStorage.setItem(MODE_KEY, mode === "dot" ? "dot" : "rest"); }
  catch (e) { /* private mode: the choice lasts this session */ }
}

function currentMode() {
  return state.open ? "open" : (state.dot ? "dot" : "rest");
}

/* One explicit mode switch (chevron, collapse button, or right-click menu).
   A waiting note still opens the bar to the wide shape -- it is the one thing
   the bar exists for -- and the chosen mode returns once the note is answered. */
function setMode(mode, persist) {
  if (!MODES.includes(mode)) return;
  state.pref = mode;
  if (persist !== false) writeMode(mode);
  state.autoOpen = false;
  state.open = mode === "open";
  state.dot = mode === "dot";
  if (state.pending && mode !== "open") {
    state.open = true;
    state.dot = false;
    state.autoOpen = true;
  }
  if (!state.open) {          // a folded bar has no room for an open note
    $("dNoteCard").classList.remove("open");
    $("dNoteBar").setAttribute("aria-expanded", "false");
  }
  syncWidth();
  armIdle();
}

function setOpen(flag) {
  setMode(flag ? "open" : "rest");
}

/* Car HUB-22: "after a while, put itself away".

   The rule is one sentence, and it is about who is using the bar:
   - nothing waiting for a nod -> an OPEN bar folds back to the resting one, and
     a resting bar becomes the dot IF the owner asked for that;
   - something waiting -> nothing folds. The whole reason the bar exists is the
     ask, and a bar that hides its own question is a bar that lies;
   - any use of the bar (a click, a wheel, a key, the pointer crossing it)
     restarts the clock, so the thing never folds while it is being read.

   The dot is opt-in (`state.autoHide`, remembered per browser). Default OFF:
   the resting bar is ambient information, and taking information away from a
   beginner without being asked is not a favour. */
function armIdle() {
  clearTimeout(state.idleTimer);
  state.idleTimer = setTimeout(idleFold, IDLE_MS);
}

function idleFold() {
  if (state.pending) return;              // an ask is never hidden
  if (state.open) { setMode("rest"); return; }
  if (state.autoHide && !state.dot) {
    state.dot = true;
    syncWidth();
  }
}

function setAutoHide(on) {
  state.autoHide = !!on;
  try { localStorage.setItem(AUTOHIDE_KEY, state.autoHide ? "1" : "0"); }
  catch (e) { /* private mode: the choice lasts this window */ }
  if (!state.autoHide && state.dot && state.pref !== "dot") {
    state.dot = false;                    // turning it off brings the bar back
    syncWidth();
  }
  const hide = $("dHudHide");
  if (hide) hide.setAttribute("aria-pressed", state.autoHide ? "true" : "false");
  armIdle();
}

function readAutoHide() {
  try { return localStorage.getItem(AUTOHIDE_KEY) === "1"; }
  catch (e) { return false; }
}

/* A note is the one thing allowed to open the bar without being asked: it is
   the case the bar exists for. The bar remembers that IT decided, so when the
   note goes away the bar returns to resting size instead of quietly staying
   open forever -- a widget that creeps wider every day is the defect this car
   is fixing. */
function applyPending(text) {
  const next = text || "";
  // Car HUB-22: the clock is restarted when the ASK changes, not on every
  // paint. `paint()` runs on a 10-second poll, so arming unconditionally would
  // reset the 30-second clock forever and the bar would never fold -- a
  // feature that is present, tested by hand, and dead on arrival.
  const changed = next !== state.pending;
  state.pending = next;
  if (state.pending && !state.open) {
    state.open = true;
    state.dot = false;
    state.autoOpen = true;
  } else if (!state.pending && state.autoOpen) {
    state.autoOpen = false;
    state.open = state.pref === "open";
    state.dot = state.pref === "dot";
  }
  // The clock starts when the ask appears and when it is answered -- never in
  // the middle of it (idleFold refuses to fold while something is pending).
  if (changed) armIdle();
}

function paint(pending, usage) {
  let stateText;
  if (pending) stateText = t("hub.hud.waiting", "Something waits for your nod");
  else if (state.busy) stateText = t("hub.hud.working", "Working");
  else stateText = t("hub.hud.idle", "Not busy");
  $("dHudState").textContent = stateText;

  const cost = usage && usage.today ? money(usage.today.cost, usage) : "—";
  $("dHudCost").textContent = t("hub.hud.today", "today {cost}").replace("{cost}", cost);
  $("dHudDot").className = "dot " + (state.gwOk ? "ok" : "bad");

  const card = $("dNoteCard");
  applyPending(pending);
  if (pending) {
    card.hidden = false;
    $("dNoteTitle").textContent = t("hub.d.note.title", "Something is waiting for your nod");
    $("dNoteLine").textContent = pending;
    if (!state.note) {
      state.note = true;
      window.aidogShell?.hudNote?.(true);
    }
  } else {
    card.hidden = true;
    if (state.note) {
      state.note = false;
      window.aidogShell?.hudNote?.(false);
    }
  }
  // Something that wants a nod earns the open width: a note is worth more room
  // than a number nobody asked for, and it is the one case where the bar is
  // allowed to grow without being asked.
  syncWidth();
}

function followLang(setting) {
  const next = setting || browserLang();
  if (!next || next === state.lang) return;
  state.lang = next;
  loadPack().then(() => {
    applyI18n();
    paint(state.lastPending || "", state.lastUsage || null);
  });
}

async function poll() {
  try {
    const [h, u, c] = await Promise.all([
      api("/api/health").then(readJson).catch(() => ({})),
      api("/api/usage").then(readJson).catch(() => ({})),
      api("/api/control").then(readJson).catch(() => ({})),
    ]);
    state.gwOk = h.status === "ok";
    // Car HUB-10: the bar follows the console's language in the same poll
    // (the health answer carries it); a switch there never needs a restart.
    if (typeof h.language === "string") followLang(h.language);
    state.busy = !!(c && c.stop_seq !== undefined && c.running);
    let pending = "";
    const gate = (c && c.gate) || null;
    if (gate && gate.allowed === false) {
      pending = t("hub.hud.pending.gate", "A step is held at the approval gate.");
    } else {
      const b = (c && c.budget) || null;
      const st = b && b.usd ? b.usd.state : "";
      if (st === "blocked") pending = t("hub.hud.pending.budget", "Today's budget cap is reached.");
    }
    state.lastUsage = u;
    state.lastPending = pending;
    paint(pending, u);
  } catch (e) {
    $("dHudState").textContent = t("hub.hud.offline", "No answer from the console");
    $("dHudDot").className = "dot bad";
  }
}

/* Car HUB-29: the right-click menu. Labels come from the pack; the shell owns
   the native menu because only a native popup can extend outside the 44px HUD
   window. Picks come back as one command string. */
function menuLabels() {
  return {
    title: t("hub.hud.menu.title", "Appearance"),
    modeOpen: t("hub.hud.menu.open", "Full bar"),
    modeRest: t("hub.hud.menu.rest", "Compact bar"),
    modeDot: t("hub.hud.menu.dot", "Square corner dot"),
    autoHideLabel: t("hub.hud.autohide", "Hide to a square after 30 seconds"),
    openConsole: t("hub.hud.menu.console", "Open the console"),
    hideHud: t("hub.hud.menu.hide", "Hide the HUD"),
  };
}

function openHudMenu() {
  const shell = window.aidogShell;
  if (!shell || typeof shell.hudMenu !== "function") return;
  const payload = Object.assign({
    mode: state.pending ? (state.pref || currentMode()) : currentMode(),
    autoHide: state.autoHide,
  }, menuLabels());
  shell.hudMenu(payload);
}

function applyHudCommand(command) {
  const cmd = String(command || "");
  if (cmd.indexOf("mode:") === 0) setMode(cmd.slice(5));
  else if (cmd === "autoHide:toggle") setAutoHide(!state.autoHide);
  else if (cmd === "open-console") window.aidogShell?.openConsole?.();
  else if (cmd === "hide-hud") window.aidogShell?.hideWindow?.();
}

function bind() {
  $("dHudExpand").addEventListener("click", () => window.aidogShell?.expandFromHud?.());
  $("dHudMic").addEventListener("click", () => window.aidogShell?.expandFromHud?.("mic"));
  $("dHudShot").addEventListener("click", () => window.aidogShell?.captureWindow?.());
  // The chevron is the whole "there is more of this bar" story: the text block
  // opens it too, so the target is a third of the bar rather than a 28px box.
  $("dHudMore").addEventListener("click", () => setOpen(!state.open));
  $("dHudState").addEventListener("click", () => setOpen(true));
  // Car HUB-22: the way back. A dot is a deliberate hiding, so a click on it
  // brings back the whole bar (not the resting one): the person came to it.
  $("dHudDotBtn").addEventListener("click", () => {
    state.dot = false;
    setOpen(true);
  });
  $("dHudHide").addEventListener("click", () => setMode("dot"));
  // Car HUB-29: right-click opens the native menu (display modes, auto-hide,
  // console, hide). The words are resolved from the current locale pack every
  // time the menu opens, so a language switch is reflected without a restart.
  document.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    openHudMenu();
  });
  if (window.aidogShell && typeof window.aidogShell.onHudCommand === "function") {
    window.aidogShell.onHudCommand((command) => applyHudCommand(command));
  }
  // Anything a person does with the bar restarts the clock. `pointermove` is
  // passive and cheap: it only re-arms one timer, and it is the honest signal
  // that somebody is reading this corner of the screen right now.
  for (const ev of ["pointerdown", "pointermove", "keydown", "wheel", "focusin"]) {
    document.addEventListener(ev, armIdle, { passive: true });
  }
  $("dNoteBar").addEventListener("click", () => {
    const on = $("dNoteCard").classList.toggle("open");
    $("dNoteBar").setAttribute("aria-expanded", on ? "true" : "false");
    reportSize();
  });
  $("dGo").addEventListener("click", () => window.aidogShell?.openConsole?.());
  $("dLater").addEventListener("click", () => {
    $("dNoteCard").classList.remove("open");
    $("dNoteBar").setAttribute("aria-expanded", "false");
    $("dNoteCard").hidden = true;
    window.aidogShell?.hudNote?.(false);
    state.note = false;
    reportSize();
  });
}

(async function boot() {
  try {
    const s = await readJson(await api("/api/settings"));
    state.lang = (s && s.language) || browserLang();
  } catch (e) { /* keep en */ }
  await loadPack();
  state.autoHide = readAutoHide();
  state.pref = readMode();
  state.open = state.pref === "open";
  state.dot = state.pref === "dot";
  applyI18n();
  bind();
  await poll();
  armIdle();
  setInterval(poll, 10000);
})();
