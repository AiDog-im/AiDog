/* AiDog Desktop — the window's own logic.

   Four layouts (transplanted 1:1 from the approved design), one data layer.
   Everything on screen comes from this machine's own loopback API — the same
   /api/* the console calls. Nothing here invents a reading, and the reply
   modality is decided by the server (the turn's `done` frame carries `speak`),
   never re-derived from settings in the browser.

   Three rules this file keeps:
     1. the transcript is never a live region — a streamed answer mutates once
        per token, so announcements go through ONE sr-only sentence writer;
     2. a tool that produced something never opens a panel or takes focus;
     3. the layout is a choice (settings.desktop.mode), never automatic. */
"use strict";

const TOKEN_KEY = "aidog_token";
/* Same rule as the console: a token travels in an HTTP header and must be
   visible ASCII. Quarantine a stored non-ASCII value at boot so the door
   opens honestly instead of every fetch throwing before it leaves the page. */
function tokenHeaderSafe(tok) {
  return typeof tok === "string" && tok.length > 0 && /^[\x21-\x7e]+$/.test(tok);
}
(function quarantineBadStoredToken() {
  try {
    const raw = localStorage.getItem(TOKEN_KEY);
    if (!raw) return;
    const trimmed = String(raw).trim();
    if (tokenHeaderSafe(trimmed)) {
      if (trimmed !== raw) localStorage.setItem(TOKEN_KEY, trimmed);
      return;
    }
    localStorage.setItem(TOKEN_KEY + "_bad", raw);
    localStorage.removeItem(TOKEN_KEY);
  } catch (e) { /* private mode / storage disabled: nothing to clean */ }
})();
const MODE_KEY = "aidog_desktop_mode";
// Car HUB-7: a display choice, not a product setting -- it belongs to this
// window (localStorage), never to settings.json and never to the console.
const VOICE_TEXT_KEY = "aidog_voice_text";
/* Car HUB-19: the layout decision lives in layout.js (pure, node-tested).
   The fallback list below keeps an older cached app.js working if that file
   is missing, but it is never the decision-maker when the module is there. */
const LAYOUT = (typeof window !== "undefined" && window.AidogLayout) || null;
const MODES = (LAYOUT && LAYOUT.MODES) || ["presence", "cockpit", "deck", "studio"];
// Car VOICE-1: the ears. A plain script (voice.js) so the timing can be
// tested by node without Electron; absent here means the window records the
// old two-press way rather than not recording at all.
const EARS = (typeof window !== "undefined" && window.aidogVoice) || null;
const $ = (id) => document.getElementById(id);
// Car HUB-9: a display choice about the first-run steps, not a product
// setting -- localStorage, like the voice-text toggle (HUB-7).
const FIRST_KEY = "aidog_first_steps";

/* Car HUB-9: the window speaks the person's language BEFORE they touch
   anything. Precedence: settings.language (the shared server fact, set from
   either window or the phone) > this browser's own language > en. The packs
   that ship are en + zh, so a zh tag means zh and everything else means en.
   Nothing is written here: only an explicit click in Settings posts it. */
function browserLang() {
  const tags = (Array.isArray(navigator.languages) && navigator.languages.length)
    ? navigator.languages : [navigator.language || ""];
  for (const tag of tags) { if (/^zh\b/i.test(String(tag || ""))) return "zh"; }
  return "en";
}

const state = {
  dict: {},
  lang: "en",
  settings: {},
  status: {},
  control: {},
  usage: {},
  voice: null,
  // Car V-6: what the eyes can do on this machine (capability only, no
  // content). Asked once at boot so the palette can offer "what is under my
  // pointer?" exactly when the answer could be real.
  eyes: { enabled: false, available: false },
  sessions: [],
  cron: [],
  shot: "",
  mode: "presence",
  busy: false,
  startedAt: 0,
  elapsed: 0,
  tools: [],
  history: [],
  // A turn number: a boot-time history read that lands after a turn has
  // finished must not overwrite the transcript that turn just wrote.
  turnGen: 0,
  live: "",
  // Car HUB-22: the words in the presence layout's reading block, kept as the
  // LAST string painted so a repaint that changes nothing cannot throw the
  // reader back to the top of a long answer.
  words: "",
  abort: null,
  recorder: null,
  chunks: [],
  // Car VOICE-1: the microphone's own plumbing -- the analyser that decides
  // when a sentence ended, and its 50 ms tick. One recording at a time.
  vad: null,
  tick: null,
  stream: null,
  actx: null,
  micWanted: false,
  speaking: false,
  audio: null,
  voiceMode: false,
  paused: false,
  pending: "",
  drawerTab: "tools",
  drawerOff: false,
  canvas: "split",
  row: null,
  fileSel: "",
  pal: { open: false, items: [], i: 0 },
  doorReason: "",
  consoleRepo: "",
  tokenRecipe: null,
  // /api/setup token_set: presence only, never a value (HUB-9 door note).
  tokenSet: null,
  // /api/setup model_endpoint.state, the first step's own word (HUB-9).
  setupReady: null,
  // Car ANNOUNCE-1: the newest release the console can see, and whether this
  // person has already closed its note. `updDismissedNow` is only the
  // in-session copy for a write that could not be saved.
  version: {},
  // Realtime half-duplex voice session (P2 voice car): id + event cursor.
  voiceSessionId: "",
  voiceSessionSeq: 0,
  voiceApproval: null,
  voiceApprovalTimer: null,
  voiceApprovalFocus: null,
  // Full-duplex voice polish: continuous barge handoff, queued speech, and a
  // spoken sentence queued while the previous turn is still winding down.
  bargeHandoff: false,
  queuedVoice: null,
  thinkMonitor: null,
  // The Desktop shell's own version (runner exe/app), distinct from the
  // local console's product version in state.status.version.
  shellVersion: "",
  stack: null,
  updDismissedNow: null,
  updRunning: false,
  updStatus: "",
  updStatusErr: false,
  updAutoTried: false,
  updPercent: null,
  autoUpdateTimer: null,
  autoUpdateBackoff: 0,
};

/* ------------------------------------------------------------------ i18n */
function t(key, fallback) {
  const v = state.dict[key];
  return v === undefined || v === "" ? (fallback === undefined ? key : fallback) : v;
}

function applyI18n() {
  for (const el of document.querySelectorAll("[data-i18n]")) {
    el.textContent = t(el.dataset.i18n, el.textContent);
  }
  // Car HUB-23: the layout chips are BUILT from the pack, so they are repainted
  // whenever the words arrive. The first boot painted them before the
  // dictionary did, and four chips read `presence` / `cockpit` / ... -- the
  // keys, not the names -- until the next click.
  paintLayouts();
  for (const el of document.querySelectorAll("[data-i18n-ph]")) {
    el.placeholder = t(el.dataset.i18nPh, el.placeholder);
  }
  for (const el of document.querySelectorAll("[data-i18n-t]")) {
    el.title = t(el.dataset.i18nT, el.title);
  }
  // Car I18N-1: the window's ARTICULATED names follow the same language. The
  // orb carried `data-i18n-aria` and nothing read it, so a zh window showed
  // Chinese on screen and announced "Talk by voice" to a screen reader — one
  // surface in two languages is a half-translated window, and the half a
  // blind person hears is the half that matters most.
  for (const el of document.querySelectorAll("[data-i18n-aria]")) {
    const name = t(el.dataset.i18nAria, el.getAttribute("aria-label") || "");
    if (name) el.setAttribute("aria-label", name);
  }
  document.documentElement.lang = state.lang;
  trayLangSync();
  paintStackAlert();
}

/* Car HUB-28/29: the tray and the HUD's menu words come from the same locale
   pack as the window. The console page already handed its labels to the shell;
   the Desktop page and the HUD must do the same or a Chinese Desktop keeps an
   English tray. */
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
  } catch (e) { /* a browser, or an older shell: stay quiet */ }
}

async function loadPack() {
  try {
    const res = await fetch("/static/i18n/" + state.lang + ".json");
    state.dict = res.ok ? await res.json() : {};
  } catch (e) {
    state.dict = {};
  }
}

/* ------------------------------------------------------------------- api */
async function api(path, opts) {
  const o = Object.assign({ headers: {} }, opts || {});
  const tok = localStorage.getItem(TOKEN_KEY) || "";
  if (tok) o.headers.Authorization = "Bearer " + tok;
  if (o.json !== undefined) {
    o.method = o.method || "POST";
    o.headers["Content-Type"] = "application/json";
    o.body = JSON.stringify(o.json);
    delete o.json;
  }
  const res = await fetch(path, o);
  if (res.status === 401) {
    const err = new Error("unauthorized");
    err.code = 401;
    throw err;
  }
  return res;
}

async function readJson(res) {
  try {
    return await res.json();
  } catch (e) {
    return {};
  }
}

/* ---------------------------------------------------------------- output */
function toast(msg) {
  const el = $("bToast");
  if (!el) return;
  el.textContent = msg;
  el.classList.add("on");
  clearTimeout(toast._t);
  toast._t = setTimeout(() => el.classList.remove("on"), 3200);
}

function announce(msg) {
  const el = $("announce");
  el.textContent = "";            // unchanged text is silence, so clear first
  requestAnimationFrame(() => { el.textContent = msg; });
}

function announceAlert(msg) {
  const el = $("announceAlert");
  el.textContent = "";
  requestAnimationFrame(() => { el.textContent = msg; });
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtInt(n) {
  return Number(n || 0).toLocaleString(state.lang === "zh" ? "zh-CN" : "en-US");
}

/* money lives in CNY on this machine; the usage read carries the display rate */
function money(cny) {
  const d = (state.usage && state.usage.display) || null;
  const symbol = (d && d.symbol) || "$";
  const rate = (d && Number(d.rate_cny_per_unit)) || 0;
  const value = rate > 0 ? Number(cny || 0) / rate : Number(cny || 0);
  const abs = Math.abs(value);
  const digits = abs >= 100 ? 0 : abs >= 10 ? 1 : 2;
  return symbol + value.toFixed(digits);
}

function clock(ts) {
  const d = ts ? new Date(ts) : new Date();
  return String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
}

function ago(sec) {
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return t("hub.ago.now", "{n}s").replace("{n}", s);
  if (s < 3600) return t("hub.ago.min", "{n}m").replace("{n}", Math.floor(s / 60));
  if (s < 86400) return t("hub.ago.hour", "{n}h").replace("{n}", Math.floor(s / 3600));
  return t("hub.ago.day", "{n}d").replace("{n}", Math.floor(s / 86400));
}

function pct(used, cap) {
  const u = Number(used) || 0;
  const c = Number(cap) || 0;
  if (c <= 0) return 0;
  return Math.min(100, Math.max(0, Math.round((u / c) * 100)));
}

/* Car HUB-4: the tool frame carries three numbers (ms / chars / lines), never
   the result text — a tool's answer can hold a secret, a machine path or a
   customer record. These two render those numbers as a duration and a size. */
function durMs(ms) {
  // A number we do not have is not a number we can print: an older frame (or
  // a tool that reports no timing) must stay silent, never read as "0ms".
  if (ms === null || ms === undefined || ms === "") return "";
  const n = Number(ms);
  if (!Number.isFinite(n) || n < 0) return "";
  return n >= 1000 ? (n / 1000).toFixed(1) + "s" : n + "ms";
}

function sizeLabel(chars) {
  if (chars === null || chars === undefined || chars === "") return "";
  const n = Number(chars);
  if (!Number.isFinite(n) || n <= 0) return "";
  return n >= 1024 ? (n / 1024).toFixed(1) + " kB" : n + " B";
}

/* What the card can say about a result it never saw: how big it was, and how
   many lines. `detail` (when a tool provides it) always wins over this. */
function toolSize(x) {
  const size = sizeLabel(x.chars);
  const lines = Number(x.lines) > 0 ? t("hub.tool.lines", "{n} lines").replace("{n}", String(x.lines)) : "";
  return [lines, size].filter(Boolean).join(" · ");
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  const saved = localStorage.getItem(MODE_KEY) || "";
  // The first paint uses this machine's memory (settings are still flying);
  // the settings read below re-decides, and the console's word wins.
  state.mode = MODES.includes(saved) ? saved : "presence";
  applyMode(state.mode);

  try {
    state.settings = await readJson(await api("/api/settings"));
  } catch (e) {
    state.settings = {};
  }
  state.lang = state.settings.language || browserLang();
  applyStoredMode(state.settings);

  await loadPack();
  applyI18n();
  bind();
  await loadShellInfo();
  paintStatic();
  paintVoiceMode(); // HUB-7: restore "listen only" before the first paint

  await refreshAll();
  loadEyes();             // V-6: capability only; the palette row follows it
  loadConsoleFacts();     // HUB-8: only used to name the key file on the door
  paintAll();
  paintSettingsAuto();
  loadAutoStartDesktop();

  /* Car VOICE-1: a person who chose voice mode keeps it. Restored AFTER the
     capability read (loadVoice), because a build that cannot hear must land
     on text instead of opening a dead microphone; `persist:false` keeps this
     read from writing the value it just read. */
  /* Car HUB-30: a remembered voice mode alone never re-opens the microphone.
     `desktop.auto_listen` is the explicit, default-OFF switch for hands-free
     listening at launch; without it the window stays in text mode so ambient
     sound can never turn into model calls/tokens on its own. */
  const dcfg = state.settings.desktop || {};
  const lastInput = dcfg.input;
  const autoListen = dcfg.auto_listen === true;
  if (lastInput === "voice" && autoListen && !micBlocked()) {
    setVoiceMode(true, { quiet: true, listen: true, persist: false });
  }

  /* Car HUB-9: a first open has no key, and the old window painted an empty
     connected scene -- the door only appeared after the person typed
     something and the turn came back 401. Ask the question on the first
     screen instead: a stored key that gets refused still opens the door from
     the 401 paths below (same door, different sentence). */
  if (!localStorage.getItem(TOKEN_KEY)) openDoor("");

  const every = Math.max(5, Number(state.settings.refresh_sec) || 10) * 1000;
  setInterval(refreshCore, every);
  setInterval(refreshLists, 30000);
  setInterval(paintClock, 20000);
  maybeAutoUpdateDesktop();
  scheduleAutoUpdateNext(autoUpdateHours() * 3600000);
  // Car STACK-1: a Desktop launch after a reboot gets the whole local stack
  // back automatically (chat service + watchdog), not just the console URL.
  if (window.aidogShell && localStorage.getItem(TOKEN_KEY)) {
    setTimeout(() => { void activateStack(true); }, 1400);
  }
}

function paintStatic() {
  // The footer stamp names the Desktop shell the person actually launched.
  // The local console/product version is still in the tooltip and Settings
  // row, so an in-flight folder update can never look like a wrong app.
  const shellV = state.shellVersion || "";
  const consoleV = (state.status && state.status.version) || "";
  const v = shellV || consoleV;
  if ($("aVer")) {
    $("aVer").textContent = v ? "v" + v : "";
    $("aVer").title = (shellV && consoleV && shellV !== consoleV)
      ? ("Desktop v" + shellV + " \u00b7 console v" + consoleV) : "";
  }
  paintSettingsVersion();
  paintVersion();
}

async function loadShellInfo() {
  const sh = window.aidogShell;
  if (!sh || typeof sh.getVersion !== "function") return "";
  try {
    const r = await sh.getVersion();
    const v = (typeof r === "string") ? r : ((r && r.version) || "");
    if (v) state.shellVersion = String(v).trim();
  } catch (e) { /* optional bridge method (older shells) */ }
  return state.shellVersion;
}

function verParts(v) {
  const m = String(v || "").replace(/^v/, "").match(/\d+/g) || [];
  return m.slice(0, 3).map(Number);
}

function shellIsOlder(latest) {
  const a = verParts(latest), b = verParts(state.shellVersion);
  if (!a.length || !b.length) return false;
  for (let i = 0; i < 3; i += 1) {
    const p = a[i] || 0, q = b[i] || 0;
    if (p !== q) return p > q;
  }
  return false;
}

async function runShellOnlyUpdate(want, auto) {
  const shell = window.aidogShell;
  const v = String(want || "").trim();
  if (!shell || typeof shell.selfUpdate !== "function" || !v) return false;
  if (state.updRunning) return false;
  state.updRunning = true;
  paintUpdAction();
  const start = t("upd.shellOnlyStart",
    "updating the Desktop app to v{v}\u2026").replace("{v}", v);
  setUpdStatus(start, false);
  if (auto) toast(start);
  try {
    const res = await shell.selfUpdate({ version: v });
    state.updRunning = false;
    paintUpdAction();
    if (res && res.ok && res.restarting) {
      const done = t("upd.shellOnlyDone",
        "Desktop updated \u2014 restarting into v{v}\u2026").replace("{v}", v);
      setUpdStatus(done, false);
      if (auto) toast(done);
      return true;
    }
    if (res && res.skipped) return false;
    const why = String((res && res.error) || "error").slice(0, 120);
    const msg = t("upd.shellOnlyFail",
      "could not update the Desktop app: {e}").replace("{e}", why);
    setUpdStatus(msg, true);
    if (auto) toast(msg);
  } catch (e) {
    state.updRunning = false;
    paintUpdAction();
    const msg = t("upd.shellOnlyFail",
      "could not update the Desktop app: {e}").replace(
        "{e}", String(e && e.message ? e.message : e).slice(0, 120));
    setUpdStatus(msg, true);
    if (auto) toast(msg);
  }
  return false;
}

/* Car ANNOUNCE-1: "a new release exists" belongs in the window too — it used
   to exist only in the console, so somebody who lives in this window could
   run a months-old build without ever being told. Two rules:
     1. the news is a CHIP beside the version stamp (this is a place people
        talk), and it opens the note;
     2. a dismissed release stays dismissed — the word comes from
        settings.update.dismissed, the same fact the console writes, so a
        person who read it once is not told twice.
   Acting on the release stays in the console: this window SHOWS, it does not
   fast-forward a git tree. */
function paintVersion() {
  const btn = $("aUpd");
  if (!btn) return;
  const v = state.version || {};
  const latest = v.update_available === true ? String(v.latest || "") : "";
  const saved = ((state.settings || {}).update || {}).dismissed || "";
  const show = !!latest && saved !== latest && state.updDismissedNow !== latest;
  btn.hidden = !show;
  if (show) {
    btn.textContent = t("hub.upd.chip", "v{v} is out").replace("{v}", latest);
    btn.title = t("hub.upd.tip", "read what changed");
  }
}

function updPicked() {
  const lib = window.AidogNotes;
  const lang = String(state.lang || "en");
  if (!lib) return { text: (state.version || {}).notes || "", englishOnly: false };
  return lib.pick(state.version, lang);
}

function openUpdPanel() {
  const panel = $("updPanel");
  if (!panel) return;
  const v = state.version || {};
  const picked = updPicked();
  $("updPanelTitle").textContent =
    t("upd.notesTitle", "what changed in v{v}").replace("{v}", String(v.latest || ""));
  $("updPanelDate").textContent = v.date
    ? t("upd.notesDate", "released {d}").replace("{d}", String(v.date)) : "";
  const langEl = $("updPanelLang");
  langEl.hidden = !picked.englishOnly;
  langEl.textContent = picked.englishOnly
    ? t("upd.englishOnly", "English only — this release was published without Chinese notes.")
    : "";
  const body = $("updPanelBody");
  body.textContent = "";
  const blocks = window.AidogNotes ? window.AidogNotes.toBlocks(picked.text) : [];
  if (!blocks.length) {
    const p = document.createElement("p");
    p.textContent = t("upd.notesEmpty", "this release carries no notes");
    body.appendChild(p);
  }
  let list = null;
  for (const b of blocks) {
    if (b.kind === "h") {
      const h = document.createElement("h3");
      h.textContent = b.text;
      body.appendChild(h);
      list = null;
    } else if (b.kind === "li") {
      if (!list) { list = document.createElement("ul"); body.appendChild(list); }
      const li = document.createElement("li");
      li.textContent = b.text;
      list.appendChild(li);
    } else {
      const p = document.createElement("p");
      p.textContent = b.text;
      body.appendChild(p);
      list = null;
    }
  }
  panel.hidden = false;
  paintUpdAction();
  const got = $("updPanelGot");
  if (got) got.focus();
}

function closeUpdPanel() {
  const panel = $("updPanel");
  if (panel) panel.hidden = true;
  const btn = $("aUpd");
  if (btn) { try { btn.focus(); } catch (e) { /* focus is optional */ } }
}

/* Car HUB-29: a found update is now an UPGRADE, not only a note. The button
   calls the same server routes the console uses: `apply` on a git checkout,
   `stage` on a portable folder (prepares the newest folder beside this one
   with state/ and secrets.env carried over). Progress comes from the same
   version read the console polls; only the server owns the verdict. */
function setUpdStatus(text, isErr) {
  state.updStatus = String(text || "");
  state.updStatusErr = !!isErr;
  const el = $("updPanelStatus");
  if (!el) return;
  el.textContent = state.updStatus;
  el.className = "upd-status" + (state.updStatusErr ? " err" : "");
  el.hidden = !state.updStatus;
}

function paintUpdAction() {
  const btn = $("updPanelUpdate");
  if (!btn) return;
  const v = state.version || {};
  const avail = v.update_available === true;
  btn.hidden = !avail;
  btn.disabled = !!state.updRunning;
  if (!avail) return;
  if (state.updRunning) btn.textContent = t("hub.upd.working", "Updating…");
  else btn.textContent = t("upd.apply", "UPDATE NOW");
  const st = $("updPanelStatus");
  if (st) {
    st.textContent = state.updStatus;
    st.className = "upd-status" + (state.updStatusErr ? " err" : "");
    st.hidden = !state.updStatus;
  }
}

function setUpdProgress(pct) {
  state.updPercent = (typeof pct === "number" && isFinite(pct))
    ? Math.max(0, Math.min(100, Math.round(pct))) : null;
  const bar = $("updPanelBar");
  const fill = $("updPanelBarFill");
  if (!bar || !fill) return;
  bar.hidden = state.updPercent === null;
  fill.style.width = (state.updPercent === null ? 0 : state.updPercent) + "%";
  if (state.updPercent === null) bar.removeAttribute("aria-valuenow");
  else bar.setAttribute("aria-valuenow", String(state.updPercent));
}

function stopUpdPoll() {
  if (state.updPollTimer) clearInterval(state.updPollTimer);
  state.updPollTimer = null;
  state.updRunning = false;
  paintUpdAction();
}

function stageLineDesktop(st) {
  const done = st && typeof st.bytes === "number" ? st.bytes : null;
  const total = st && typeof st.total === "number" && st.total > 0 ? st.total : null;
  const mb = (n) => (n / 1048576).toFixed(1);
  if (done === null) return t("upd.staging", "preparing the new folder — downloading it and moving your things across; this can take a few minutes. Keep this page open.");
  if (total === null) return t("upd.stageBytes", "downloading the new folder — {done} MB so far; this release does not say how big it is.").replace("{done}", mb(done));
  const p = Math.min(100, Math.round(done * 100 / total));
  return t("upd.stagePct", "downloading the new folder — {done} of {total} MB ({pct}%)").replace("{done}", mb(done)).replace("{total}", mb(total)).replace("{pct}", String(p));
}

function shellUpdateLine(p) {
  const bytes = Number(p.bytes || 0);
  const total = Number(p.total || 0);
  const mb = (n) => (n / 1048576).toFixed(1);
  if (p.phase === "shell-download") {
    if (total > 0) {
      const pct = Number.isFinite(Number(p.percent))
        ? Number(p.percent) : Math.min(100, Math.round(bytes * 100 / total));
      return t("upd.shellDownload",
               "downloading the new Desktop app — {pct}% ({done} MB of {total} MB)")
        .replace("{pct}", String(pct)).replace("{done}", mb(bytes))
        .replace("{total}", mb(total));
    }
    return t("upd.shellDownloadBytes",
             "downloading the new Desktop app — {done} MB so far")
      .replace("{done}", mb(bytes));
  }
  if (p.phase === "shell-install") {
    return t("upd.shellInstall", "installing the new Desktop app…");
  }
  if (p.phase === "shell-restart") {
    return t("upd.shellRestart", "restarting Desktop into the new version…");
  }
  return "";
}

function paintShellUpdateProgress(p) {
  if (!p || typeof p !== "object") return;
  if (p.phase === "shell-error") {
    setUpdStatus(t("upd.shellFail",
      "product updated, but the Desktop shell could not update: {e}")
      .replace("{e}", String(p.error || "error").slice(0, 120)), true);
    return;
  }
  const line = shellUpdateLine(p);
  if (!line) return;
  const pct = p.phase === "shell-download"
    ? (typeof p.percent === "number" ? p.percent
       : (Number(p.total) > 0 ? Math.min(100, Math.round(Number(p.bytes || 0) * 100 / Number(p.total))) : null))
    : (p.phase === "shell-install" ? 96 : 100);
  setUpdProgress(pct);
  setUpdStatus(line, false);
  if (state.updRunning) toast(line);
}

async function runUpdateFlow(auto) {
  if (state.updRunning) return;
  const v = state.version || {};
  if (v.update_available !== true) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (!auto) setUpdStatus(t("save.needToken", "token required"), true);
    return;
  }
  const folder = v.self_update === false;
  const want = String(v.latest || "");
  const from = String(v.installed || "");
  state.updRunning = true;
  paintUpdAction();
  const say = (text, isErr, pct) => {
    if (pct !== undefined) setUpdProgress(pct);
    setUpdStatus(text, !!isErr);
    if (auto) toast(text);
  };
  say(auto ? t("upd.autoStarting", "updating to v{v} in the background…")
      .replace("{v}", want)
      : (folder
          ? t("upd.staging", "preparing the new folder — downloading it and moving your things across; this can take a few minutes. Keep this page open.")
          : t("upd.applying", "applying update — the console may restart while it runs; keep this page open")),
      false, auto ? null : (folder ? 0 : null));

  const post = async (path) => {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json",
        "Authorization": "Bearer " + token },
      body: "{}",
    });
    return res;
  };
  const fail = (msg, err) => {
    state.updRunning = false; paintUpdAction();
    setUpdProgress(null);
    setUpdStatus(msg, !!err);
    if (auto) {
      toast(msg);
      scheduleAutoUpdateNext(15 * 60 * 1000);
    }
  };

  try {
    if (folder) {
      const res = await post("/api/update/stage");
      if (res.status === 401) {
        fail(t("save.badToken", "401 · that token was refused"), true);
        return;
      }
      if (res.status === 409) {
        if (auto) { state.updRunning = false; paintUpdAction(); setUpdProgress(null); scheduleAutoUpdateNext(5 * 60 * 1000); return; }
        fail(t("upd.busy", "another update is already running — try again in a moment"), true);
        return;
      }
      if (!res.ok) {
        fail(t("upd.stageFail", "the new folder could not be prepared — open the download page and take it by hand."), true);
        return;
      }
    } else {
      const res = await post("/api/update/apply");
      if (res.status === 401) {
        fail(t("save.badToken", "401 · that token was refused"), true);
        return;
      }
      if (res.status === 409) {
        if (auto) { state.updRunning = false; paintUpdAction(); setUpdProgress(null); scheduleAutoUpdateNext(5 * 60 * 1000); return; }
        fail(t("upd.busy", "another update is already running — try again in a moment"), true);
        return;
      }
      if (!res.ok) {
        fail(t("upd.applyFail", "apply failed: {e}")
          .replace("{e}", t("err.network", "cannot reach the local console")), true);
        return;
      }
    }
  } catch (e) {
    fail(folder
      ? t("upd.stageFail", "the new folder could not be prepared — open the download page and take it by hand.")
      : t("upd.applyFail", "apply failed: {e}")
          .replace("{e}", t("err.network", "cannot reach the local console")), true);
    return;
  }

  const startedAt = Date.now();
  const deadline = Date.now() + (folder ? 30 * 60 * 1000 : 180000);
  const activateDeadline = Date.now() + 180000;
  let activated = false;
  let activatingStarted = 0;
  while (Date.now() < deadline) {
    await new Promise((r) => setTimeout(r, folder ? 2000 : 3000));
    let doc = null;
    try {
      const r = await fetch("/api/version?fresh=1");
      if (r.ok) doc = await r.json();
    } catch (e) { doc = null; }
    if (!doc || typeof doc !== "object") {
      // console restarting during apply/activation: keep waiting honestly
      if (activated && Date.now() > activateDeadline) {
        fail(t("upd.stageActivateFail",
          "the new version was prepared but could not be switched in — reopen the app and try again"), true);
        return;
      }
      continue;
    }
    if (!folder) {
      const changed = String(doc.installed || "") !== "" &&
        String(doc.installed) !== from;
      if (changed) {
        state.version = doc;
        return await finishProductUpdate(want, auto, from);
      }
      if (Date.now() > deadline) break;
      continue;
    }
    if (!activated) {
      if (doc.staging) {
        const done = Number(doc.staging.bytes || 0);
        const total = Number(doc.staging.total || 0);
        const pct = total > 0 ? Math.min(90, Math.round(done * 100 / total) * 0.9)
                              : 0;
        say(stageLineDesktop(doc.staging), false, pct);
      }
      if (doc.staged && doc.staged.state === "failed") {
        fail(t("upd.stageFail", "the new folder could not be prepared — open the download page and take it by hand."), true);
        return;
      }
      const ready = doc.staged && doc.staged.version === want &&
        doc.staged.state !== "failed";
      if (ready) {
        activatingStarted = Date.now();
        say(t("upd.activating", "installing the new version — restarting the console…"), false, 92);
        activated = true;
        try {
          const res = await post("/api/update/activate");
          if (res.status === 401) {
            fail(t("save.badToken", "401 · that token was refused"), true);
            return;
          }
          if (res.status === 409) {
            fail(t("upd.stageActivateFail",
              "the new version was prepared but could not be switched in — reopen the app and try again"), true);
            return;
          }
        } catch (e) {
          // the console may close the socket as it exits; activation can
          // still be in progress, so keep polling for the new version
        }
      } else if (!doc.staging && !doc.staged && Date.now() - startedAt > 8000) {
        fail(t("upd.stageFail", "the update could not finish — see the message above, or open the download page."), true);
        return;
      }
      continue;
    }
    // activated: wait for the new console version to answer
    if (String(doc.installed || "") === want) {
      state.version = doc;
      return await finishProductUpdate(want, auto, from);
    }
    if (Date.now() - activatingStarted > 180000) {
      fail(t("upd.stageActivateFail",
        "the new version was prepared but could not be switched in — reopen the app and try again"), true);
      return;
    }
  }
  fail(folder
    ? t("upd.stageFail", "the new folder could not be prepared — open the download page and take it by hand.")
    : t("upd.applyUnknown", "the update never reported back — check data/update_apply.log or the terminal"), true);
}

async function finishProductUpdate(want, auto, from) {
  setUpdProgress(100);
  setUpdStatus(t("upd.applied", "update applied — v{v} is running")
    .replace("{v}", want), false);
  if (auto) toast(t("upd.applied", "update applied — v{v} is running").replace("{v}", want));
  paintVersion();
  state.updRunning = false;
  paintUpdAction();
  try { localStorage.removeItem("aidog_upd_dismissed_session"); } catch (e) {}
  const shell = window.aidogShell;
  if (shell && typeof shell.selfUpdate === "function") {
    try {
      const res = await shell.selfUpdate({ version: want });
      if (res && res.ok && res.restarting) {
        setUpdStatus(t("upd.shellRestart", "restarting Desktop into the new version…"), false);
        setTimeout(() => { try { location.reload(); } catch (e) {} }, 1200);
        return;
      }
      if (res && res.error) {
        setUpdStatus(t("upd.shellFail",
          "product updated, but the Desktop shell could not update: {e}")
          .replace("{e}", String(res.error).slice(0, 120)), true);
        setTimeout(() => { try { location.reload(); } catch (e) {} }, 4000);
        return;
      }
      // skipped (already newest shell / unsupported platform): reload product
      setTimeout(() => { try { location.reload(); } catch (e) {} }, 1200);
      return;
    } catch (e) {
      setUpdStatus(t("upd.shellFail",
        "product updated, but the Desktop shell could not update: {e}")
        .replace("{e}", String(e).slice(0, 120)), true);
      setTimeout(() => { try { location.reload(); } catch (e2) {} }, 4000);
      return;
    }
  }
  setTimeout(() => { try { location.reload(); } catch (e) {} }, 1500);
}

async function updApplyFromPanel() {
  await runUpdateFlow(false);
}

function autoUpdateHours() {
  const n = Number(((state.settings || {}).update || {}).interval_hours);
  return (Number.isFinite(n) && n >= 1 && n <= 24) ? Math.round(n) : 6;
}

function autoUpdateIdle() {
  if (state.busy) return false;
  if (state.recorder && state.recorder.state === "recording") return false;
  if (typeof isListening === "function" && isListening()) return false;
  return true;
}

function scheduleAutoUpdateNext(ms) {
  if (state.autoUpdateTimer) clearTimeout(state.autoUpdateTimer);
  state.autoUpdateTimer = setTimeout(() => {
    state.autoUpdateTimer = null;
    void autoUpdateCheck();
  }, Math.max(1000, Number(ms) || 3600000));
}

async function autoUpdateCheck() {
  const u = (state.settings && state.settings.update) || {};
  const intervalMs = autoUpdateHours() * 3600000;
  if (u.auto !== true) return;
  if (state.updRunning) { scheduleAutoUpdateNext(60000); return; }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { scheduleAutoUpdateNext(intervalMs); return; }
  if (!autoUpdateIdle()) { scheduleAutoUpdateNext(10 * 60 * 1000); return; }
  try {
    const res = await fetch("/api/version?fresh=1", {
      headers: { "Authorization": "Bearer " + token },
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
    const d = await res.json();
    if (!d || typeof d !== "object") throw new Error("bad payload");
    state.version = d;
    paintStatic();
    if (d.update_available === true) {
      state.autoUpdateBackoff = 0;
      await runUpdateFlow(true);
      return;
    }
    if (shellIsOlder(d.latest)) {
      state.autoUpdateBackoff = 0;
      const started = await runShellOnlyUpdate(d.latest, true);
      if (!started) scheduleAutoUpdateNext(intervalMs);
      return;
    }
    state.autoUpdateBackoff = 0;
    scheduleAutoUpdateNext(intervalMs);
  } catch (e) {
    const base = Math.min(intervalMs, 15 * 60 * 1000);
    state.autoUpdateBackoff = state.autoUpdateBackoff
      ? Math.min(intervalMs, state.autoUpdateBackoff * 2) : base;
    scheduleAutoUpdateNext(state.autoUpdateBackoff);
  }
}

function maybeAutoUpdateDesktop() {
  if (state.updAutoTried) return;
  state.updAutoTried = true;
  const u = (state.settings && state.settings.update) || {};
  if (u.auto !== true) return;
  if (!localStorage.getItem(TOKEN_KEY)) return;
  if (state.version && state.version.update_available === true) {
    void runUpdateFlow(true);
    return;
  }
  if (state.version && shellIsOlder(state.version.latest)) {
    void runShellOnlyUpdate(state.version.latest, true);
  }
}

/* Closing the note here means "I have read this release" — written down where
   the console can read it too (settings.update.dismissed). A write that fails
   still closes the panel and keeps the chip away for this session, and says
   so: pretending the choice was saved would bring it back silently. */
async function updDismiss() {
  const latest = String((state.version || {}).latest || "");
  closeUpdPanel();
  if (!latest) { paintVersion(); return; }
  if (!localStorage.getItem(TOKEN_KEY)) {
    // The door owns this window: nothing can be written yet, so the chip comes
    // back next launch rather than pretending the choice was stored.
    state.updDismissedNow = latest;
    paintVersion();
    return;
  }
  try {
    await api("/api/settings", { method: "POST",
                                  json: { update: { dismissed: latest } } });
    state.settings.update = Object.assign({}, state.settings.update || {},
                                          { dismissed: latest });
    state.updDismissedNow = latest;
    paintVersion();
  } catch (e) {
    // The choice was NOT saved. Putting the chip back is the honest outcome:
    // a silently re-appearing "new version" reads as a bug, not as a memory
    // that failed.
    state.updDismissedNow = null;
    paintVersion();
    announce(t("upd.dismissFail", "hidden for now — this console could not save the choice, so it will show again next time: {e}")
      .replace("{e}", String(e && e.message ? e.message : e).slice(0, 120)));
  }
}

/* ------------------------------------------------------------- data pull */
async function refreshAll() {
  await Promise.allSettled([refreshCore(), refreshLists(), loadHistory(), loadVoice()]);
}

async function refreshCore() {
  let lang = null;
  await Promise.allSettled([
    api("/api/status").then(readJson).then((d) => {
      state.status = d || {};
      // Car HUB-10: the console states its UI language in this same poll, so
      // a person who switches en/zh there sees THIS window change too -- no
      // reload, no second source of truth (the browser's own pick stays the
      // fallback when the console has no setting).
      if (typeof state.status.language === "string") lang = state.status.language;
    }),
    api("/api/control").then(readJson).then((d) => {
      state.control = d || {};
      state.paused = !!state.control.paused;
    }),
    api("/api/usage").then(readJson).then((d) => { state.usage = d || {}; }),
    // Car ANNOUNCE-1: the same version answer the console reads (it is cached
    // server-side for 300s, so this poll costs nothing upstream).
    api("/api/version").then(readJson).then((d) => { state.version = d || {}; }),
    api("/api/stack").then(readJson).then((d) => { state.stack = d || null; }),
  ]);
  if (lang !== null) followLang(lang);
  paintTop();
  paintPresence();
  paintPending();
  paintStackAlert();
  paintSettingsAuto();
}

function paintStackAlert() {
  const bar = $("stackAlert");
  if (!bar) return;
  const d = state.stack;
  const show = !!(d && d.healthy === false);
  bar.hidden = !show;
  if (!show) return;
  const txt = $("stackAlertText");
  if (!txt) return;
  const pending = !!(d.service && d.service.state === "pending");
  txt.textContent = pending
    ? t("act.stackPending", "core is ready; the bot service waits for its Bot Token and allowlist")
    : t("act.stackBanner", "AiDog services are not fully running \u2014 one click restores them");
}

/* The window's language is a VIEW of the console's setting, never a private
   copy: when the setting moves, the window re-reads the pack and repaints.
   Only a real change does work, so the poll stays quiet. */
function followLang(setting) {
  const next = setting || browserLang();
  if (!next || next === state.lang) return;
  state.lang = next;
  if (state.settings) state.settings.language = setting;
  loadPack().then(() => {
    applyI18n();
    paintAll();
  });
}

async function refreshLists() {
  await Promise.allSettled([
    api("/api/sessions?limit=40").then(readJson).then((d) => {
      state.sessions = Array.isArray(d.sessions) ? d.sessions : [];
    }),
    api("/api/cron").then(readJson).then((d) => {
      state.cron = Array.isArray(d.jobs) ? d.jobs : [];
    }),
  ]);
  paintRail();
  paintStudioRail();
  paintPending();
}

async function loadHistory() {
  const gen = state.turnGen;
  try {
    const d = await readJson(await api("/api/chat/history?limit=60"));
    if (state.turnGen !== gen) return;  // a turn landed while this read flew
    state.history = Array.isArray(d.messages) ? d.messages : [];
  } catch (e) {
    if (state.turnGen !== gen) return;
    state.history = [];
  }
  paintThreads();
}

/* Why the microphone cannot work in THIS build, as a copy key, or "" when it
   can. Two different facts: no recorder in the window (Chromium) and no
   speech engine on the console (a green build ships no faster-whisper). The
   second one is the console's own answer — /api/voice -> stt — never a guess
   made by the window. */
function micBlocked() {
  // The install decides first: a console without an engine can never turn
  // speech into text, whatever this window is capable of. The window's own
  // recorder is the second question (a bare Chromium always has one).
  if (state.voice && state.voice.stt === false) return "hub.mic.absent";
  if (!(navigator.mediaDevices && window.MediaRecorder)) return "hub.mic.recorder";
  return "";
}

async function loadVoice() {
  try {
    state.voice = await readJson(await api("/api/voice"));
  } catch (e) {
    state.voice = null;
  }
  paintMics();
}

/* The microphone's two states, drawn from facts already in hand. Split from
   `loadVoice` on purpose: when a recording comes back "unavailable" the
   evidence is THIS turn, and the console's cached capability answer may still
   say otherwise for up to a minute. */
function paintMics() {
  const blocked = micBlocked();
  const gone = blocked === "hub.mic.recorder";
  for (const id of ["aMic", "bMic", "cMic", "dMic"]) {
    const el = $(id);
    if (!el) continue;
    el.hidden = gone;
    el.disabled = !gone && !!blocked;
    if (blocked) el.setAttribute("title", t(blocked, "No speech engine here"));
    else if (el.dataset.micTitle) el.removeAttribute("title");
    if (blocked) el.dataset.micTitle = "1";
    else delete el.dataset.micTitle;
  }
}

/* --------------------------------------------------------------- readings */
function modelName() {
  const mc = state.settings.mycore || {};
  return mc.model || (state.status.config && state.status.config.model_default) || "";
}

function models() {
  const mc = state.settings.mycore || {};
  const rows = Array.isArray(mc.models) ? mc.models.slice() : [];
  if (mc.model && !rows.includes(mc.model)) rows.unshift(mc.model);
  return rows.filter(Boolean);
}

function gatewayUp() {
  const panels = (state.status && state.status.panels) || [];
  const g = panels.find((p) => p && p.id === "gateway");
  if (!g) return false;
  return g.state === "up";
}

function todayCost() {
  return (state.usage && state.usage.today && state.usage.today.cost) || 0;
}

function budgetUsd() {
  const b = (state.control && state.control.budget) || null;
  const usd = (b && b.usd) || null;
  return {
    cap: usd ? Number(usd.limit || 0) : 0,
    used: usd ? Number(usd.used || 0) : 0,
    state: (usd && usd.state) || "off",
  };
}

/* the one thing that waits for a nod, if any (honest: gate and budget only) */
function pendingNote() {
  const gate = (state.control && state.control.gate) || null;
  if (gate && gate.allowed === false) return t("hub.pending.gate", "A step is held at the approval gate.");
  const b = budgetUsd();
  if (b.state === "blocked") return t("hub.pending.budget", "Today's budget cap is reached.");
  if (state.paused) return t("hub.pending.paused", "I am paused and will not start a new turn.");
  return "";
}

function lastAssistant() {
  for (let i = state.history.length - 1; i >= 0; i -= 1) {
    if (state.history[i].role === "assistant" && state.history[i].content) return state.history[i];
  }
  return null;
}

/* "last said" comes from the session list, not from the message rows: the
   history endpoint carries ids and text only, and inventing a timestamp there
   would be a reading we do not have. */
function lastTurnAgo() {
  const s = (state.sessions && state.sessions[0]) || null;
  if (!s || !s.when) return "";
  const secs = Date.now() / 1000 - Number(s.when);
  if (!Number.isFinite(secs) || secs < 0) return "";
  return ago(secs);
}

function isToday(ts) {
  const d = new Date((Number(ts) || 0) * 1000);
  const n = new Date();
  return d.getFullYear() === n.getFullYear() && d.getMonth() === n.getMonth() && d.getDate() === n.getDate();
}

function todaySessions() {
  return state.sessions.filter((s) => isToday(s.when));
}

/* ----------------------------------------------------------------- paint */
function paintAll() {
  paintTop();
  paintPresence();
  paintRail();
  paintStudioRail();
  paintThreads();
  paintDrawer();
  paintStudioInspector();
  paintSettingsAuto();
  paintStackAlert();
}

function paintClock() {
  const c = clock();
  if ($("aTime")) $("aTime").textContent = c;
  if ($("bClock")) $("bClock").textContent = c;
}

function paintTop() {
  paintClock();
  paintStatic();
  const m = modelName();
  if ($("aModelName")) $("aModelName").textContent = m || "—";
  if ($("bModel")) $("bModel").textContent = m || "—";

  const b = budgetUsd();
  const spent = b.used > 0 ? b.used : todayCost();
  const capText = b.cap > 0 ? money(b.cap) : t("hub.noCap", "no cap");
  if ($("aSpent")) $("aSpent").textContent = money(spent);
  if ($("aCap")) $("aCap").textContent = capText;
  if ($("aBar")) $("aBar").style.width = pct(spent, b.cap) + "%";
  if ($("aCost")) {
    $("aCost").title = t("hub.cost.tip", "today {used} of {cap}")
      .replace("{used}", money(spent)).replace("{cap}", capText);
  }
  if ($("bSpent")) $("bSpent").textContent = t("hub.chip.today", "today {cost}").replace("{cost}", money(spent));

  const up = gatewayUp();
  if ($("aGwDot")) $("aGwDot").className = "dot " + (up ? "ok" : "bad");
  if ($("aGateway")) $("aGateway").title = t("hub.gateway.tip", "local gateway on this machine");
  if ($("bGw")) {
    const i = $("bGw").querySelector("i");
    if (i) i.className = up ? "ok" : "bad";
  }
  if ($("bSetGw")) $("bSetGw").textContent = t("hub.localGateway", "local gateway on this machine");
  if ($("bBudgetLine")) {
    $("bBudgetLine").innerHTML = "<b>" + esc(money(spent)) + "</b> / " + esc(capText);
  }
  if ($("bBudgetBar")) $("bBudgetBar").style.width = pct(spent, b.cap) + "%";

  const prof = (state.status && state.status.profile) || "";
  if ($("aWhere")) $("aWhere").textContent = prof || t("hub.a.thisMachine", "this machine");
  if ($("aPart")) $("aPart").textContent = state.paused ? t("hub.paused", "paused") : t("hub.gate.ready", "ready");
}

/* Car HUB-22: an answer, as something a person can READ.

   Markdown noise never reaches this block -- a fence, a `**`, a `#` heading are
   wire format, not writing. What it keeps is the thing the old one-liner threw
   away: the line breaks (paragraphs are how a person reads), the code inside a
   fence (without the fence), and the whole length (the box scrolls).

   `READ_CAP` is not a summary: it is a bound on how much text one window will
   lay out. Past it the block says so in the pack's own words instead of
   silently stopping mid-sentence. */
const READ_CAP = 8000;

function readingText(content) {
  let flat = String(content || "")
    .replace(/\r\n?/g, "\n")
    .replace(/```[a-zA-Z0-9_+.#-]*[ \t]*\n?/g, "")   // fences, keep the code
    .replace(/`{1,3}/g, "")
    .replace(/^[ \t]{0,3}#{1,6}[ \t]+/gm, "")          // headings
    .replace(/^[ \t]{0,3}>[ \t]?/gm, "")              // quotes
    .replace(/\*\*|__/g, "")                           // emphasis
    .replace(/\n{3,}/g, "\n\n")
    .trim();
  let cut = false;
  if (flat.length > READ_CAP) {
    flat = flat.slice(0, READ_CAP).replace(/\s+$/, "");
    cut = true;
  }
  return { text: flat, cut };
}

/* The block is repainted on every paint (status, poll, language), so it is
   written ONLY when the words actually changed -- otherwise a 10-second poll
   would throw the reader back to the top of a long answer, every ten seconds,
   which is worse than showing too little. */
function paintWords(text) {
  const box = $("dAnswer");
  if (!box) return;
  // Unhide BEFORE writing or scrolling: a `hidden` element has no layout box,
  // so `scrollTop` is a no-op on it -- the first answer of a session would
  // then open at the top and stay there.
  box.hidden = !text;
  if (text !== state.words) {
    state.words = text;
    box.textContent = text;
    // Car HUB-24 (owner report, 2026-12-15): "it always jumps to the very top;
    // I have to scroll down by hand to see the latest part". The newest words
    // ARE the answer -- an answer is written top-down, so the part that just
    // arrived is the part to show. Starting at the top made the window read
    // like an archive of a conversation that had already moved on.
    if (text) box.scrollTop = box.scrollHeight;
  }
  markWords();
}

/* A fade on an edge is the honest answer to "is there more that way?" -- it
   appears only when something is actually cut off on THAT side, and it goes
   away when the reader gets there. Since a new answer now opens at its end,
   the top edge is the one that fades first; scrolling up flips it. */
function markWords() {
  const box = $("dAnswer");
  if (!box) return;
  const above = !box.hidden && box.scrollTop > 2;
  const more = !box.hidden && box.scrollHeight - box.scrollTop - box.clientHeight > 2;
  box.classList.toggle("more", more);
  box.classList.toggle("above", above);
}

function paintPresence() {
  const app = $("dApp");
  if (!app) return;
  app.classList.toggle("is-working", state.busy);
  app.classList.toggle("is-listening", isListening());
  let line;
  if (isListening()) line = t("hub.orb.listening", "Listening…");
  else if (state.speaking) line = t("hub.orb.speaking", "Saying it out loud…");
  else if (state.busy) line = t("hub.orb.thinking", "Here. Doing what you asked.");
  else if (state.paused) line = t("hub.d.paused", "Here. Paused until you say go.");
  // Car VOICE-1: while voice mode waits for the next sentence, the line that
  // is already on screen says how to leave -- the one instruction a person
  // with no keyboard in hand needs.
  else if (state.voiceMode) line = t("hub.voice.cmd.hint", "Say \u201cstop listening\u201d to go back to typing.");
  else line = t("hub.orb.idle", "Here. Not busy.");
  if ($("dStatus")) $("dStatus").textContent = line;

  const last = lastAssistant();
  const age = lastTurnAgo();
  if (last && last.content) {
    /* Car HUB-22: the caption says WHEN, the block says WHAT.
       The old line was `flat.slice(0, 42)` -- a summary of a summary, and the
       only way to read the rest was to leave this window. A person talking by
       voice reads with their eyes; forty-two characters is not reading. */
    if ($("dLast")) {
      $("dLast").textContent = age
        ? t("hub.d.lastAgo.when", "Last answer, {ago}").replace("{ago}", age)
        : t("hub.d.last.just", "Last answer, just now");
    }
    const read = readingText(String(last.content));
    // Past the bound the block SAYS so, in the pack's words: a box that stops
    // mid-sentence without a word about it is the old defect wearing a bigger
    // number.
    paintWords(read.text + (read.cut
      ? "\n\n" + t("hub.d.answer.more", "…the rest is in the conversation.")
      : ""));
  } else {
    if ($("dLast")) $("dLast").textContent = t("hub.d.last.none", "Nothing said yet.");
    paintWords("");
  }
  if ($("dHist")) $("dHist").title = t("hub.d.hist.tip", "⌘K — the same place as the console's conversation list");
  paintFirst();
}

/* Car HUB-9: three one-line first steps, in this window's own words, from
   real state (/api/setup `model_endpoint`). Shown only while nothing has
   been said yet, dismissed per browser (localStorage, like the voice-text
   toggle) -- never a product setting and never telemetry. */
function firstDismissed() {
  try { return localStorage.getItem(FIRST_KEY) === "1"; }
  catch (e) { return false; }        // private mode: the steps simply show
}

function paintFirst() {
  const el = $("dFirst");
  if (!el) return;
  const said = state.history.length > 0 || Boolean(state.live);
  el.hidden = firstDismissed() || said;
  if (el.hidden) return;
  const st = state.setupReady;
  const ready = st === true;
  const mark = $("dFirstModel");
  if (mark) {
    mark.textContent = st === null || st === undefined ? ""
      : (ready ? t("hub.first.ok", "ready") : t("hub.first.need", "not set yet"));
    mark.className = "d-first-st " + (ready ? "ok" : "need");
  }
  if ($("dFirstModelGo")) $("dFirstModelGo").hidden = ready;
}

function paintPending() {
  state.pending = pendingNote();
  if ($("bDots")) {
    const up = gatewayUp();
    const b = budgetUsd();
    $("bDots").innerHTML =
      '<i class="' + (up ? "ok" : "bad") + '"></i>' +
      '<i class="' + (b.state === "blocked" ? "bad" : "ok") + '"></i>' +
      '<i class="' + (state.pending ? "warn" : "ok") + '"></i>';
  }
  if ($("bStatus")) {
    const m = lastTurnAgo();
    const here = "<b>" + esc(t("hub.here", "Here.")) + "</b> ";
    $("bStatus").innerHTML = here + (m
      ? esc(t("hub.b.lastAt", "last said {v}").replace("{v}", m))
      : esc(t("hub.d.last.none", "Nothing said yet.")));
  }
}

/* ---- cockpit rail ---- */
function paintRail() {
  if (!$("aTodayRows")) return;
  const today = todaySessions();
  $("aTodayCount").textContent = String(today.length);
  $("aTodayRows").innerHTML = today.length
    ? today.map((s) => (
      '<button class="a-item' + (state.row === s.id ? " sel" : "") + '" type="button" data-sess="' + esc(s.id) + '">' +
        '<span class="a-nm">' + esc(String(s.summary || s.id)) + "</span>" +
        '<span class="a-t">' + esc(clock((s.when || 0) * 1000)) + "</span>" +
      "</button>"
    )).join("")
    : '<p class="a-none">' + esc(t("hub.today.empty", "Nothing today yet.")) + "</p>";

  const pend = state.pending;
  $("aAskGroup").hidden = !pend;
  if (pend) {
    $("aAskCount").textContent = "1";
    $("aAskRows").innerHTML =
      '<button class="a-item" type="button" id="aAskRow">' +
        '<i class="dot bad"></i>' +
        '<span class="a-nm">' + esc(t("hub.a.needsYou", "needs you")) + "</span>" +
        '<span class="a-cn">' + esc(pend.length > 14 ? pend.slice(0, 14) + "…" : pend) + "</span>" +
      "</button>";
    const row = $("aAskRow");
    if (row) row.addEventListener("click", openConsole);
  }

  const cron = state.cron;
  $("aCronGroup").hidden = !cron.length;
  if (cron.length) {
    $("aCronRows").innerHTML = cron.slice(0, 3).map((j) => (
      '<button class="a-cron" type="button" data-console="1">' +
        "<b><span class=\"a-cm\">" + esc(String(j.schedule || j.when || "")) + "</span> · " +
        esc(String(j.title || j.name || j.id || "")) + "</b>" +
        "<span>" + esc(String(j.next || j.next_run || "")) + "</span>" +
      "</button>"
    )).join("");
  }
}

/* ---- studio rail: sessions grouped by the terminal that owns them ---- */
function paintStudioRail() {
  if (!$("cRailBody")) return;
  const rows = state.sessions;
  $("cCount").textContent = String(rows.length);
  const groups = new Map();
  for (const s of rows) {
    const key = String(s.terminal || "console");
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(s);
  }
  let html = "";
  for (const [key, list] of groups) {
    html += '<div class="c-grp"><div class="c-grp-h">' +
      '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M2 4.6a1 1 0 0 1 1-1h2.9l1.5 1.7H13a1 1 0 0 1 1 1v5.6a1 1 0 0 1-1 1H3a1 1 0 0 1-1-1z"/></svg>' +
      "<span>" + esc(key) + "</span><b>" + list.length + "</b></div>";
    for (const s of list.slice(0, 12)) {
      html += '<button class="c-sess' + (state.row === s.id ? " on" : "") + '" type="button" data-sess="' + esc(s.id) + '">' +
        '<span class="c-sess-t">' + esc(String(s.summary || s.id)) + "</span>" +
        '<span class="c-sess-s">' + esc(ago(Date.now() / 1000 - (s.when || 0))) + " · " +
        esc(t("hub.c.steps", "{n} steps").replace("{n}", String(s.turns || 0))) + "</span>" +
      "</button>";
    }
    html += "</div>";
  }
  $("cRailBody").innerHTML = html || '<p class="c-none">' + esc(t("hub.c.none", "No conversations yet.")) + "</p>";
}

/* ---- transcript, three shapes ---- */

const ICON_TOOL = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
  'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
  '<path d="M4.2 2.6h4.3l3.3 3.3v7.5H4.2z"/><path d="M8.4 2.7v3.3h3.2"/></svg>';
const ICON_CHEV = '<svg width="11" height="11" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
  'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M4 6.4l4 4 4-4"/></svg>';
const ICON_FILE = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
  'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
  '<path d="M4.2 2.6h4.3l3.3 3.3v7.5H4.2z"/><path d="M8.4 2.7v3.3h3.2"/></svg>';
const ICON_FOLDER = '<svg width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
  'stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' +
  '<path d="M2.4 4.8h3.9l1.3 1.7h6v6.3a.8.8 0 0 1-.8.8H3.2a.8.8 0 0 1-.8-.8z"/></svg>';
const ICON_TICK = '<svg width="9" height="9" viewBox="0 0 16 16" fill="none" stroke="currentColor" ' +
  'stroke-width="2" stroke-linecap="round" stroke-linejoin="round"><path d="M3.6 8.4l3 3 5.8-6.6"/></svg>';

function paintThreads() {
  const turns = threadModel();
  if ($("aTurns")) {
    const day = turns.length
      ? '<div class="a-day">' + esc(t("hub.a.today", "today") + " " + clock(turnStamp(turns[0]))) + "</div>"
      : "";
    $("aTurns").innerHTML = day + turns.map(shapeA).join("") + toolCardsA() + runBarA() + askCardA();
  }
  if ($("aOlder")) $("aOlder").hidden = !(state.history.length >= 60);
  if ($("aHints")) $("aHints").innerHTML = hintsA();
  if ($("bLog")) $("bLog").innerHTML = turns.map(shapeB).join("") + toolRowsB() + askCardB();
  if ($("cStream")) {
    const users = state.history.filter((m) => m && m.role === "user" && m.content).length;
    const sep = turns.length
      ? '<div class="c-sep">' + esc(t("hub.c.sep", "{when} · turn {n}")
        .replace("{when}", clock(turnStamp(turns[0])))
        .replace("{n}", String(Math.max(1, users)))) + "</div>"
      : "";
    $("cStream").innerHTML = sep + turns.map(shapeC).join("") + toolCardsC() + artChipC();
  }
  if ($("aThread")) scrollTail($("aThread"));
  if ($("bLog")) scrollTail($("bLog"));
  if ($("cStream")) scrollTail($("cStream"));
  paintDrawer();
  paintStudioArtifact();
  paintStudioFiles();
}

function turnStamp(m) {
  return Number(m && (m.ts || m.when) || 0) * 1000 || Date.now();
}

function threadModel() {
  const out = state.history.filter((m) => m && m.content);
  if (state.busy) out.push({ role: "assistant", content: state.live, live: true });
  return out;
}

/* One tool card per call: the action, what it acted on, and how it ended.
   Nothing here opens a panel by itself -- the operator opens it (rule 2). */
function toolCardsA() {
  return state.tools.map((x) => {
    const status = x.ok === false ? t("hub.tool.fail", "failed")
      : x.ok === true ? t("hub.tool.ok", "done") : t("hub.tool.running", "running");
    const out = x.detail
      ? '<pre class="a-out">' + esc(x.detail) + "</pre>"
      : (toolSize(x) ? '<pre class="a-out">' + esc(toolSize(x)) + "</pre>" : "");
    /* The mock drew `+12 −9` (added/removed lines). No tool reports them yet:
       the frame carries the result's size, not a diff. Render the pair only
       when the numbers exist — never a zero dressed up as a measurement. */
    const diff = (x.add != null || x.del != null)
      ? '<span class="a-plus">+' + esc(String(x.add || 0)) + "</span>" +
        '<span class="a-minus">−' + esc(String(x.del || 0)) + "</span>"
      : "";
    const met = [durMs(x.ms), status].filter(Boolean).join(" · ");
    return '<div class="a-tool"><button class="a-th" type="button" aria-expanded="false">' +
      '<span class="a-ic" aria-hidden="true">' + ICON_TOOL + "</span>" +
      '<span class="a-act">' + esc(x.name) + "</span>" +
      (x.path ? '<span class="a-arg">' + esc(x.path) + "</span>" : "") +
      diff +
      '<span class="a-met"><span>' + esc(met) + "</span></span>" +
      '<span class="a-cv" aria-hidden="true">' + ICON_CHEV + "</span></button>" + out + "</div>";
  }).join("");
}

/* the deck keeps tools as one quiet block under the answer (design B) */
function toolRowsB() {
  if (!state.tools.length) return "";
  return '<div class="b-tools" aria-label="' + esc(t("hub.b.tools", "tools this turn")) + '">' +
    state.tools.map((x) => {
      const status = x.ok === false ? t("hub.tool.fail", "failed")
        : x.ok === true ? t("hub.tool.ok", "done") : t("hub.tool.running", "running");
      return '<div class="b-tool">' + ICON_TOOL +
        "<span>" + esc(x.name) + "</span>" +
        (x.path ? "<span>" + esc(x.path) + "</span>" : "") +
        (durMs(x.ms) ? '<span class="b-t-dim">' + esc(durMs(x.ms)) + "</span>" : "") +
        '<span class="b-t-ok' + (x.ok === false ? " bad" : "") + '">' + esc(status) +
        "</span></div>";
    }).join("") + "</div>";
}

function runBarA() {
  if (!state.busy) return "";
  const secs = Math.max(0, Math.round((Date.now() - state.startedAt) / 1000));
  return '<div class="a-run" id="aRun"><i class="a-br" aria-hidden="true"></i>' +
    '<span id="aRunT">' + esc(t("hub.a.run", "working")) + " · " + secs + "s</span></div>";
}

function hintsA() {
  const rows = [
    [t("hub.a.hint.diff", "see the diff"), t("hub.a.hint.diff", "see the diff")],
    [t("hub.a.hint.tests", "run the full suite"), t("hub.a.hint.tests", "run the full suite")],
    [t("hub.a.hint.push", "push it"), t("hub.a.hint.push", "push it")],
  ];
  return '<span class="a-hlbl">' + esc(t("hub.a.hint.label", "carry on")) + "</span>" +
    rows.map(([label, fill]) => (
      '<button class="a-hint" type="button" data-fill="' + esc(fill) + '">' + esc(label) + "</button>"
    )).join("");
}

function shapeA(m) {
  if (m.role === "user") {
    return '<div class="a-me"><div class="a-bub">' + esc(m.content) + "</div></div>";
  }
  const body = m.content
    ? fmtBody(m.content)
    : '<p class="a-think">' + esc(t("hub.orb.thinking", "working…")) + "</p>";
  return '<div class="a-ai' + (m.live ? " live" : "") + '">' +
    '<span class="a-ava" aria-hidden="true"></span>' +
    '<div class="a-ai-b"><div class="a-who"><b>' + esc(t("hub.self", "AiDog")) + "</b>" +
    "<span>" + esc(clock(turnStamp(m))) + "</span></div>" + body + "</div></div>";
}

/* Two inline marks only: **strong** and `code`, plus one block mark: a fenced
   block. The console renders the full markdown; this window shows the same
   answer with its most common marks honoured and everything else literal
   (nothing invented, nothing dropped).

   Car HUB-10: a real Mac made the missing block mark visible -- an answer
   whose only code was in a fence rendered as the raw ``` characters with the
   line breaks collapsed into spaces, which reads as damage. A fence is now a
   real <pre>, its body escaped verbatim (a fence is a place where whitespace
   IS the content, so it must survive; nothing inside is re-marked up). */
function fmtInline(text) {
  return esc(text)
    .replace(/`([^`\n]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>");
}

function fmtBody(text) {
  const src = String(text == null ? "" : text);
  const out = [];
  const re = /```([^\n`]*)\n?([\s\S]*?)(?:```|$)/g;
  let last = 0;
  let m;
  while ((m = re.exec(src)) !== null) {
    const before = src.slice(last, m.index);
    if (before.trim()) out.push("<p>" + fmtInline(before.trim()) + "</p>");
    out.push('<pre class="md-code"><code>' +
      esc(m[2].replace(/\n$/, "")) + "</code></pre>");
    last = re.lastIndex;
    if (!m[0].endsWith("```")) break;   // an open fence mid-stream
  }
  const tail = src.slice(last);
  if (tail.trim()) out.push("<p>" + fmtInline(tail.trim()) + "</p>");
  return out.join("") || "<p></p>";
}

function shapeB(m) {
  if (m.role === "user") return '<p class="b-msg b-you">' + fmtInline(m.content) + "</p>";
  return '<div class="b-msg b-me">' + (m.content ? fmtBody(m.content) : esc(t("hub.orb.thinking", "working…"))) + "</div>";
}

function shapeC(m) {
  if (m.role === "user") {
    return '<div class="c-you"><div class="c-bub">' + esc(m.content) + "</div></div>";
  }
  return '<div class="c-me"><span class="c-av" aria-hidden="true"><span class="drop"></span></span>' +
    '<div class="c-said">' + (m.content ? fmtBody(m.content) : esc(t("hub.orb.thinking", "working…"))) + "</div></div>";
}

function askCardA() {
  if (!state.pending) return "";
  return '<div class="a-ask" id="aAsk"><div class="a-askb">' +
    '<p class="a-ask-t">' + esc(state.pending) + "</p>" +
    '<div class="a-acts">' +
      '<button class="btn primary a-bs" id="aAllow" type="button">' + esc(t("hub.approve", "Approve")) + "</button>" +
      '<button class="btn a-bs" id="aLater" type="button">' + esc(t("hub.later", "Later")) + "</button>" +
    "</div></div></div>";
}

function askCardB() {
  if (!state.pending) return "";
  return '<div class="b-ask" id="bAsk"><span class="dot warn" aria-hidden="true"></span>' +
    '<span class="b-ask-t">' + esc(state.pending) + "</span>" +
    '<span class="b-ask-a">' +
      '<button class="btn ghost" id="bDiff" type="button" data-console="1">' + esc(t("hub.b.diff", "see the diff")) + "</button>" +
      '<button class="btn ghost" type="button" data-console="1">' + esc(t("hub.later", "Later")) + "</button>" +
      '<button class="btn primary" id="bApprove" type="button" data-console="1">' + esc(t("hub.approve", "Approve")) + "</button>" +
    "</span></div>";
}

/* ---- studio: tool cards, artifact chip, files pane (design C) ---- */
function toolCardsC() {
  return state.tools.map((x) => {
    const status = x.ok === false ? t("hub.tool.fail", "failed")
      : x.ok === true ? t("hub.tool.ok", "done") : t("hub.tool.running", "running");
    const meta = [durMs(x.ms), status].filter(Boolean).join(" · ");
    const body = x.detail || toolSize(x);
    return '<div class="c-tool"><button class="c-tool-h" type="button" aria-expanded="false">' +
      ICON_FILE +
      '<span class="c-tool-k">' + esc(x.name) + (x.path ? " " + esc(x.path) : "") + "</span>" +
      '<span class="c-tool-m">' + esc(meta) + "</span></button>" +
      (body ? '<div class="c-tool-d">' + esc(body) + "</div>" : "") + "</div>";
  }).join("");
}

/* The chip answers one question: did this turn leave something behind, and
   where? It names the file and points at the pane — it never opens it. */
function artChipC() {
  const done = state.tools.filter((x) => x.path && x.ok === true).slice(-1)[0];
  if (!done) return "";
  const size = toolSize(done) || t("hub.tool.ok", "done");
  return '<div class="c-artchip">' + ICON_FILE +
    "<div><b>" + esc(done.path) + "</b><span>" +
    esc(t("hub.c.chip.meta", "produced this turn · {size}").replace("{size}", size)) +
    "</span></div>" +
    '<button class="btn c-chip-open" type="button" data-view="files">' +
    esc(t("hub.c.chip.open", "open in the artifact pane")) + "</button></div>";
}

function paintStudioFiles() {
  if (!$("cTree")) return;
  const files = state.tools.filter((x) => x.path);
  if (!files.length) {
    $("cTree").innerHTML = '<p class="c-tree-note">' +
      esc(t("hub.a.noFiles", "No file was touched in this turn.")) + "</p>";
    if ($("cFP")) $("cFP").innerHTML = "";
    return;
  }
  if (!files.some((x) => x.path === state.fileSel)) state.fileSel = files[0].path;
  const prof = (state.status && state.status.profile) || "";
  $("cTree").innerHTML =
    '<div class="c-grp-h" style="padding:0 6px 6px">' + ICON_FOLDER +
      "<span>" + esc(prof || t("hub.a.thisMachine", "this machine")) + "</span>" +
      "<b>" + esc(t("hub.c.files", "{n} files").replace("{n}", String(files.length))) + "</b></div>" +
    files.map((x) => (
      '<button class="c-frow' + (x.path === state.fileSel ? " on" : "") + '" type="button"' +
      (x.path === state.fileSel ? ' aria-current="true"' : "") +
      ' data-file="' + esc(x.path) + '">' + ICON_FILE +
      '<span class="c-fname">' + esc(x.path) + "</span>" +
      '<span class="c-dstat">' + esc(x.ok === false ? t("hub.tool.fail", "failed")
        : x.ok === true ? t("hub.tool.ok", "done") : t("hub.tool.running", "running")) + "</span></button>"
    )).join("") +
    '<p class="c-tree-note">' +
      esc(t("hub.c.tree.note", "only the files this turn touched — this is not a file manager")) + "</p>";

  const sel = files.find((x) => x.path === state.fileSel) || files[0];
  if ($("cFP")) {
    $("cFP").innerHTML = '<span class="lbl" id="cPrevT">' +
      esc(t("hub.c.preview", "preview · {path}").replace("{path}", sel.path)) + "</span>" +
      '<pre id="cPrevD">' + esc(toolSize(sel)) + "</pre>";
    loadPreview(sel.path);
  }
}

/* Car STUDIO-1 (0.5.181): the pane used to say "this window never renders a
   file it did not read", and it said it beside nothing. Now it reads — ONE
   file, over ONE Bearer-gated route, and it says how much of it it got. Three
   rules the code below keeps:
     * a stale answer never paints over a newer row (the seq check), because a
       fast click on two files is the ordinary way to make that happen;
     * a refusal is the SERVER's sentence, not a client guess — the server owns
       the guard, so it owns the words;
     * no `innerHTML` on file content. A preview is text; text that can become
       markup is a second, quieter way to render what you did not read. */
const PREVIEW = { seq: 0 };

async function loadPreview(path) {
  const box = $("cPrevD");
  if (!box) return;
  const seq = ++PREVIEW.seq;
  box.textContent = t("hub.c.preview.reading", "reading {path}…").replace("{path}", path);
  let res;
  try {
    res = await api("/api/studio/file?path=" + encodeURIComponent(path));
  } catch (e) {
    if (seq !== PREVIEW.seq) return;
    box.textContent = (e && e.code === 401)
      ? t("hub.door.first", "No key is saved in this window yet. Paste the console's key, or create one here.")
      : t("hub.c.preview.console", "Read live from the file, not from this window's memory.");
    return;
  }
  const data = await readJson(res).catch(() => null);
  if (seq !== PREVIEW.seq) return;
  if (!res.ok || !data) {
    box.textContent = (data && data.error) ||
      t("hub.c.preview.console", "Read live from the file, not from this window's memory.");
    return;
  }
  const head = $("cPrevT");
  if (head) {
    const facts = data.truncated
      ? t("hub.c.preview.cut", "first {shown} of {total} — the rest was not read")
        .replace("{shown}", sizeLabel(data.shown)).replace("{total}", sizeLabel(data.bytes))
      : t("hub.c.preview.facts", "{size} · read-only — this window shows exactly what it read.")
        .replace("{size}", sizeLabel(data.bytes));
    head.textContent = t("hub.c.preview", "preview · {path}").replace("{path}", data.path) +
      " · " + facts;
  }
  box.textContent = data.text;
}

/* Car HUB-24 (owner report, 2026-12-15): "in every place with a conversation,
   it opens at the very top and I have to drag it down to the latest". `near`
   alone can never be true on a first paint -- scrollTop is 0 and the content
   is taller than the box -- so the first paint of a conversation ALWAYS lands
   on the newest row, and after that the tail is kept only while the reader is
   near it (someone scrolled up to read history is never yanked back). */
const TAILED = new Map();          // element id -> the conversation already tailed
function conversationKey() {
  // A conversation is identified by its FIRST message (a stamp when the
  // server sends one, its opening words otherwise): stable across repaints of
  // the same conversation, different the moment a different one is opened.
  const h = state.history || [];
  if (!h.length) return "";
  const first = h[0] || {};
  return String(first.ts || first.when || first.id || "")
    + "|" + String(first.content || "").slice(0, 30);
}

function scrollTail(el) {
  if (!el) return;
  // Car HUB-29: a transcript in a hidden layout has no layout box; its
  // scrollHeight is 0, so recording it would poison the first real tail and
  // every later entry into that layout would open at the FIRST message.
  if (!el.getClientRects().length || el.clientHeight === 0) return;
  const key = conversationKey();
  const fresh = TAILED.get(el.id) !== key;
  const near = el.scrollHeight - el.scrollTop - el.clientHeight < 120;
  if (fresh || near || state.busy) el.scrollTop = el.scrollHeight;
  TAILED.set(el.id, key);
}

/* ---- cockpit drawer: tools / files / preview of THIS turn ---- */
const PV_LINES = 24;               // paragraphs shown before the rest is named
const PV_CHARS = 400;              // one paragraph, long enough not to cut a sentence

function paintDrawer() {
  if (!$("aSteps")) return;
  const tools = state.tools;
  $("aLive").hidden = !state.busy;
  if (!tools.length) {
    $("aSteps").innerHTML = '<li class="a-step none"><p>' +
      esc(t("hub.drawer.empty", "No tool has run in this turn yet.")) + "</p></li>";
  } else {
    $("aSteps").innerHTML = tools.map((x) => {
      const status = x.ok === false ? t("hub.tool.fail", "failed")
        : x.ok === true ? t("hub.tool.ok", "done") : t("hub.tool.running", "running");
      const glyph = x.ok === true ? ICON_TICK : "";
      return '<li class="a-step ' + (x.ok === false ? "fail" : x.ok === true ? "done" : "run") + '">' +
        '<span class="a-sd" aria-hidden="true">' + glyph + "</span>" +
        '<div class="a-srow"><code>' + esc(x.name) + "</code>" +
        '<span class="a-sp2">' + esc(x.path || "") + "</span>" +
        '<span class="a-sr">' + esc(status) + "</span></div>" +
        (x.detail ? "<p>" + esc(x.detail) + "</p>" : "") + "</li>";
    }).join("");
  }

  const files = tools.filter((x) => x.path);
  $("aFiles").innerHTML = files.length
    ? files.map((x) => (
      '<div class="a-frow"><span class="a-fic" aria-hidden="true">' + ICON_TOOL + "</span>" +
      '<span class="a-fp">' + esc(x.path) + "</span>" +
      '<span class="a-fd">' + esc(x.ok === false ? t("hub.tool.fail", "failed") : t("hub.tool.ok", "done")) + "</span></div>"
    )).join("")
    : '<p class="a-none">' + esc(t("hub.a.noFiles", "No file was touched in this turn.")) + "</p>";
  $("aFilesMeta").innerHTML = "<span>" +
    esc(t("hub.a.filesCount", "{n} files in this turn").replace("{n}", String(files.length))) + "</span>";

  // Car HUB-24 (owner report, 2026-12-15): "the preview text has almost no line
  // spacing -- the lines run into each other". It was real sentences written
  // into `.a-pv-l`, which is a 6px-tall LOADING BAR (the skeleton drawn while
  // an answer is on its way): six pixels of height for fourteen pixels of text,
  // so every line sat on top of the next one. The bar is the right shape for
  // "something is coming" and the wrong shape for "here is what came" -- so the
  // two states are now drawn differently, and the answer is a paragraph you can
  // read, capped at 24 of them with the rest named instead of silently cut.
  const last = lastAssistant();
  const text = state.busy ? state.live : (last ? last.content : "");
  const box = $("aPrev");
  if (text) {
    // the same cleaner the reading block uses: a `##` or a `**` is wire
    // format, not writing, and a preview is still reading
    const lines = readingText(text).text.split("\n")
      .map((x) => x.trim()).filter(Boolean);
    const shown = lines.slice(0, PV_LINES);
    box.innerHTML = '<div class="a-pv-body">'
      + shown.map((line) => "<p>" + esc(line.slice(0, PV_CHARS)) + "</p>").join("")
      + (lines.length > shown.length
        ? '<p class="a-pv-more">'
          + esc(t("hub.a.pvMore", "\u2026 the rest is in the console"))
          + "</p>"
        : "")
      + "</div>";
  } else if (state.busy) {
    // nothing has arrived yet: this is the one case the bars were drawn for
    box.innerHTML = '<div class="a-pv-t"></div><div class="a-pv-s"></div>'
      + '<div class="a-pv-l w94"></div><div class="a-pv-l w86"></div>'
      + '<div class="a-pv-l w72"></div><div class="a-pv-l w60"></div>';
  } else {
    box.innerHTML = '<div class="a-pv-empty">'
      + esc(t("hub.a.noPreview", "Nothing to preview yet.")) + "</div>";
  }
  $("aPvCap").textContent = t("hub.a.previewCap", "the last answer, as it stands");

  const secs = state.busy ? (Date.now() - state.startedAt) / 1000 : state.elapsed;
  $("aSum").innerHTML = "<b>" + esc(secs ? secs.toFixed(1) + "s" : "—") + "</b><i>·</i><b>" +
    esc(t("hub.a.calls", "{n} tools").replace("{n}", String(tools.length))) + "</b>" +
    '<button class="a-sl" type="button" data-console="1">' + esc(t("hub.consoleArrow", "console →")) + "</button>";
}

/* ---- studio: artifact pane and the inspector ---- */
function paintStudioArtifact() {
  if (!$("cArtTitle")) return;
  const last = lastAssistant();
  $("cArtCount").textContent = last ? "1" : "0";
  $("cFileCount").textContent = String(state.tools.filter((x) => x.path).length);
  if (!last) {
    $("cArtTitle").textContent = t("hub.c.art.none", "no artifact yet");
    $("cArtMeta").textContent = t("hub.c.art.noneMeta", "the next finished answer shows up here");
    $("cMd").innerHTML = '<p class="c-quiet">' + esc(t("hub.c.art.noneHint", "Nothing has been produced in this conversation.")) + "</p>";
    return;
  }
  const flat = String(last.content || "");
  $("cArtTitle").textContent = t("hub.c.art.answer", "last answer");
  $("cArtMeta").textContent = t("hub.c.art.meta", "this conversation · {n} chars").replace("{n}", fmtInt(flat.length));
  $("cMd").innerHTML = fmtBody(flat);
}

function paintStudioInspector() {
  if (!$("cInspBody")) return;
  const tools = state.tools;
  const took = state.elapsed || state.lastElapsed;
  $("cInspSub").textContent = state.busy
    ? t("hub.tool.running", "running")
    : (took ? t("hub.c.took", "took {n}s").replace("{n}", took.toFixed(1)) : "—");
  const ok = !state.busy && tools.every((x) => x.ok !== false);
  $("cOk").innerHTML = '<i class="dot ' + (state.busy ? "warn" : ok ? "ok" : "bad") + '"></i><span>' +
    esc(state.busy ? t("hub.tool.running", "running") : ok ? t("hub.tool.ok", "done") : t("hub.tool.fail", "failed")) + "</span>";

  const lastUser = [...state.history].reverse().find((m) => m.role === "user");
  let html = lastUser ? '<p class="c-req">「' + esc(String(lastUser.content).slice(0, 200)) + "」</p>" : "";
  if (!tools.length) {
    html += '<p class="c-scope">' + esc(t("hub.drawer.empty", "No tool has run in this turn.")) + "</p>";
  } else {
    html += tools.slice(0, 6).map((x) => (
      '<div class="c-check"><button class="c-check-h" type="button" aria-expanded="false">' +
        '<svg class="c-chev" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round"><path d="M6.2 4.4 9.8 8l-3.6 3.6"/></svg>' +
        '<span class="c-check-k">' + esc(t("hub.c.tool", "tool")) + "</span>" +
        '<span class="c-check-v">' + esc(x.name) + "</span></button>" +
      '<div class="c-check-d"><p>' + esc(x.ok === false ? t("hub.tool.fail", "failed") : t("hub.tool.ok", "done")) + "</p></div>" +
      "</div>"
    )).join("");
  }
  const files = tools.filter((x) => x.path);
  if (files.length) {
    html += '<div class="c-files-mini"><span class="lbl">' + esc(t("hub.c.touched", "files touched in this turn")) + "</span>" +
      files.map((x) => '<div class="c-mini"><span>' + esc(x.path) + "</span><span class=\"c-dstat\">" +
        esc(x.ok === false ? t("hub.tool.fail", "failed") : t("hub.tool.ok", "done")) + "</span></div>").join("") + "</div>";
  }
  $("cInspBody").innerHTML = html;

  $("cNexts").innerHTML =
    '<button class="c-nb" type="button" data-console="1">' +
      '<span>' + esc(t("hub.c.nextConsole", "Finish on the console")) + "</span>" +
      '<span class="c-nb-s">' + esc(t("hub.c.nextConsoleSub", "approvals, settings")) + "</span></button>" +
    '<button class="c-nb" type="button" data-mode="deck">' +
      '<span>' + esc(t("hub.c.nextDeck", "Switch to the deck")) + "</span>" +
      '<span class="c-nb-s">⌘3</span></button>';
}

/* ------------------------------------------------------------- the ask */
function isListening() {
  return !!(state.recorder && state.recorder.state === "recording");
}

/* ---------------------------------------------------------------- input */
function activeInput() {
  if (state.mode === "cockpit") return $("aText");
  if (state.mode === "deck") return $("bInput");
  if (state.mode === "studio") return $("cTa");
  return $("dInput");
}

function autoGrow(el) {
  if (!el || el.tagName !== "TEXTAREA") return;
  el.style.height = "auto";
  el.style.height = Math.min(160, el.scrollHeight) + "px";
}

function sendFromActive() {
  const el = activeInput();
  if (!el) return;
  const text = el.value.trim();
  if (!text || state.busy) return;
  el.value = "";
  autoGrow(el);
  sendTurn(text, "typed");
}

/* ----------------------------------------------------------------- turn */
async function sendTurn(text, kind) {
  if (state.busy) return;
  if (kind === "voice") state.bargeHandoff = false;
  state.busy = true;
  state.tools = [];
  state.fileSel = "";
  state.live = "";
  state.lastElapsed = state.elapsed;
  state.elapsed = 0;
  state.startedAt = Date.now();
  state.history.push({ role: "user", content: text });
  paintThreads();
  paintPresence();
  paintDrawer();
  paintStudioInspector();
  setSendState(false);

  const ctrl = new AbortController();
  state.abort = ctrl;
  const tick = setInterval(() => {
    if (!state.busy) return;
    const s = Math.floor((Date.now() - state.startedAt) / 1000);
    if ($("aSum")) paintDrawer();
    if ($("cInspSub")) {
      $("cInspSub").textContent = t("hub.running") + " · " + s + "s";
    }
  }, 1000);

  try {
    const legacyChat = async () => {
      const res = await api("/api/chat", {
        method: "POST",
        json: { text, surface: "desktop", input: kind },
        signal: ctrl.signal,
      });
      if (!res.ok) {
        const body = await readJson(res);
        const why = (body.details && body.details[0]) || body.error || ("HTTP " + res.status);
        throw new Error(why);
      }
      await stream(res);
    };
    if (kind === "voice") {
      try {
        await voiceSessionTurn(text, ctrl.signal);
      } catch (e) {
        // An older console (or an offline mock) has no voice-session route:
        // fall back to the classic streamed chat turn instead of failing voice.
        if (e && e.voiceUnsupported) await legacyChat();
        else throw e;
      }
    } else {
      await legacyChat();
    }
  } catch (err) {
    if (err.name === "AbortError" && state.bargeHandoff) {
      /* the person cut in over the answer: the handoff already opened a
         listening recorder, so no "stopped" line is pushed */
    } else if (err.name === "AbortError") {
      state.history.push({ role: "assistant", content: t("hub.turn.stopped", "Stopped by you.") });
      announce(t("hub.ann.stopped", "Stopped."));
    } else if (err.code === 401) {
      openDoor(t("hub.door.why401", "The token this window held was refused."));
    } else {
      state.history.push({ role: "assistant", content: String(err.message || err).slice(0, 300) });
      announceAlert(t("hub.ann.error", "The turn failed."));
    }
  } finally {
    clearInterval(tick);
    state.turnGen += 1;
    state.busy = false;
    state.abort = null;
    state.elapsed = Math.max(0, (Date.now() - state.startedAt) / 1000);
    setSendState(true);
    paintThreads();
    paintPresence();
    paintDrawer();
    paintStudioInspector();
    refreshCore();
    refreshLists();
    if (state.queuedVoice) {
      const queued = state.queuedVoice;
      state.queuedVoice = null;
      setTimeout(() => { if (!state.busy) sendTurn(queued, "voice"); }, 0);
    } else if (state.voiceMode && !state.bargeHandoff
               && !streamSpeechBusy() && !state.speaking) {
      autoListen();
    }
  }
}

function setSendState(idle) {
  for (const id of ["aSend", "bGo", "cSend"]) {
    const el = $(id);
    if (el) el.hidden = !idle;
  }
  for (const id of ["aStop", "cStop"]) {
    const el = $(id);
    if (el) el.hidden = idle;
  }
}

function stream(res) {
  return new Promise((resolve, reject) => {
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    let text = "";
    let done = null;
    let painted = false;

    const paint = () => {
      if (painted) return;
      painted = true;
      requestAnimationFrame(() => { painted = false; paintThreads(); });
    };

    const pump = () => reader.read().then(({ value, done: finished }) => {
      if (finished) { finish(); return; }
      buf += dec.decode(value, { stream: true });
      let idx;
      while ((idx = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, idx);
        buf = buf.slice(idx + 2);
        handle(frame);
      }
      pump();
    }).catch(reject);

    function handle(frame) {
      let event = "message";
      let data = "";
      for (const line of frame.split("\n")) {
        if (line.startsWith("event:")) event = line.slice(6).trim();
        else if (line.startsWith("data:")) data += line.slice(5).trim();
      }
      let payload = {};
      try { payload = data ? JSON.parse(data) : {}; } catch (e) { return; }
      if (event === "delta") {
        text += String(payload.text || "");
        state.live = text;
        paint();
      } else if (event === "tool") {
        /* one card per CALL: the stream announces the call (ok: null) and
           then its result (ok: true/false). The result lands on the open card
           instead of opening a second one. */
        const name = String(payload.name || "?");
        const open = payload.ok === null || payload.ok === undefined;
        const row = !open
          ? [...state.tools].reverse().find((x) => x.name === name && x.ok === null)
          : null;
        /* The frame carries shapes, never content: a name, a verdict, and
           three integers (ms / chars / lines) plus a repo-relative path. Each
           is copied only when it is the type it claims to be. */
        const shape = {
          ms: Number.isFinite(payload.ms) ? payload.ms : null,
          chars: Number.isFinite(payload.chars) ? payload.chars : null,
          lines: Number.isFinite(payload.lines) ? payload.lines : null,
        };
        if (row) {
          row.ok = !!payload.ok;
          if (payload.path) row.path = String(payload.path);
          if (payload.detail) row.detail = String(payload.detail);
          Object.assign(row, shape);
        } else {
          state.tools.push({
            name,
            ok: open ? null : !!payload.ok,
            path: payload.path ? String(payload.path) : "",
            detail: payload.detail ? String(payload.detail) : "",
            ...shape,
          });
        }
        paintDrawer();
        paintThreads();
        paintStudioInspector();
      } else if (event === "done") {
        done = payload;
        if (payload.text) { text = String(payload.text); state.live = text; }
      } else if (event === "error") {
        reject(new Error(String(payload.error || "internal")));
      }
    }

    function finish() {
      const out = text || (done && done.text) || "";
      state.history.push({ role: "assistant", content: out, ts: Date.now() / 1000 });
      state.live = "";
      const chars = out.length;
      announce(chars
        ? t("hub.ann.answer", "Answer ready.") + " " + fmtInt(chars) + " " + t("hub.chars", "chars")
        : t("hub.ann.empty", "No output."));
      /* Speak first, then (voice mode only) reopen the microphone, so the
         window never records its own voice. The notification is for the
         case where nobody is watching: the shell drops it when focused. */
      const spoken = done && done.speak ? speak(out, done.speak_lang) : Promise.resolve();
      notifyReply(out);
      spoken.then(() => { if (!state.bargeHandoff) autoListen(); });
      resolve();
    }

    pump();
  });
}

async function voiceSessionPost(payload) {
  const res = await api("/api/voice/session", { method: "POST", json: payload });
  const body = await readJson(res).catch(() => ({}));
  if (res.status === 404 && payload.action !== "start") {
    state.voiceSessionId = "";
    state.voiceSessionSeq = 0;
    return null;
  }
  if (!res.ok) {
    const err = new Error((body && body.error) || ("HTTP " + res.status));
    if (res.status === 404 || res.status === 405 || res.status === 501) {
      err.voiceUnsupported = true;
    }
    throw err;
  }
  return body || {};
}

async function voiceSessionEnsure() {
  if (state.voiceSessionId) return state.voiceSessionId;
  const started = await voiceSessionPost({ action: "start" });
  const id = started && started.session_id;
  if (!id) throw new Error("voice session could not start");
  state.voiceSessionId = String(id);
  state.voiceSessionSeq = 0;
  return state.voiceSessionId;
}

/* P2 voice car: one half-duplex voice turn over /api/voice/session.
   Polling the append-only event cursor keeps the console/Desktop protocol
   tiny (no second WebSocket transport), while barge-in/cancel go through the
   session's own cancel action. The answer still uses /api/say via speak(). */
async function voiceSessionTurn(text, signal) {
  const id = await voiceSessionEnsure();
  const started = await voiceSessionPost({ id, action: "transcript", text });
  if (!started || !started.ok) {
    throw new Error((started && started.error) || "voice turn failed");
  }
  let reply = "";
  let spoke = false;
  let usedDelta = false;
  let speechBuf = "";
  let lastSeq = state.voiceSessionSeq || 0;
  speechStreamReset();
  let stopThink = null;
  startThinkMonitor().then((fn) => { stopThink = fn; }).catch(() => {});
  const stopThinkNow = () => {
    const fn = stopThink;
    stopThink = null;
    if (fn) { try { fn(); } catch (e) { /* gone */ } }
  };
  const onAbort = () => { void voiceSessionPost({ id, action: "cancel" }).catch(() => {}); };
  if (signal) signal.addEventListener("abort", onAbort, { once: true });
  try {
    const deadline = Date.now() + 180000;
    while (Date.now() < deadline) {
      if (signal && signal.aborted) {
        const err = new Error("aborted"); err.name = "AbortError"; throw err;
      }
      await new Promise((r) => setTimeout(r, 120));
      let res;
      try {
        res = await api("/api/voice/session?id=" + encodeURIComponent(id) +
                        "&since=" + encodeURIComponent(String(lastSeq)));
      } catch (e) { continue; }
      if (!res.ok) {
        if (res.status === 404) {
          state.voiceSessionId = ""; state.voiceSessionSeq = 0;
          throw new Error("voice session lost");
        }
        continue;
      }
      const doc = await readJson(res).catch(() => null);
      if (!doc || typeof doc !== "object") continue;
      const evs = Array.isArray(doc.events) ? doc.events : [];
      if (typeof doc.last_seq === "number") state.voiceSessionSeq = doc.last_seq;
      for (const ev of evs) {
        if (!ev || typeof ev !== "object") continue;
        const seq = Number(ev.seq) || 0;
        if (seq > lastSeq) lastSeq = seq;
        if (ev.type === "delta") {
          const piece = String((ev.data && ev.data.text) || "");
          if (!piece) continue;
          stopThinkNow();
          usedDelta = true;
          speechBuf += piece;
          if (EARS && EARS.splitSpeech) {
            const split = EARS.splitSpeech(speechBuf, false);
            speechBuf = split.rest;
            for (const seg of split.segments) {
              queueSpeechText(seg, "auto");
              spoke = true;
            }
          }
        } else if (ev.type === "reply" || ev.type === "speak") {
          stopThinkNow();
          const body = String((ev.data && ev.data.text) || "");
          if (ev.type === "reply" && body && !reply) {
            reply = body;
            state.history.push({ role: "assistant", content: body, ts: Date.now() / 1000 });
            paintThreads();
            paintStudioInspector();
            const chars = body.length;
            announce(chars
              ? t("hub.ann.answer", "Answer ready.") + " " + fmtInt(chars) + " " + t("hub.chars", "chars")
              : t("hub.ann.empty", "No output."));
            notifyReply(body);
            if (usedDelta) {
              if (EARS && EARS.splitSpeech) {
                const split = EARS.splitSpeech(speechBuf, true);
                speechBuf = "";
                for (const seg of split.segments) {
                  queueSpeechText(seg, "auto");
                  spoke = true;
                }
              }
              if (!spoke) { queueSpeechText(body, "auto"); spoke = true; }
            } else {
              queueSpeechText(body, "auto");
              spoke = true;
            }
          } else if (ev.type === "speak" && body && !spoke) {
            spoke = true;
            if (!reply) {
              reply = body;
              state.history.push({ role: "assistant", content: body, ts: Date.now() / 1000 });
              paintThreads();
            }
            queueSpeechText(body, "auto");
          }
        } else if (ev.type === "approval_request") {
          showVoiceApproval(ev.data || {}, id);
        } else if (ev.type === "approval_decision") {
          clearVoiceApproval();
        } else if (ev.type === "error") {
          stopThinkNow();
          throw new Error(String((ev.data && ev.data.error) || "voice failed"));
        } else if (ev.type === "stopped" || ev.type === "interrupted") {
          if (state.bargeHandoff) return;
          const err = new Error("aborted"); err.name = "AbortError"; throw err;
        }
      }
      const st = doc.state;
      if (st && (st === "speaking" || st === "listening" || st === "idle") && reply) {
        try { await voiceSessionPost({ id, action: "reply_done" }); } catch (e) { /* optional */ }
        return;
      }
      if (st === "listening" && !reply && evs.some((e) => e && e.type === "error")) {
        return;
      }
    }
    throw new Error("voice turn timed out");
  } finally {
    stopThinkNow();
    if (signal) signal.removeEventListener("abort", onAbort);
  }
}

function clearVoiceApproval() {
  state.voiceApproval = null;
  if (state.voiceApprovalTimer) {
    clearInterval(state.voiceApprovalTimer);
    state.voiceApprovalTimer = null;
  }
  const el = $("voiceApprovalBar");
  const hadFocus = !!(el && el.contains(document.activeElement));
  if (el) el.remove();
  const focusTo = state.voiceApprovalFocus;
  state.voiceApprovalFocus = null;
  if (hadFocus && focusTo && focusTo.isConnected && typeof focusTo.focus === "function") {
    try { focusTo.focus(); } catch (e) { /* best effort */ }
  }
}

function showVoiceApproval(info, sessionId) {
  clearVoiceApproval();
  state.voiceApproval = info;
  state.voiceApprovalFocus = document.activeElement;
  const bar = document.createElement("div");
  bar.id = "voiceApprovalBar";
  bar.setAttribute("role", "alertdialog");
  bar.setAttribute("aria-modal", "false");
  bar.setAttribute("aria-labelledby", "voiceApprovalMsg");
  bar.style.cssText = "position:fixed;left:50%;bottom:24px;transform:translateX(-50%);" +
    "z-index:9999;background:#fcfcfa;color:#001633;border:1px solid #2892ff;" +
    "border-radius:12px;padding:12px 14px;box-shadow:0 8px 28px rgba(0,0,0,.22);" +
    "font:13px/1.45 system-ui,sans-serif;max-width:min(92vw,680px);display:flex;" +
    "flex-wrap:wrap;gap:8px;align-items:center;box-sizing:border-box;";
  const msg = document.createElement("span");
  msg.id = "voiceApprovalMsg";
  msg.style.cssText = "flex:1 1 260px;min-width:0;overflow-wrap:anywhere;";
  msg.textContent = t("ops.voiceApproval", "Approval requested") + ": " +
    String(info.plan_id || "") + " " + String(info.summary || "").slice(0, 120);
  bar.appendChild(msg);
  const status = document.createElement("span");
  status.id = "voiceApprovalStatus";
  status.setAttribute("role", "status");
  status.setAttribute("aria-live", "polite");
  status.style.cssText = "flex:1 1 100%;font-size:12px;color:#52657a;";
  bar.appendChild(status);
  let busy = false;
  const buttons = [];
  const finish = async (decision) => {
    if (busy) return;
    busy = true;
    buttons.forEach((b) => { b.disabled = true; });
    status.style.color = "#52657a";
    status.textContent = "\u2026";
    try {
      const res = await api("/api/voice/session", {
        method: "POST",
        json: { id: sessionId, action: "approval", decision },
      });
      const body = await readJson(res);
      if (!res.ok || (body && body.ok === false)) {
        busy = false;
        buttons.forEach((b) => { b.disabled = false; });
        const err = String((body && body.error) || ("HTTP " + res.status));
        if (err === "approval_expired") {
          status.style.color = "#9b1c1c";
          status.textContent = t("ops.voiceApprovalExpired",
            "This request expired before a decision was recorded.");
          toast(status.textContent);
          return;
        }
        status.style.color = "#9b1c1c";
        status.textContent = t("ops.voiceApprovalFailed",
          "Approval was not recorded \u2014 try again.");
        return;
      }
      clearVoiceApproval();
    } catch (e) {
      busy = false;
      buttons.forEach((b) => { b.disabled = false; });
      status.style.color = "#9b1c1c";
      status.textContent = t("ops.voiceApprovalFailed",
        "Approval was not recorded \u2014 try again.");
    }
  };
  const mk = (label, decision) => {
    const b = document.createElement("button");
    b.type = "button";
    b.textContent = label;
    b.style.cssText = "min-height:32px;border-radius:6px;border:1px solid #a5b7ca;" +
      "background:#fff;color:#001633;padding:4px 14px;cursor:pointer;" +
      "font:inherit;";
    b.addEventListener("click", () => { void finish(decision); });
    buttons.push(b);
    return b;
  };
  bar.appendChild(mk(t("ops.approve", "Approve"), "approve"));
  bar.appendChild(mk(t("ops.reject", "Reject"), "reject"));
  document.body.appendChild(bar);
  const rawAt = Number(info.expires_at) > 0 ? Number(info.expires_at) * 1000 : 0;
  const deadlineAt = rawAt > 0
    ? Math.min(rawAt, Date.now() + 10 * 60 * 1000)
    : Date.now() + 120000;
  const paintRemaining = () => {
    const left = Math.max(0, Math.ceil((deadlineAt - Date.now()) / 1000));
    if (left <= 0) {
      clearVoiceApproval();
      const expired = t("ops.voiceApprovalExpired",
        "This request expired before a decision was recorded.");
      toast(expired);
      announceAlert(expired);
      return;
    }
    if (!busy) {
      status.textContent = t("ops.voiceApprovalExpires",
        "Expires in {s}s \u2014 review before deciding.").replace("{s}", String(left));
    }
  };
  if (Number(info.expires_at) > 0) {
    paintRemaining();
    state.voiceApprovalTimer = setInterval(paintRemaining, 500);
  }
  try { buttons[0].focus(); } catch (e) { /* best effort */ }
}

function stopTurn() {
  clearVoiceApproval();
  if (state.voiceSessionId) {
    void voiceSessionPost({ id: state.voiceSessionId, action: "cancel" }).catch(() => {});
  }
  if (state.abort) state.abort.abort();
}

async function newConversation() {
  try {
    await api("/api/chat", { method: "POST", json: { action: "clear" } });
    state.history = [];
    state.tools = [];
    state.fileSel = "";
    state.live = "";
    paintThreads();
    paintDrawer();
    paintStudioArtifact();
    toast(t("hub.cleared", "Started a new conversation."));
    announce(t("hub.cleared", "Started a new conversation."));
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

async function resumeSession(id) {
  try {
    const res = await api("/api/chat", { method: "POST", json: { action: "resume", id } });
    const body = await readJson(res);
    if (!res.ok) throw new Error((body.details && body.details[0]) || body.error || "failed");
    state.row = id;
    await loadHistory();
    paintRail();
    paintStudioRail();
    toast(t("hub.resumed", "Picked this conversation back up."));
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

/* ---------------------------------------------------------------- voice */
/* Car VOICE-1: one press, one sentence, no second press.

   The old loop asked a person to press the microphone again to stop, and it
   uploaded the room even when nobody had spoken. Now the window listens for
   itself: 700 ms of quiet ends the sentence (see voice.js for the timing and
   desktop/test/voice.test.mjs for the proof), a cough or a silent room is
   thrown away instead of being transcribed, and in voice mode the microphone
   reopens after the answer is spoken -- so a conversation never needs the
   keyboard back. */
async function toggleMic() {
  if (isListening()) { state.micWanted = false; stopMic(); return; }
  state.micWanted = true;
  await startListening();
}

function attachRecorderStop(mr) {
  mr.onstop = () => {
    releaseMic();
    const verdict = state.vad ? state.vad.result() : "done";
    const blob = new Blob(state.chunks, { type: mr.mimeType || "audio/webm" });
    state.chunks = [];
    state.vad = null;
    // "done" is the only verdict worth a transcription: "short" is a cough
    // and "none" is an empty room, and uploading either spends the engine on
    // nothing (and teaches the person that the button lies).
    if (verdict !== "done") { discarded(verdict); return; }
    transcribe(blob);
  };
}

async function startListening() {
  if (isListening()) return true;
  const blocked = micBlocked();
  if (blocked) {
    toast(t(blocked, blocked === "hub.mic.recorder"
      ? "No recorder in this window." : "No speech engine here"));
    if (state.voiceMode) setVoiceMode(false, { quiet: true, persist: false });
    return false;
  }
  // One voice at a time: the answer stops before the microphone opens, so the
  // window never records what it is saying.
  stopSpeaking();
  let stream = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
  } catch (e) {
    toast(t("hub.mic.denied", "I could not reach the microphone."));
    if (state.voiceMode) setVoiceMode(false, { quiet: true, persist: false });
    return false;
  }
  const mr = new MediaRecorder(stream);
  state.chunks = [];
  mr.ondataavailable = (e) => { if (e.data && e.data.size) state.chunks.push(e.data); };
  attachRecorderStop(mr);
  try {
    mr.start();
  } catch (e) {
    stream.getTracks().forEach((tr) => tr.stop());
    toast(t("hub.mic.recorder", "No recorder in this window."));
    return false;
  }
  state.recorder = mr;
  state.stream = stream;
  const ears = EARS && EARS.createVad ? EARS.createVad() : null;
  state.vad = ears;
  const ctx = ears ? startMeter(stream, ears) : null;
  state.actx = ctx;
  paintMicButtons(true);
  paintPresence();
  announce(t("hub.mic.start", "Listening."));
  return true;
}

/* The analyser is the only thing that touches the audio stream: it computes
   one RMS per frame and hands the number to the detector. No audio is kept
   here -- the MediaRecorder owns the bytes and nothing else reads them. */
function startMeter(stream, ears) {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx) return null;
  let ctx = null;
  try {
    ctx = new Ctx();
    const src = ctx.createMediaStreamSource(stream);
    const an = ctx.createAnalyser();
    an.fftSize = 1024;
    an.smoothingTimeConstant = 0.2;
    src.connect(an);
    const buf = new Float32Array(an.fftSize);
    const t0 = performance.now();
    state.tick = setInterval(() => {
      an.getFloatTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i += 1) sum += buf[i] * buf[i];
      const rms = Math.sqrt(sum / buf.length);
      const verdict = ears.push(rms, performance.now() - t0);
      if (verdict === "end" || verdict === "short" || verdict === "idle") stopMic();
    }, 50);
    return ctx;
  } catch (e) {
    if (ctx) { try { ctx.close(); } catch (err) { /* gone */ } }
    return null;   // no analyser: the person's own second press still works
  }
}

function paintMicButtons(on) {
  for (const id of ["aMic", "bMic", "cMic", "dMic"]) {
    const el = $(id);
    if (el) el.setAttribute("aria-pressed", on ? "true" : "false");
  }
}

function stopMic() {
  paintMicButtons(false);
  if (state.tick) { clearInterval(state.tick); state.tick = null; }
  const mr = state.recorder;
  state.recorder = null;
  paintPresence();
  if (mr && mr.state !== "inactive") mr.stop();
  else releaseMic();
}

function releaseMic() {
  if (state.tick) { clearInterval(state.tick); state.tick = null; }
  if (state.stream) {
    try { state.stream.getTracks().forEach((tr) => tr.stop()); } catch (e) { /* gone */ }
    state.stream = null;
  }
  if (state.actx) {
    try { state.actx.close(); } catch (e) { /* gone */ }
    state.actx = null;
  }
  paintMicButtons(false);
}

/* A recording nobody asked for: say nothing about an empty room (it was the
   window's own timer), admit a cough, and -- in voice mode only -- keep the
   ears open, because a person who chose voice mode should never have to
   press again. The 350 ms gap is the speaker's tail leaving the room. */
function discarded(verdict) {
  if (verdict === "short") toast(t("hub.mic.empty", "I did not catch that."));
  if (!state.micWanted || !state.voiceMode || state.busy) return;
  setTimeout(() => {
    if (state.micWanted && state.voiceMode && !state.busy && !isListening()) startListening();
  }, 350);
}

async function transcribe(blob) {
  try {
    const res = await fetch("/api/stt", {
      method: "POST",
      headers: { "Content-Type": blob.type || "audio/webm" },
      body: blob,
    });
    const body = await readJson(res);
    const text = String((body && body.text) || "").trim();
    if (res.status === 429) {
      toast(t("hub.mic.busy", "One at a time \u2014 try again in a moment."));
      listenAgainSoon(2000);
      return;
    }
    if (!res.ok) {
      // The console names the class of failure; repeating "I did not catch
      // that" for a missing dependency would blame the operator's voice.
      const cls = String((body && body.class) || "");
      if (cls === "unavailable") {
        state.voice = Object.assign({}, state.voice || {}, { stt: false });
        paintMics();
        toast(t("hub.mic.absent", "No speech engine here"));
      } else {
        toast(t("hub.mic.empty", "I did not catch that."));
        listenAgainSoon(800);
      }
      return;
    }
    // Car VOICE-3: the ears' own verdict. A canned line is what these
    // models say to SILENCE; sending it is how "thank you for watching"
    // becomes a prompt. Doubtful text still goes through -- the person can
    // see it and correct it, and the window says what it suspects.
    const q = (body && body.quality) || null;
    const flags = (q && q.flags) || [];
    const has = f => flags.indexOf(f) >= 0;
    const secs = Math.max(1, Math.round(Number((q && q.seconds) || 0)));
    const units = String((q && q.units) || 0);
    if (q && q.noise) {
      toast(t("hub.mic.noise",
              "That was silence, and the ear answered with a canned phrase \u2014 "
              + "I ignored it."));
      listenAgainSoon(800);
      return;
    }
    if (!text || (q && q.verdict === "empty")) {
      toast(t("hub.mic.empty", "I did not catch that."));
      listenAgainSoon(800);
      return;
    }
    if (has("thin") || has("short")) {
      toast(t("hub.mic.thin",
              "{u} words from {d}s \u2014 that sounds like the room, not you.")
        .replace("{u}", units).replace("{d}", String(secs)));
    } else if (has("fast")) {
      toast(t("hub.mic.fast",
              "{u} words out of {d}s \u2014 the ear may have filled a silence.")
        .replace("{u}", units).replace("{d}", String(secs)));
    } else if (has("repeat")) {
      toast(t("hub.mic.repeat",
              "Word-for-word what I heard last time \u2014 did you say something new?"));
    }
    // A phrase that means "give me the keyboard back" is an instruction to
    // THIS window, not a prompt: it never reaches the model.
    if (EARS && EARS.matchVoiceCommand && EARS.matchVoiceCommand(text)) {
      leaveVoice();
      return;
    }
    // Side question: /btw or /side answers from the current conversation
    // without writing history and without claiming the main turn.
    const sideMatch = /^\/(?:btw|side)(?:\s+|$)([\s\S]*)$/i.exec(text);
    if (sideMatch) {
      speakSide(sideMatch[1].trim());
      return;
    }
    if (state.busy) { state.queuedVoice = text; return; }
    sendTurn(text, "voice");
  } catch (e) {
    toast(t("hub.mic.failed", "Transcription failed."));
    listenAgainSoon(1200);
  }
}

/* The hands-free loop must survive a hiccup: a rate limit or one bad decode
   is not a reason to make the person reach for the mouse. A BUILD that cannot
   hear is -- that branch never comes back here. */
function listenAgainSoon(ms) {
  if (!state.micWanted || !state.voiceMode) return;
  setTimeout(() => {
    if (state.micWanted && state.voiceMode && !state.busy && !isListening()) startListening();
  }, ms);
}

/* A phrase that means "give me the keyboard back" (close voice, stop
   listening, switch to text -- the Chinese spellings live in voice.js): one
   sentence, then the mode is off and the microphone closes. The confirmation
   is SPOKEN -- the person asking for this is looking away from the screen. */
function leaveVoice() {
  const sentence = t("hub.voice.cmd.text", "Okay \u2014 typing from here.");
  announce(sentence);
  toast(sentence);
  setVoiceMode(false, { quiet: true });
  speak(sentence);
}

async function speakSide(question) {
  if (!question) return;
  try {
    const res = await api("/api/chat/side", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      json: { question },
    });
    const body = await readJson(res);
    const answer = body && body.ok ? String(body.answer || "") : "";
    if (!answer) { toast(t("hub.mic.failed", "Transcription failed.")); return; }
    state.history.push({ role: "assistant", content: "\u21b3 " + answer });
    paintThreads();
    speak(answer);
  } catch (e) { /* the side answer is optional; the main turn is untouched */ }
}

/* Streaming speech queue (full-duplex polish): each sentence is synthesized
   while the previous one is still playing, so the first words arrive without
   waiting for the whole answer. A barge-in clears the queue and hands the
   active microphone stream over as the next listening session (with a short
   pre-roll) instead of reopening the device from scratch. */
const streamSpeech = { gen: 0, items: [], playing: false, waiters: [] };

function streamSpeechBusy() {
  return streamSpeech.playing || streamSpeech.items.length > 0 || !!state.speaking;
}
function speechStreamReset() {
  streamSpeech.gen += 1;
  streamSpeech.items = [];
  streamSpeech.waiters = [];
}
function speechStreamInterrupt() {
  streamSpeech.gen += 1;
  streamSpeech.items = [];
  const ws = streamSpeech.waiters.splice(0);
  ws.forEach((fn) => { try { fn(); } catch (e) { /* gone */ } });
  if (state.audio) {
    try { state.audio.pause(); } catch (e) { /* gone */ }
    state.audio = null;
  }
  state.speaking = false;
}
async function fetchSpeechUrl(text, lang) {
  const sayLang = !lang || lang === "auto" ? (state.lang || "en") : lang;
  try {
    const res = await api("/api/say", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      json: { text: String(text).slice(0, 2000), lang: sayLang },
    });
    if (!res.ok) return null;
    const buf = await res.arrayBuffer();
    const mime = res.headers.get("Content-Type") || "audio/mpeg";
    return URL.createObjectURL(new Blob([buf], { type: mime }));
  } catch (e) { return null; }
}
function queueSpeechText(text, lang) {
  const clean = String(text || "").trim();
  if (!clean) return;
  const gen = streamSpeech.gen;
  streamSpeech.items.push({ gen, promise: fetchSpeechUrl(clean, lang) });
  pumpStreamSpeech();
}
async function pumpStreamSpeech() {
  if (streamSpeech.playing) return;
  streamSpeech.playing = true;
  try {
    while (streamSpeech.items.length) {
      const item = streamSpeech.items.shift();
      if (item.gen !== streamSpeech.gen) continue;
      const url = await item.promise;
      if (!url) continue;
      if (item.gen !== streamSpeech.gen) { URL.revokeObjectURL(url); continue; }
      await playSpeechUrl(url, item.gen);
    }
  } finally {
    streamSpeech.playing = false;
    if (streamSpeech.items.length) { pumpStreamSpeech(); return; }
    const ws = streamSpeech.waiters.splice(0);
    ws.forEach((fn) => { try { fn(); } catch (e) { /* gone */ } });
    if (state.voiceMode && !state.bargeHandoff && !state.busy
        && !state.speaking) autoListen();
  }
}
function playSpeechUrl(url, gen) {
  return new Promise((done) => {
    let finished = false;
    let stopBarge = null;
    const finish = () => {
      if (finished) return;
      finished = true;
      if (stopBarge) { try { stopBarge(); } catch (e) { /* gone */ } }
      URL.revokeObjectURL(url);
      if (state.audio && state.audio._streamUrl === url) {
        state.audio = null;
        state.speaking = false;
        paintPresence();
      }
      done();
    };
    const audio = new Audio(url);
    audio._streamUrl = url;
    state.audio = audio;
    state.speaking = true;
    paintPresence();
    audio.volume = Math.min(1, Math.max(0, Number((state.settings || {}).voice_volume ?? 80) / 100));
    (async () => {
      if (state.voiceMode) {
        try { stopBarge = await startBarge(audio); } catch (e) { stopBarge = null; }
      }
      if (finished || gen !== streamSpeech.gen) { finish(); return; }
      audio.onended = finish;
      audio.onerror = finish;
      audio.onpause = finish;
      try { await audio.play(); } catch (e) { finish(); }
    })();
  });
}

async function speak(text, lang) {
  const clean = String(text || "").slice(0, 2000);
  if (!clean) return;
  const sayLang = !lang || lang === "auto" ? (state.lang || "en") : lang;
  try {
    const res = await api("/api/say", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      json: { text: clean, lang: sayLang },
    });
    if (!res.ok) return;
    const buf = await res.arrayBuffer();
    const mime = res.headers.get("Content-Type") || "audio/mpeg";
    const url = URL.createObjectURL(new Blob([buf], { type: mime }));
    const audio = new Audio(url);
    state.audio = audio;
    state.speaking = true;
    paintPresence();
    audio.volume = Math.min(1, Math.max(0, Number((state.settings || {}).voice_volume ?? 80) / 100));
    // Car VOICE-1: in voice mode the window stays within reach of a person
    // who wants to cut in. The monitor notices a voice over the answer and
    // stops playback; it records NOTHING (that is the recorder's job, and it
    // starts only after the answer is silent).
    let stopBarge = state.voiceMode ? await startBarge(audio) : null;
    if (stopBarge) streamSpeech.lastStopBarge = stopBarge;
    /* The voice loop needs to know WHEN the answer stopped sounding, not
       when playback started: the microphone may only reopen after that. */
    await new Promise((done) => {
      let finished = false;
      const finish = () => {
        if (finished) return;
        finished = true;
        URL.revokeObjectURL(url);
        done();
      };
      audio.onended = finish;
      audio.onerror = finish;
      // A pause is how an interruption arrives; without this listener the
      // promise would wait for an "ended" that never comes.
      audio.onpause = finish;
      audio.play().catch(finish);
    });
    if (stopBarge) stopBarge();
  } catch (e) { /* silence is the honest fallback */ }
  finally {
    if (!state.bargeHandoff) {
      state.speaking = false;
      state.audio = null;
      paintPresence();
    }
    if (!state.bargeHandoff && state.voiceMode && !state.busy) autoListen();
  }
}

function stopSpeaking() {
  if (state.audio) {
    try { state.audio.pause(); } catch (e) { /* gone */ }
    state.audio = null;
  }
  state.speaking = false;
}

/* The interruption monitor: a SECOND, analyser-only microphone while the
   answer plays (echo-cancelled by the platform, so the speaker's own voice is
   not heard as a person). Its stream is closed the moment it fires. */
/* Shared barge handoff: the live microphone stream + rolling recorder become
   the next listening turn (pre-roll kept), the answer/queue stops, and the
   server is told to interrupt. Returns true when the stream was adopted. */
function adoptLiveCapture(stream, mr, roll, oldTimer, oldCtx) {
  if (oldTimer) clearInterval(oldTimer);
  if (oldCtx) { try { oldCtx.close(); } catch (e) { /* gone */ } }
  state.bargeHandoff = true;
  speechStreamInterrupt();
  if (state.voiceSessionId) {
    void voiceSessionPost({ id: state.voiceSessionId, action: "barge_in" }).catch(() => {});
  }
  if (!mr || mr.state === "inactive") return false;
  if (state.stream && state.stream !== stream) {
    try { state.stream.getTracks().forEach((tr) => tr.stop()); } catch (e) { /* gone */ }
  }
  if (state.actx && state.actx !== oldCtx) { try { state.actx.close(); } catch (e) { /* gone */ } }
  const ears = EARS && EARS.createVad ? EARS.createVad() : null;
  state.stream = stream;
  state.recorder = mr;
  state.chunks = roll.slice();
  state.vad = ears;
  if (ears) ears.push(0.05, 0);
  mr.ondataavailable = (e) => {
    if (e.data && e.data.size) state.chunks.push(e.data);
  };
  attachRecorderStop(mr);
  state.tick = null;
  if (ears) state.actx = startMeter(stream, ears);
  paintMicButtons(true);
  paintPresence();
  announce(t("hub.mic.start", "Listening."));
  return true;
}

/* Thinking-phase barge: while the model works (before any answer audio),
   keep a light echo-cancelled microphone monitor. If the person starts
   talking, adopt that same stream as the next listening turn and interrupt
   the running model turn — true full-duplex across thinking and speaking. */
async function startThinkMonitor() {
  if (!state.voiceMode || micBlocked() || state.recorder || state.stream) return null;
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx || !navigator.mediaDevices || typeof MediaRecorder === "undefined") return null;
  let stream = null;
  let ctx = null;
  let timer = null;
  let mr = null;
  let stopped = false;
  let handedOff = false;
  let roll = [];
  const stop = () => {
    if (stopped) return;
    stopped = true;
    if (handedOff) return;
    if (timer) { clearInterval(timer); timer = null; }
    if (mr) { try { if (mr.state !== "inactive") mr.stop(); } catch (e) { /* gone */ } mr = null; }
    if (stream) { try { stream.getTracks().forEach((tr) => tr.stop()); } catch (e) { /* gone */ } stream = null; }
    if (ctx) { try { ctx.close(); } catch (e) { /* gone */ } ctx = null; }
    if (state.thinkMonitor === stop) state.thinkMonitor = null;
  };
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    if (stopped || !state.voiceMode || state.recorder || state.audio) {
      try { stream.getTracks().forEach((tr) => tr.stop()); } catch (e) { /* gone */ }
      return null;
    }
    ctx = new Ctx();
    const src = ctx.createMediaStreamSource(stream);
    const an = ctx.createAnalyser();
    an.fftSize = 1024;
    src.connect(an);
    const buf = new Float32Array(an.fftSize);
    const barge = EARS && EARS.createBarge
      ? EARS.createBarge({ minLevel: 0.02, frames: 2, startRatio: 4.0 }) : null;
    if (!barge) { stop(); return null; }
    try {
      mr = new MediaRecorder(stream);
      mr.ondataavailable = (e) => {
        if (e.data && e.data.size) {
          roll.push(e.data);
          if (roll.length > 5) roll.shift();
        }
      };
      mr.start(100);
    } catch (e) { mr = null; roll = []; }
    timer = setInterval(() => {
      an.getFloatTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i += 1) sum += buf[i] * buf[i];
      if (!barge.push(Math.sqrt(sum / buf.length))) return;
      clearInterval(timer); timer = null;
      stopped = true;
      if (state.thinkMonitor === stop) state.thinkMonitor = null;
      handedOff = adoptLiveCapture(stream, mr, roll, null, ctx);
      if (!handedOff) {
        state.bargeHandoff = false;
        stop();
        setTimeout(() => { if (state.voiceMode) autoListen(); }, 150);
      }
    }, 50);
    state.thinkMonitor = stop;
    return stop;
  } catch (e) {
    stop();
    return null;
  }
}

function stopThinkMonitor() {
  const stop = state.thinkMonitor;
  state.thinkMonitor = null;
  if (stop) { try { stop(); } catch (e) { /* gone */ } }
}

async function startBarge(audio) {
  const Ctx = window.AudioContext || window.webkitAudioContext;
  if (!Ctx || !navigator.mediaDevices) return null;
  let stream = null;
  let ctx = null;
  let timer = null;
  let mr = null;
  let handedOff = false;
  let roll = [];
  const close = () => {
    if (handedOff) return;
    if (timer) { clearInterval(timer); timer = null; }
    if (mr) { try { if (mr.state !== "inactive") mr.stop(); } catch (e) { /* gone */ } mr = null; }
    if (stream) { try { stream.getTracks().forEach((tr) => tr.stop()); } catch (e) { /* gone */ } stream = null; }
    if (ctx) { try { ctx.close(); } catch (e) { /* gone */ } ctx = null; }
  };
  try {
    stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
    });
    // The answer may already have finished while the device was opening.
    if (audio.paused || audio.ended || state.audio !== audio || !state.voiceMode) {
      close(); return null;
    }
    ctx = new Ctx();
    const src = ctx.createMediaStreamSource(stream);
    const an = ctx.createAnalyser();
    an.fftSize = 1024;
    src.connect(an);
    const buf = new Float32Array(an.fftSize);
    const barge = EARS && EARS.createBarge ? EARS.createBarge() : null;
    if (!barge) { close(); return null; }
    // Keep a rolling recording while the answer plays: when the person cuts
    // in, this same stream and recorder become the next listening turn, so
    // the first interrupting words are not lost (true full-duplex handoff).
    if (typeof MediaRecorder !== "undefined") {
      try {
        mr = new MediaRecorder(stream);
        mr.ondataavailable = (e) => {
          if (e.data && e.data.size) {
            roll.push(e.data);
            if (roll.length > 5) roll.shift();    // ~500 ms pre-roll at 100 ms slices
          }
        };
        mr.start(100);
      } catch (e) { mr = null; roll = []; }
    }
    timer = setInterval(() => {
      an.getFloatTimeDomainData(buf);
      let sum = 0;
      for (let i = 0; i < buf.length; i += 1) sum += buf[i] * buf[i];
      if (!barge.push(Math.sqrt(sum / buf.length))) return;
      // Barge! Hand the live stream over as the next listening turn.
      clearInterval(timer); timer = null;
      const adopted = adoptLiveCapture(stream, mr, roll, null, ctx);
      ctx = null;
      handedOff = adopted;
      if (adopted) {
        handedOff = true;
      } else {
        // No recorder available: stop playback and reopen normally.
        state.bargeHandoff = false;
        try { audio.pause(); } catch (e) { /* gone */ }
        close();
        setTimeout(() => { if (state.voiceMode) autoListen(); }, 150);
      }
    }, 50);
  } catch (e) {
    close();
    return null;
  }
  return close;
}

/* ------------------------------------------------------- voice mode (HUB-7)
   The owner's ask: the middle of the window is a sphere, and clicking it is
   how a conversation starts. Voice mode is a MODE, not a one-off press: the
   orb becomes the button, the answer is spoken, the microphone reopens when
   the voice ends, and Esc (or a second click) puts the window back.
   Text keeps flowing underneath -- the reply is in the session and in the
   console either way. "Watch the words / listen only" only decides whether
   this window spends pixels on them. */
function voiceTextShown() {
  return localStorage.getItem(VOICE_TEXT_KEY) !== "0";
}

function paintVoiceMode() {
  const on = !!state.voiceMode;
  document.documentElement.dataset.voice = on ? "on" : "";
  if ($("dOrbBtn")) $("dOrbBtn").setAttribute("aria-pressed", on ? "true" : "false");
  const toggle = $("dVoiceText");
  if (toggle) {
    toggle.hidden = !on;
    toggle.setAttribute("aria-pressed", voiceTextShown() ? "true" : "false");
    toggle.textContent = voiceTextShown()
      ? t("hub.d.voice.text.on", "Words on")
      : t("hub.d.voice.text.off", "Listen only");
    toggle.title = t("hub.d.voice.text.tip", "The words stay in the conversation and in the console");
  }
  const muted = on && !voiceTextShown();
  if ($("dLast")) $("dLast").classList.toggle("mute", muted);
  // Car HUB-22: "listen only" hides the WORDS, not just the caption -- the
  // answer block is part of the words, and it stays in the DOM for a reader.
  if ($("dWords")) $("dWords").classList.toggle("mute", muted);
}

function setVoiceMode(on, opts) {
  const next = !!on;
  const quiet = !!(opts && opts.quiet);
  if (state.voiceMode === next) { paintVoiceMode(); return; }
  state.voiceMode = next;
  if (!next && state.voiceSessionId) {
    const oldId = state.voiceSessionId;
    state.voiceSessionId = "";
    state.voiceSessionSeq = 0;
    void api("/api/voice/session", {
      method: "POST", json: { id: oldId, action: "close" },
    }).catch(() => {});
  }
  state.micWanted = next;
  if (!next) {
    state.bargeHandoff = false;
    state.queuedVoice = null;
    speechStreamReset();
  }
  paintVoiceMode();
  paintPresence();
  if (next) {
    if (!quiet) announce(t("hub.d.voice.on", "Voice conversation. Speak, and I will answer out loud. Esc leaves."));
    if (!opts || opts.listen !== false) autoListen();
  } else {
    stopMic();
    stopSpeaking();
    if (!quiet) announce(t("hub.d.voice.off", "Voice conversation off."));
  }
  // Car VOICE-1: the mode is remembered for the NEXT launch, in the same
  // settings block the console reads -- one fact, never a per-window copy.
  if (!opts || opts.persist !== false) saveInput(next ? "voice" : "text");
}

function toggleVoiceText() {
  localStorage.setItem(VOICE_TEXT_KEY, voiceTextShown() ? "0" : "1");
  paintVoiceMode();
  announce(voiceTextShown()
    ? t("hub.d.voice.text.shown", "Words shown.")
    : t("hub.d.voice.text.hidden", "Words hidden; they are still in the conversation."));
}

/* Reopen the microphone only when the build can actually hear, and only
   while the person is still in voice mode (a click on Esc must win). */
function autoListen() {
  if (!state.voiceMode || isListening()) return;
  state.micWanted = true;
  if (micBlocked()) {
    // A build that cannot hear must not stay in a mode it cannot serve -- but
    // it must not rewrite the person's preference either (the engine may come
    // back with the next install).
    setVoiceMode(false, { quiet: true, persist: false });
    toast(t(micBlocked(), "No speech engine here"));
    return;
  }
  toggleMic();
}

/* A reply the person cannot see is the one thing a companion exists to say.
   The main process drops it when the window already has focus; the body is
   the first line of the answer -- never a tool argument, never the wire. */
function notifyReply(text) {
  const shell = window.aidogShell || null;
  if (!shell || !shell.notify) return;
  const flat = String(text || "").replace(/\s+/g, " ").trim();
  if (!flat) return;
  shell.notify({
    title: t("hub.notify.title", "I'm AiDog"),
    body: flat.slice(0, 180) + (flat.length > 180 ? "…" : ""),
  }).catch(() => {});
}

/* ---------------------------------------------------------------- pause */
async function setPaused(on) {
  try {
    const res = await api("/api/control", { method: "POST", json: { action: on ? "pause" : "resume" } });
    const body = await readJson(res);
    if (!res.ok) throw new Error((body.details && body.details[0]) || body.error || "failed");
    state.paused = on;
    toast(on ? t("hub.paused.ok", "I will not start a new turn until you resume me.")
             : t("hub.resumed.ok", "Back on."));
    await refreshCore();
    paintPresence();
    paintPending();
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

/* ---------------------------------------------------------------- modes */

/* Car HUB-23: one picture per layout, drawn from the shape rather than from a
   screenshot. 24x18 is enough to tell four arrangements apart at a glance, and
   it cannot go stale the way four PNGs would the first time a panel moves. */
const LAY_SHAPES = {
  cockpit: '<rect x="1" y="1" width="22" height="4" rx="1.2"/>' +
           '<rect x="1" y="7" width="8" height="10" rx="1.2"/>' +
           '<rect x="11" y="7" width="12" height="10" rx="1.2"/>',
  deck: '<rect x="1" y="1" width="22" height="3" rx="1.2"/>' +
        '<rect x="4" y="6" width="16" height="3" rx="1.2"/>' +
        '<rect x="4" y="11" width="16" height="3" rx="1.2"/>' +
        '<rect x="4" y="16" width="16" height="1" rx=".5"/>',
  studio: '<rect x="1" y="1" width="5" height="16" rx="1.2"/>' +
          '<rect x="8" y="1" width="9" height="16" rx="1.2"/>' +
          '<rect x="19" y="1" width="4" height="16" rx="1.2"/>',
  presence: '<circle cx="12" cy="9" r="4.6"/>',
};

function paintLayouts() {
  const box = $("bLays");
  if (!box) return;
  box.innerHTML = MODES.map((m) => {
    const name = t("hub.mode." + m, m);
    const why = t("hub.mode." + m + ".d", "");
    const on = m === state.mode;
    return '<button class="b-lay' + (on ? " on" : "") + '" type="button"' +
      ' data-mode="' + esc(m) + '" aria-pressed="' + (on ? "true" : "false") +
      '" aria-label="' + esc(name + (why ? " — " + why : "")) +
      '" title="' + esc(why) + '">' +
      '<svg class="b-lay-i" viewBox="0 0 24 18" aria-hidden="true" ' +
      'fill="currentColor">' + LAY_SHAPES[m] + "</svg>" +
      '<span class="b-lay-t">' + esc(name) + "</span></button>";
  }).join("");
}

function applyMode(mode) {
  state.mode = mode;
  document.documentElement.dataset.mode = mode;
  localStorage.setItem(MODE_KEY, mode);
  // Re-entering a layout opens its conversation at the newest message.
  ["aThread", "bLog", "cStream"].forEach((id) => TAILED.delete(id));
  paintLayouts();
  const sub = $("winSub");
  if (sub) sub.textContent = t("hub.win.sub", "· everyday window");
  requestAnimationFrame(() => {
    for (const id of ["aThread", "bLog", "cStream"]) {
      const el = $(id);
      if (el && el.getClientRects().length) scrollTail(el);
    }
  });
}

/* Car HUB-19: the console's word, adopted or not. ONE rule (layout.js):
   the server's valid `desktop.mode` wins over this machine's localStorage;
   a typo is ignored rather than repaired by guessing. Returns the layout the
   window now shows. */
function applyStoredMode(doc) {
  const block = (doc && typeof doc.desktop === "object" && doc.desktop) || {};
  const next = LAYOUT
    ? LAYOUT.resolve(localStorage.getItem(MODE_KEY) || "", block.mode)
    : (MODES.includes(block.mode) ? block.mode : state.mode);
  if (next !== state.mode) applyMode(next);
  return next;
}

/* A window that is ALREADY open must not sit in yesterday's layout while the
   console says otherwise: coming back to the window re-reads the one key.
   Throttled to 5 s so clicking around does not hammer the settings route, and
   it never writes back -- the value it just read is the value it adopts, so
   two windows cannot ping-pong each other. */
let layoutSyncAt = 0;
async function syncLayoutFromSettings() {
  const now = Date.now();
  if (now - layoutSyncAt < 5000) return;
  layoutSyncAt = now;
  let doc = null;
  try {
    doc = await readJson(await api("/api/settings"));
  } catch (e) {
    return;                        // offline: keep what is on screen
  }
  if (!doc || typeof doc !== "object") return;
  state.settings = Object.assign({}, state.settings || {}, doc);
  const block = (typeof doc.desktop === "object" && doc.desktop) || {};
  const follow = LAYOUT
    ? LAYOUT.shouldFollow(state.mode, block.mode)
    : (MODES.includes(block.mode) && block.mode !== state.mode);
  if (!follow) return;
  applyMode(block.mode);
  announce(t("hub.mode.followed", "Layout: ") + t("hub.mode." + block.mode, block.mode));
  applyI18n();
  paintAll();
}

function setMode(mode, persist) {
  if (!MODES.includes(mode) || mode === state.mode) return;
  applyMode(mode);
  announce(t("hub.mode.switched", "Layout: ") + t("hub.mode." + mode, mode));
  applyI18n();
  paintAll();
  if (persist !== false) saveMode(mode);
}

async function saveMode(mode) {
  try {
    const res = await api("/api/settings", { method: "POST", json: { desktop: { mode } } });
    if (!res.ok) {
      const body = await readJson(res);
      const why = (body.details && body.details[0]) || body.error || "";
      if (why) toast(t("hub.mode.local", "Layout applied here; the server kept its own: ") + why);
    }
  } catch (e) {
    if (e.code === 401) {
      toast(t("hub.mode.local.token", "Layout applied to this window; it is kept for the next launch once a key is entered."));
    }
  }
}

/* Car VOICE-1: "voice" or "text", remembered across launches. Written into
   the same `desktop` block the console reads, so the window and the console
   never keep two answers. An older console refuses the key; that is one
   failed write, not a broken window -- the mode still holds for this launch
   (the settings block is re-read, and its absence means text). */
async function saveInput(input) {
  try {
    const res = await api("/api/settings", { method: "POST", json: { desktop: { input } } });
    if (!res.ok) return;
    state.settings = Object.assign({}, state.settings, {
      desktop: Object.assign({}, (state.settings || {}).desktop || {}, { input }),
    });
  } catch (e) { /* this launch keeps the choice; the next one asks again */ }
}

async function switchModel(model) {
  hidePalette();
  try {
    const res = await api("/api/settings", { method: "POST", json: { mycore: { model } } });
    const body = await readJson(res);
    if (!res.ok) throw new Error((body.details && body.details[0]) || body.error || "failed");
    state.settings.mycore = Object.assign({}, state.settings.mycore, { model });
    paintTop();
    paintModels();
    announce(t("hub.model.switched", "Model: ") + model);
    toast(t("hub.model.switched", "Model: ") + model);
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

/* --------------------------------------------------------------- palette */
function paletteRows() {
  const rows = [{
    id: "console", grp: t("hub.pal.go", "Go to"),
    name: t("hub.cmd.console", "Open the console"),
    icon: '<rect x="1.8" y="3" width="12.4" height="10" rx="1.8"/><path d="M1.8 6.3h12.4"/>',
  }, {
    id: "new", grp: t("hub.pal.chat", "Conversation"),
    name: t("hub.cmd.new", "Start a new conversation"),
    icon: '<rect x="2.2" y="2.4" width="11.6" height="11.2" rx="2"/><path d="M8 5.4v5.2M5.4 8h5.2"/>',
  }];
  MODES.forEach((m, i) => {
    rows.push({
      id: "mode:" + m, grp: t("hub.pal.layout", "Layout"),
      name: t("hub.mode." + m, m), keys: ["⌘", String(i + 1)],
      icon: '<path d="M8 2.4l1.5 3.6 3.6 1.5-3.6 1.5L8 12.6l-1.5-3.6L2.9 7.5l3.6-1.5z"/>',
    });
  });
  /* Car V-6: pointing is cheaper than describing. The row exists only when a
     look could actually answer (switch on AND a reader on this machine): an
     entry that can only ever say "the eyes are off" is a dead click dressed as
     a feature, and a beginner would blame the product, not the switch. */
  if (state.eyes && state.eyes.enabled && state.eyes.available) {
    rows.push({
      id: "pointer", grp: t("hub.pal.look", "Look"),
      name: t("hub.cmd.pointer", "What is under my pointer?"),
      icon: '<path d="M3.2 2.6l9 4.2-3.7 1.1-1.1 3.7z"/>',
    });
  }
  rows.push({
    id: "pause", grp: t("hub.pal.leash", "Control"),
    name: state.paused ? t("hub.act.resume", "Resume me") : t("hub.act.pause", "Pause me"),
    keys: ["⌘", "."],
    icon: state.paused ? '<path d="M5.2 3.4 12 8l-6.8 4.6z"/>' : '<path d="M6 4.2v7.6M10 4.2v7.6"/>',
  });
  rows.push({
    id: "settings", grp: t("hub.pal.leash", "Control"),
    name: t("hub.cmd.settings", "Settings…"), keys: ["⌘", ","],
    icon: '<circle cx="8" cy="8" r="2.1"/><path d="M8 1.9v1.4M8 12.7v1.4M2.7 8H1.3M14.7 8h-1.4M4.2 4.2l-1-1M12.8 12.8l-1-1M11.8 4.2l1-1M3.2 12.8l1-1"/>',
  });
  for (const m of models()) {
    rows.push({
      id: "model:" + m, grp: t("hub.pal.model", "Model"), name: m,
      icon: '<rect x="4.2" y="4.2" width="7.6" height="7.6" rx="1.4"/><path d="M6.6 1.9v2.3M9.4 1.9v2.3M6.6 11.8v2.3M9.4 11.8v2.3M1.9 6.6h2.3M1.9 9.4h2.3M11.8 6.6h2.3M11.8 9.4h2.3"/>',
    });
  }
  for (const s of todaySessions().slice(0, 6)) {
    rows.push({
      id: "sess:" + s.id, grp: t("hub.pal.today", "Today"),
      name: String(s.summary || s.id),
      icon: '<path d="M3.4 4.6h9.2M3.4 8h9.2M3.4 11.4h5.6"/>',
    });
  }
  return rows;
}

function openPalette(initial) {
  state.pal.open = true;
  state.pal.i = 0;
  $("bVeil").classList.add("on");
  $("bPalette").classList.add("on");
  $("bPalInput").value = initial || "";
  renderPalette();
  requestAnimationFrame(() => $("bPalInput").focus());
}

function hidePalette() {
  state.pal.open = false;
  $("bVeil").classList.remove("on");
  $("bPalette").classList.remove("on");
}

function renderPalette() {
  const q = $("bPalInput").value.trim().toLowerCase();
  const all = paletteRows();
  const rows = q ? all.filter((r) => r.name.toLowerCase().includes(q) || r.grp.toLowerCase().includes(q)) : all;
  state.pal.items = rows;
  if (state.pal.i >= rows.length) state.pal.i = 0;
  let html = "";
  let grp = "";
  rows.forEach((r, i) => {
    if (r.grp !== grp) {
      grp = r.grp;
      html += '<div class="b-grp">' + esc(grp) + "</div>";
    }
    html += '<div class="b-row' + (i === state.pal.i ? " sel" : "") + '" role="option" aria-selected="' +
      (i === state.pal.i ? "true" : "false") + '" data-act="' + esc(r.id) + '" tabindex="-1">' +
      '<span class="b-ico"><svg width="15" height="15" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round" stroke-linejoin="round">' + r.icon + "</svg></span>" +
      '<span class="b-txt">' + esc(r.name) + "</span>" +
      '<span class="b-k">' + (r.keys || []).map((k) => '<span class="kbd">' + esc(k) + "</span>").join("") + "</span>" +
    "</div>";
  });
  $("bPalList").innerHTML = html || '<p class="b-none">' + esc(t("hub.pal.none", "Nothing matches.")) + "</p>";
}

function runPaletteRow(id) {
  hidePalette();
  if (id === "console") openConsole();
  else if (id === "new") newConversation();
  else if (id === "pointer") askAboutPointer();
  else if (id === "pause") setPaused(!state.paused);
  else if (id === "settings") openSettings();
  else if (id.startsWith("mode:")) setMode(id.slice(5));
  else if (id.startsWith("model:")) switchModel(id.slice(6));
  else if (id.startsWith("sess:")) openConsole();
}

/* Car V-6: "point at it and ask" -- one keystroke instead of a description.

   It fills the box the person is already typing in and puts the cursor there;
   it does not send. Two reasons: a suggestion that types and sends on its own
   is an action the person did not review, and the sentence is often only the
   beginning ("...is this the thing that uploads?"). Nothing here reads the
   screen -- the reading happens in the turn, through the eyes tool, so the
   console page still cannot ask for a look. */
function askAboutPointer() {
  const box = activeInput();
  if (!box) return;
  const words = t("hub.cmd.pointer", "What is under my pointer?");
  box.value = words;
  box.focus();
  try { box.setSelectionRange ? box.setSelectionRange(words.length, words.length) : 0; }
  catch (e) { /* a textarea that refuses a range is still focused */ }
  autoGrow(box);
  announce(words);
}

async function loadEyes() {
  try {
    const d = await readJson(await api("/api/eyes"));
    state.eyes = { enabled: !!(d && d.enabled), available: !!(d && d.available) };
  } catch (e) {
    state.eyes = { enabled: false, available: false };   // unknown is not "on"
  }
}

/* -------------------------------------------------------------- settings */
function openSettings() {
  paintModels();
  paintVoiceSettings();
  paintSettingsVersion();
  $("bVeil").classList.add("on");
  $("bSettings").classList.add("on");
  requestAnimationFrame(() => $("bSetClose").focus());
}

function hideSettings() {
  $("bVeil").classList.remove("on");
  $("bSettings").classList.remove("on");
}

function paintModels() {
  if (!$("bSetModels")) return;
  const cur = modelName();
  $("bSetModels").innerHTML = models().map((m) => (
    '<button class="chip b-model' + (m === cur ? " on" : "") + '" type="button" aria-pressed="' +
    (m === cur ? "true" : "false") + '" data-model="' + esc(m) + '">' + esc(m) + "</button>"
  )).join("");
  const langs = ["en", "zh"];   // the packs that ship; a new pack appears here
  // Car I18N-1: a language is named in ITS OWN language. The chips used to be
  // labelled from the pack currently loaded, so a Chinese reader sitting in an
  // English window had to recognise the English word "Chinese" to find their
  // own language — the one label that must work without reading the interface
  // was the only one that required it. The current-language name stays as the
  // tooltip, so hover still says what it is in the language you are in.
  const autonym = { en: "English", zh: "\u4e2d\u6587" };
  $("bLangs").innerHTML = langs.map((l) => (
    '<button class="b-lang' + (l === state.lang ? " on" : "") + '" type="button" aria-pressed="' +
    (l === state.lang ? "true" : "false") + '" data-lang="' + l +
    '" title="' + esc(t("hub.lang." + l, l)) + '">' +
    esc(autonym[l] || t("hub.lang." + l, l)) + "</button>"
  )).join("");
}

/* Car HUB-29: the same two voice engine choices the console's Media card
   offers (ears + spoken replies), written through the same settings route.
   A Desktop user should not have to open the console to pick an engine. */
function paintVoiceSettings() {
  const media = (state.settings && typeof state.settings.media === "object" && state.settings.media) || {};
  const dcfg = (state.settings && typeof state.settings.desktop === "object" && state.settings.desktop) || {};
  const auto = $("bAutoListen");
  if (auto) auto.checked = dcfg.auto_listen === true;
  const stt = $("bSttEngine");
  const tts = $("bTtsEngine");
  if (stt) {
    const cur = ["auto", "sensevoice", "whisper"].includes(media.stt_engine) ? media.stt_engine : "auto";
    if (Array.from(stt.options).some((o) => o.value === cur)) stt.value = cur;
  }
  if (tts) {
    const cur = ["edge", "byok"].includes(media.tts_engine) ? media.tts_engine : "edge";
    if (Array.from(tts.options).some((o) => o.value === cur)) tts.value = cur;
  }
}

async function saveVoiceEngine(field, value) {
  const media = (state.settings && typeof state.settings.media === "object" && state.settings.media) || {};
  try {
    const res = await api("/api/settings", { method: "POST", json: { media: { [field]: value } } });
    if (!res.ok) throw new Error("refused");
    state.settings.media = Object.assign({}, media, { [field]: value });
    paintVoiceSettings();
    toast(t("hub.saved", "Saved."));
  } catch (e) {
    paintVoiceSettings();
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.set.saveFail", "That setting was not saved."));
  }
}

async function saveAutoListen(on) {
  const dcfg = (state.settings && typeof state.settings.desktop === "object" && state.settings.desktop) || {};
  const next = !!on;
  try {
    const res = await api("/api/settings", { method: "POST", json: { desktop: { auto_listen: next } } });
    if (!res.ok) throw new Error("refused");
    state.settings.desktop = Object.assign({}, dcfg, { auto_listen: next });
    if (!next && state.voiceMode) setVoiceMode(false, { quiet: true, persist: false });
    paintVoiceSettings();
    toast(t("hub.saved", "Saved."));
  } catch (e) {
    paintVoiceSettings();
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.set.saveFail", "That setting was not saved."));
  }
}

function paintSettingsVersion() {
  const el = $("bSetVer");
  if (!el) return;
  const shellV = state.shellVersion || "";
  const consoleV = (state.status && state.status.version) ||
    (state.version && state.version.installed) || "";
  if (shellV && consoleV && shellV !== consoleV) {
    el.textContent = "v" + shellV + " \u00b7 console v" + consoleV;
    el.title = "Desktop v" + shellV + " \u00b7 console v" + consoleV;
    return;
  }
  const v = shellV || consoleV;
  el.textContent = v ? "v" + v : "\u2014";
  el.title = "";
}

function updateErrLine(d) {
  const err = String((d && d.error) || "unknown error");
  if (err === "HTTPError") {
    const code = (d && d.error_status != null) ? String(d.error_status) : "?";
    return t("upd.checkHttp",
      "GitHub refused the update check (HTTP {code}) — try again in a moment")
      .replace("{code}", code);
  }
  if (err === "URLError" || err === "TimeoutError" || /timeout/i.test(err)) {
    return t("upd.checkNet",
      "could not reach GitHub for an update check — check network or proxy");
  }
  return t("upd.checkFail", "update check failed: {e}").replace("{e}", err);
}

/* v0.5.214: update preflight test. Before we offer an update the page asks
   the console it is attached to whether it is answering and which version it
   runs; a dead console is stated in the update status instead of a generic
   "update check failed". Shell bridge optional (browser/older shells). */
async function updatePreflight() {
  const shell = window.aidogShell;
  if (shell && typeof shell.consoleHealth === "function") {
    try {
      const h = await shell.consoleHealth();
      if (h && h.ok) {
        state.preflight = { ok: true, version: String(h.version || "") };
        return state.preflight;
      }
      state.preflight = { ok: false, version: "", error: String((h && h.error) || "not answering") };
      return state.preflight;
    } catch (e) {
      state.preflight = { ok: false, version: "", error: String((e && e.message) || e) };
      return state.preflight;
    }
  }
  try {
    const res = await fetch("/api/health");
    const body = await res.json().catch(() => ({}));
    const ok = res.ok && body && body.status === "ok";
    state.preflight = { ok, version: String((body && body.version) || ""),
      error: ok ? "" : ("HTTP " + res.status) };
  } catch (e) {
    state.preflight = { ok: false, version: "", error: String((e && e.message) || e) };
  }
  return state.preflight;
}

async function checkForUpdatesDesktop() {
  const btn = $("bUpdateCheck");
  if (btn) btn.disabled = true;
  try {
    const pre = await updatePreflight();
    if (!pre.ok) {
      setUpdStatus(t("upd.preflightFail",
        "the local console is not answering ({e}) \u2014 reopen AiDog and try again")
        .replace("{e}", String(pre.error || "not answering").slice(0, 80)), true);
      toast(t("upd.preflightFail",
        "the local console is not answering ({e}) \u2014 reopen AiDog and try again")
        .replace("{e}", String(pre.error || "not answering").slice(0, 80)));
      return;
    }
    const res = await fetch("/api/version?fresh=1");
    if (!res.ok) throw new Error("HTTP " + res.status);
    const d = await res.json();
    if (!d || typeof d !== "object") throw new Error("bad payload");
    state.version = d;
    paintVersion();
    paintSettingsVersion();
    if (d.update_available === true) {
      openUpdPanel();
    } else if (shellIsOlder(d.latest)) {
      await runShellOnlyUpdate(d.latest, false);
    } else if (d.update_available === false) {
      toast(t("hub.upd.latest", "you are up to date (v{v})")
        .replace("{v}", String(d.installed || "")));
    } else {
      toast(updateErrLine(d));
    }
  } catch (e) {
    toast(t("upd.checkFail", "update check failed: {e}")
      .replace("{e}", t("err.network", "cannot reach the local console")));
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function saveAutoUpdateDesktop(on) {
  const next = !!on;
  try {
    const res = await api("/api/settings", { method: "POST", json: { update: { auto: next } } });
    if (!res.ok) throw new Error("refused");
    state.settings.update = Object.assign({}, state.settings.update || {}, { auto: next });
    paintSettingsAuto();
    if (next) scheduleAutoUpdateNext(1500);
    else if (state.autoUpdateTimer) { clearTimeout(state.autoUpdateTimer); state.autoUpdateTimer = null; }
    toast(t("hub.saved", "Saved."));
  } catch (e) {
    paintSettingsAuto();
    toast(t("hub.set.saveFail", "That setting was not saved."));
  }
}

async function saveAutoUpdateHoursDesktop(raw) {
  const n = Number(raw);
  if (!Number.isInteger(n) || n < 1 || n > 24) {
    paintSettingsAuto();
    toast(t("hub.set.saveFail", "That setting was not saved."));
    return;
  }
  try {
    const res = await api("/api/settings", { method: "POST", json: { update: { interval_hours: n } } });
    if (!res.ok) throw new Error("refused");
    state.settings.update = Object.assign({}, state.settings.update || {}, { interval_hours: n });
    paintSettingsAuto();
    scheduleAutoUpdateNext(n * 3600000);
    toast(t("hub.saved", "Saved."));
  } catch (e) {
    paintSettingsAuto();
    toast(t("hub.set.saveFail", "That setting was not saved."));
  }
}

function stackResultTextDesktop(doc) {
  if (doc && doc.pending) return t("act.stackPending",
    "core is ready; the bot service waits for its Bot Token and allowlist");
  if (doc && doc.ok) return t("act.stackOk",
    "AiDog is active — console, chat service and watchdog are running");
  const parts = [];
  if (doc && doc.error) parts.push(String(doc.error));
  if (doc && Array.isArray(doc.errors) && doc.errors.length)
    parts.push(doc.errors.join(", "));
  return t("act.stackFail", "could not activate AiDog: {e}")
    .replace("{e}", parts.join(" · ") || "unknown error");
}

async function activateStack(silent) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const msg = $("bActivateMsg");
  const btn = $("bActivate");
  if (!token) {
    const note = t("act.stackNoToken",
      "This browser has no console token yet — if this folder already has one, paste it in Settings → Access (no need to create another); otherwise use CREATE MY KEY");
    if (msg) msg.textContent = note;
    if (!silent) toast(note);
    return null;
  }
  if (btn) btn.disabled = true;
  if (msg && !silent) msg.textContent = t("act.stackBusy", "starting AiDog services…");
  try {
    const res = await api("/api/services/activate", { method: "POST", json: {} });
    const doc = await readJson(res);
    if (!res.ok && (!doc || (!doc.console && !doc.errors))) {
      throw new Error((doc && doc.error) || ("HTTP " + res.status));
    }
    const text = stackResultTextDesktop(doc);
    if (msg) msg.textContent = text;
    if (!silent || (doc && Array.isArray(doc.actions) && doc.actions.length)) {
      toast(text);
    }
    try { await refreshCore(); paintAll(); } catch (e) { /* keep */ }
    return doc;
  } catch (e) {
    const raw = String((e && e.message) || e).slice(0, 120);
    const text = /store locked/i.test(raw)
      ? t("act.storeLocked",
          "secrets.env is locked \u2014 restore the passphrase file for this computer, then try again")
      : t("act.stackFail", "could not activate AiDog: {e}").replace("{e}", raw);
    if (msg) msg.textContent = text;
    if (!silent) toast(text);
    return null;
  } finally {
    if (btn) btn.disabled = false;
  }
}

function paintSettingsAuto() {
  const u = (state.settings && state.settings.update) || {};
  const box = $("bAutoUpdate");
  if (box) box.checked = u.auto === true;
  const hours = $("bAutoUpdateHours");
  if (hours) hours.value = String(autoUpdateHours());
}

async function loadAutoStartDesktop() {
  const row = $("bAutoStartRow");
  const box = $("bAutoStart");
  const shell = window.aidogShell;
  if (!row) return;
  if (!shell || typeof shell.getAutoStart !== "function") {
    row.hidden = true;
    return;
  }
  try {
    const res = await shell.getAutoStart();
    if (!res || res.supported === false) { row.hidden = true; return; }
    row.hidden = false;
    if (box) box.checked = !!res.on;
  } catch (e) { row.hidden = true; }
}

async function saveAutoStartDesktop(on) {
  const shell = window.aidogShell;
  if (!shell || typeof shell.setAutoStart !== "function") return;
  try {
    const res = await shell.setAutoStart(!!on);
    if (!res || res.ok === false) throw new Error("refused");
    const box = $("bAutoStart");
    if (box) box.checked = !!res.on;
  } catch (e) {
    toast(t("upd.autostartFail", "could not change the startup setting"));
    await loadAutoStartDesktop();
  }
}

async function setLang(lang) {
  try {
    const res = await api("/api/settings", { method: "POST", json: { language: lang } });
    if (!res.ok) throw new Error("refused");
    state.lang = lang;
    await loadPack();
    applyI18n();
    paintAll();
    paintModels();
  } catch (e) {
    toast(t("hub.failed", "That did not work."));
  }
}

/* --------------------------------------------------------------- console */
/* Car HUB-9: "Open the console" asked the shell to show THIS window -- a
   no-op on a page that is already visible, which left a beginner holding a
   button that did nothing. The shell serves the console on the same origin
   (same token, same packs, same settings), so the honest action is to go
   there; the console carries the way back (#backToWindow). */
function openConsole() {
  window.location.assign("/");
}

/* ------------------------------------------------------------ window bits */
function bindWindow() {
  const shell = window.aidogShell || null;
  $("winHide").addEventListener("click", () => shell && shell.hideWindow ? shell.hideWindow() : window.close());
  $("winMin").addEventListener("click", () => shell && shell.minimize ? shell.minimize() : null);
  $("winMax").addEventListener("click", () => shell && shell.toggleMaximize ? shell.toggleMaximize() : null);
  $("winHud").addEventListener("click", () => shell && shell.collapseToHud ? shell.collapseToHud() : null);
  $("winConsole").addEventListener("click", openConsole);
  // Car HUB-11: a frameless window on Windows/Linux has no OS title bar, so
  // the double-click-to-maximize every Windows user expects has to live in
  // the title row. On macOS the system owns that gesture (`hiddenInset`).
  const bar = document.querySelector(".winbar");
  if (bar && shell && shell.toggleMaximize
      && document.documentElement.dataset.platform !== "darwin") {
    bar.addEventListener("dblclick", (event) => {
      if (event.target.closest("button")) return;
      shell.toggleMaximize();
    });
  }
}

/* A tool card expands on request only (rule 2: producing something never
   opens anything by itself). The header owns the state; CSS owns the look. */
function toggleToolCard(head) {
  const card = head.parentElement;
  const open = card.classList.toggle("open");
  head.setAttribute("aria-expanded", open ? "true" : "false");
}

/* One canvas view at a time: the tabs and the artifact chip both call this. */
function setCanvasView(view) {
  const canvas = document.querySelector(".c-canvas");
  if (!canvas || !view) return;
  canvas.dataset.view = view;
  for (const x of document.querySelectorAll(".c-tab")) {
    const on = x.dataset.view === view;
    x.classList.toggle("on", on);
    x.setAttribute("aria-selected", on ? "true" : "false");
  }
}

/* ------------------------------------------------------------------ bind */
function bind() {
  bindWindow();

  /* cockpit */
  $("aModel").addEventListener("click", (e) => {
    e.stopPropagation();
    const menu = $("aMenu");
    const open = menu.hidden;
    menu.hidden = !open;
    $("aModel").setAttribute("aria-expanded", open ? "true" : "false");
    if (open) {
      $("aMenuList").innerHTML = models().map((m) => (
        '<button class="a-mi" type="button" data-m="' + esc(m) + '" aria-selected="' + (m === modelName() ? "true" : "false") + '">' +
          '<span class="a-mn">' + esc(m) + "</span>" +
          '<svg class="a-tick" width="13" height="13" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M3.4 8.6l3.1 3 6.1-7"/></svg>' +
        "</button>"
      )).join("");
    }
  });
  $("aMenuList").addEventListener("click", (e) => {
    const b = e.target.closest("[data-m]");
    if (!b) return;
    $("aMenu").hidden = true;
    $("aModel").setAttribute("aria-expanded", "false");
    switchModel(b.dataset.m);
  });
  $("aDrawerBtn").addEventListener("click", () => {
    state.drawerOff = !state.drawerOff;
    $("aDrawer").hidden = state.drawerOff;
    $("aDrawerBtn").setAttribute("aria-pressed", state.drawerOff ? "false" : "true");
  });
  $("aSearch").addEventListener("click", () => openPalette(""));
  $("aConsole").addEventListener("click", openConsole);
  // Car ANNOUNCE-1: the chip opens the note; the note's foot offers the two
  // honest moves — "read it" (close) and "do not show this one again" (write
  // settings.update.dismissed, the same fact the console reads).
  $("aUpd").addEventListener("click", openUpdPanel);
  $("updPanelGot").addEventListener("click", updDismiss);
  $("updPanelClose").addEventListener("click", closeUpdPanel);
  $("updPanelConsole").addEventListener("click", () => { closeUpdPanel(); openConsole(); });
  if ($("updPanelUpdate")) $("updPanelUpdate").addEventListener("click", updApplyFromPanel);
  if ($("bUpdateCheck")) $("bUpdateCheck").addEventListener("click", checkForUpdatesDesktop);
  if ($("bAutoUpdate")) $("bAutoUpdate").addEventListener("change", (e) => saveAutoUpdateDesktop(e.target.checked));
  if ($("bAutoUpdateHours")) $("bAutoUpdateHours").addEventListener("change", (e) => saveAutoUpdateHoursDesktop(e.target.value));
  if ($("bAutoStart")) $("bAutoStart").addEventListener("change", (e) => saveAutoStartDesktop(e.target.checked));
  if ($("bActivate")) $("bActivate").addEventListener("click", () => activateStack(false));
  if ($("stackAlertBtn")) $("stackAlertBtn").addEventListener("click", async () => {
    const b = $("stackAlertBtn");
    if (b) b.disabled = true;
    try { await activateStack(false); } finally { if (b) b.disabled = false; }
  });
  if (window.aidogShell && typeof window.aidogShell.onUpdateProgress === "function") {
    window.aidogShell.onUpdateProgress(paintShellUpdateProgress);
  }
  if ($("bSttEngine")) $("bSttEngine").addEventListener("change", (e) => saveVoiceEngine("stt_engine", e.target.value));
  if ($("bTtsEngine")) $("bTtsEngine").addEventListener("change", (e) => saveVoiceEngine("tts_engine", e.target.value));
  if ($("bAutoListen")) $("bAutoListen").addEventListener("change", (e) => saveAutoListen(e.target.checked));
  $("aSend").addEventListener("click", sendFromActive);
  $("aStop").addEventListener("click", stopTurn);
  $("aMic").addEventListener("click", toggleMic);
  $("aText").addEventListener("input", (e) => autoGrow(e.target));
  $("aText").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendFromActive(); }
  });
  $("aThread").addEventListener("click", (e) => {
    const b = e.target.closest(".a-th");
    if (b) toggleToolCard(b);
  });
  for (const tab of document.querySelectorAll(".a-tab")) {
    tab.addEventListener("click", () => {
      state.drawerTab = tab.dataset.tab;
      for (const x of document.querySelectorAll(".a-tab")) {
        const on = x.dataset.tab === state.drawerTab;
        x.classList.toggle("on", on);
        x.setAttribute("aria-selected", on ? "true" : "false");
      }
      for (const p of document.querySelectorAll(".a-pane")) {
        p.classList.toggle("on", p.dataset.pane === state.drawerTab);
      }
    });
  }

  /* deck */
  $("bGo").addEventListener("click", sendFromActive);
  $("bInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); sendFromActive(); }
  });
  $("bMic").addEventListener("click", toggleMic);
  $("bPaletteBtn").addEventListener("click", () => openPalette(""));
  $("bSlashBtn").addEventListener("click", () => openPalette("/"));
  // Car I18N-1: ONE sheet, four doors. Binding by the shared hook means a
  // layout cannot quietly lose its way into settings the way three of them
  // had (only the deck shipped a gear).
  for (const el of document.querySelectorAll("[data-settings]")) {
    el.addEventListener("click", openSettings);
  }
  $("bCopyBtn").addEventListener("click", async () => {
    const last = lastAssistant();
    if (!last) return;
    try {
      await navigator.clipboard.writeText(String(last.content || ""));
      toast(t("hub.copied", "Copied."));
    } catch (e) {
      toast(t("hub.copy.failed", "The clipboard refused."));
    }
  });
  $("bSetClose").addEventListener("click", hideSettings);
  $("bSetModels").addEventListener("click", (e) => {
    const b = e.target.closest("[data-model]");
    if (b) switchModel(b.dataset.model);
  });
  $("bLangs").addEventListener("click", (e) => {
    const b = e.target.closest("[data-lang]");
    if (b) setLang(b.dataset.lang);
  });
  $("bVeil").addEventListener("click", () => { hidePalette(); hideSettings(); });
  $("bPalInput").addEventListener("input", renderPalette);
  $("bPalInput").addEventListener("keydown", (e) => {
    const rows = state.pal.items;
    if (e.key === "ArrowDown") {
      e.preventDefault();
      state.pal.i = rows.length ? (state.pal.i + 1) % rows.length : 0;
      renderPalette();
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      state.pal.i = rows.length ? (state.pal.i - 1 + rows.length) % rows.length : 0;
      renderPalette();
    } else if (e.key === "Enter") {
      e.preventDefault();
      const row = rows[state.pal.i];
      if (row) runPaletteRow(row.id);
    } else if (e.key === "Escape") {
      hidePalette();
    }
  });
  $("bPalList").addEventListener("click", (e) => {
    const b = e.target.closest("[data-act]");
    if (b) runPaletteRow(b.dataset.act);
  });
  $("bPalEsc").addEventListener("click", hidePalette);

  /* studio */
  $("cSend").addEventListener("click", sendFromActive);
  $("cStop").addEventListener("click", stopTurn);
  $("cMic").addEventListener("click", toggleMic);
  $("cTa").addEventListener("input", (e) => autoGrow(e.target));
  $("cTa").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendFromActive(); }
  });
  $("cNew").addEventListener("click", newConversation);
  $("cConsole").addEventListener("click", openConsole);
  $("cArtOpen").addEventListener("click", openConsole);
  $("cSplit").addEventListener("click", () => {
    state.canvas = state.canvas === "split" ? "one" : "split";
    $("cSplit").setAttribute("aria-pressed", state.canvas === "split" ? "true" : "false");
    document.querySelector(".c-canvas").dataset.view = state.canvas;
  });
  for (const tab of document.querySelectorAll(".c-tab")) {
    tab.addEventListener("click", () => setCanvasView(tab.dataset.view));
  }
  if ($("cStream")) {
    $("cStream").addEventListener("click", (e) => {
      const chip = e.target.closest(".c-chip-open");
      if (chip) { setCanvasView(chip.dataset.view); return; }
      const head = e.target.closest(".c-tool-h");
      if (head) toggleToolCard(head);
    });
  }
  if ($("cTree")) {
    $("cTree").addEventListener("click", (e) => {
      const row = e.target.closest(".c-frow");
      if (!row) return;
      state.fileSel = row.dataset.file || "";
      paintStudioFiles();
    });
  }
  for (const x of document.querySelectorAll(".c-check-h")) {
    x.addEventListener("click", () => {
      const on = x.getAttribute("aria-expanded") === "true";
      x.setAttribute("aria-expanded", on ? "false" : "true");
      const d = x.parentElement.querySelector(".c-check-d");
      if (d) d.classList.toggle("on", !on);
    });
  }

  /* presence */
  $("dInput").addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); sendFromActive(); }
  });
  $("dForm").addEventListener("submit", (e) => { e.preventDefault(); sendFromActive(); });
  $("dMic").addEventListener("click", toggleMic);
  /* Car HUB-7: the sphere IS the door to a voice conversation. */
  $("dOrbBtn").addEventListener("click", () => setVoiceMode(!state.voiceMode));
  $("dVoiceText").addEventListener("click", toggleVoiceText);
  // Car HUB-22: the block decides for itself whether a fade is needed, and it
  // decides again every time the reader moves. Passive: reading must never
  // block a scroll.
  $("dAnswer").addEventListener("scroll", markWords, { passive: true });
  $("dShot").addEventListener("click", screenshot);
  const shotChip = $("dAttach");
  if (shotChip) {
    shotChip.addEventListener("click", clearShot);
    shotChip.addEventListener("keydown", (e) => {
      if (e.key === "Enter" || e.key === " ") { e.preventDefault(); clearShot(); }
    });
  }
  $("dTodo").addEventListener("click", () => openPalette(""));
  $("dHist").addEventListener("click", () => {
    const peek = $("dPeek");
    const on = !peek.classList.contains("on");
    peek.classList.toggle("on", on);
    $("dHist").setAttribute("aria-expanded", on ? "true" : "false");
  });
  $("dFold").addEventListener("click", () => {
    const shell = window.aidogShell || null;
    if (shell && shell.collapseToHud) shell.collapseToHud();
    else toast(t("hub.d.fold.only", "Folding into the HUD needs the desktop shell."));
  });
  /* Car HUB-9: the first steps' two actions -- the model row goes to the one
     place a model is configured (the console, landed on Settings with its
     first-run strip), and the block can be put away for good. */
  if ($("dFirstHide")) {
    $("dFirstHide").addEventListener("click", () => {
      try { localStorage.setItem(FIRST_KEY, "1"); }
      catch (e) { /* private mode: this visit only */ }
      paintFirst();
    });
  }
  if ($("dFirstModelGo")) {
    $("dFirstModelGo").addEventListener("click", () => {
      window.location.assign("/?firstrun=1");
    });
  }

  /* delegation: rows that only the console can finish */
  document.addEventListener("click", (e) => {
    const hint = e.target.closest(".a-hint[data-fill]");
    if (hint) {
      const ta = $("aText");
      ta.value = hint.dataset.fill;
      autoGrow(ta);
      ta.focus();
      return;
    }
    if (e.target.closest("#aAllow") || e.target.closest("#aLater")) { openConsole(); return; }
    const t1 = e.target.closest("[data-console]");
    if (t1) { openConsole(); return; }
    const t2 = e.target.closest("[data-mode]");
    if (t2 && t2.dataset.mode) { setMode(t2.dataset.mode); return; }
    const t3 = e.target.closest("[data-sess]");
    if (t3) { resumeSession(t3.dataset.sess); return; }
    if (!e.target.closest("#aMenu") && !e.target.closest("#aModel")) {
      const menu = $("aMenu");
      if (menu && !menu.hidden) { menu.hidden = true; $("aModel").setAttribute("aria-expanded", "false"); }
    }
  });

  /* door */
  $("doorGo").addEventListener("click", useToken);
  $("doorMint").addEventListener("click", mintToken);
  $("doorClose").addEventListener("click", closeDoor);
  $("doorInput").addEventListener("keydown", (e) => { if (e.key === "Enter") useToken(); });

  document.addEventListener("keydown", onKey);
}

function paintShotChip() {
  const el = $("dAttach");
  if (!el) return;
  if (state.shot) {
    el.textContent = t("hub.d.attach", "screenshot 1") + " \u00d7";
    el.title = t("hub.shot.remove", "Click to remove this screenshot");
    el.classList.add("on");
    el.setAttribute("role", "button");
    el.setAttribute("tabindex", "0");
  } else {
    el.textContent = "";
    el.title = "";
    el.classList.remove("on");
    el.removeAttribute("role");
    el.removeAttribute("tabindex");
  }
}

function clearShot() {
  state.shot = "";
  paintShotChip();
  toast(t("hub.shot.removed", "Screenshot removed — take another one whenever you like."));
}

async function screenshot() {
  const shell = window.aidogShell || null;
  if (!shell || !shell.captureWindow) {
    toast(t("hub.shot.only", "Screenshots need the desktop shell."));
    return;
  }
  const res = await shell.captureWindow();
  if (res && res.ok) {
    state.shot = String(res.path || "");
    paintShotChip();
    toast(t("hub.shot.saved", "Saved: ") + res.path);
  } else {
    toast(t("hub.shot.failed", "The screenshot did not work."));
  }
}

/* ------------------------------------------------------------------- key */
function onKey(e) {
  const meta = e.metaKey || e.ctrlKey;
  const inField = e.target && /^(INPUT|TEXTAREA)$/.test(e.target.tagName);
  if (meta && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (state.pal.open) hidePalette(); else openPalette("");
    return;
  }
  if (meta && e.shiftKey && e.key.toLowerCase() === "n") {
    e.preventDefault();
    newConversation();
    return;
  }
  if (meta && e.key === ",") {
    e.preventDefault();
    openSettings();
    return;
  }
  if (meta && ["1", "2", "3", "4"].includes(e.key)) {
    e.preventDefault();
    setMode(MODES[Number(e.key) - 1]);
    return;
  }
  if (e.key === "Escape") {
    if (state.pal.open) { hidePalette(); return; }
    if ($("bSettings").classList.contains("on")) { hideSettings(); return; }
    if (!$("door").hidden) { closeDoor(); return; }
    if (state.busy) { stopTurn(); return; }
    if (state.voiceMode) { setVoiceMode(false); return; }
  }
  if (!inField && e.key === "/" && state.mode === "deck") {
    e.preventDefault();
    openPalette("/");
  }
}

/* ------------------------------------------------------------------ door */
/* Car HUB-8: the person who lands on this door has a 401 in hand and no idea
   where a 43-character string lives. The install folder is a loopback fact
   (/api/console -> repo), so the door can name the exact file. It names the
   FILE, never the value: this window reads no secret. */
function secretPath() {
  const repo = String(state.consoleRepo || "").replace(/[\\/]+$/, "");
  if (!repo) return "";
  const win = /^[A-Za-z]:[\\/]/.test(repo) || (repo.indexOf("\\") >= 0 && repo.indexOf("/") < 0);
  return repo + (win ? "\\" : "/") + "secrets.env";
}

/* Car HUB-8b: the same lesson as the console's Access card — an encrypted
   store cannot be searched, and the folder has two honest spellings. The
   window asks the server for its recipe instead of guessing from a path. */
function paintDoorWhere() {
  const el = $("doorWhere");
  if (!el) return;
  const rec = state.tokenRecipe;
  const file = secretPath();
  let text = "";
  if (rec && rec.lines && rec.lines.length) {
    const plain = String(rec.store || "") === "plain";
    const posix = (rec.lines.find(l => l.os === "posix") || {}).cmd || "";
    const folder = String(rec.folder_win || rec.folder || "");
    text = plain
      ? t("hub.door.where", "The key is the WEB_TOKEN= line in: ") + (rec.file_win || file)
      : t("hub.door.cmd", "The key is what this prints (run it in the install folder): ")
        + posix + (folder ? "\n" + t("hub.door.folder", "folder: ") + folder : "");
    if (String(rec.store || "") === "locked" && rec.passphrase) {
      text += "\n" + t("hub.door.pass", "the store cannot answer until this passphrase file is back: ")
        + String(rec.passphrase);
    }
  } else if (file) {
    text = t("hub.door.where", "The key is the WEB_TOKEN= line in: ") + file;
  }
  el.textContent = text;
  el.hidden = !text;
}

async function loadConsoleFacts() {
  try {
    const d = await readJson(await api("/api/console"));
    const repo = String((d && d.repo) || "");
    if (repo) state.consoleRepo = repo;
  } catch (e) { /* keep the last fact; the door stays honest without it */ }
  try {
    // Loopback read, no token: the recipe the console's own Access card uses.
    const s = await readJson(await api("/api/setup"));
    state.tokenRecipe = (s && s.token_recipe) || null;
    // Car HUB-9: presence only -- does this console already HAVE a key? It
    // decides whether the door says "paste it" or "create one".
    state.tokenSet = (s && typeof s.token_set === "boolean") ? s.token_set : null;
    // The server's OWN verdict, not one item re-read on the client. A real Mac
    // proved why on 2026-12-12: nothing listened on the shipped gateway port
    // except an unrelated service answering 404, so `model_endpoint` read
    // `reachable` while `/api/setup` said `ready: false` and no model key
    // existed. "An endpoint answered" and "a model answers me" are two facts.
    state.setupReady = (s && typeof s.ready === "boolean") ? s.ready : null;
  } catch (e) {
    state.tokenRecipe = null;
    state.tokenSet = null;
    state.setupReady = null;
  }
  paintDoorWhere();
  paintDoorNote();
  paintFirst();
}

/* Car HUB-9: the note belongs to the person, not to a status code. A first
   open has no key stored at all (not a refusal), and the console may have
   nothing to paste yet -- so the sentence comes from /api/setup's own
   `token_set`, never from a guess. Unknown stays generic; a refused key
   (the 401 paths) keeps its own sentence. */
function paintDoorNote() {
  const el = $("doorNote");
  if (!el) return;
  if (state.doorReason) {
    el.textContent = state.doorReason;
    el.classList.add("err");
    return;
  }
  el.classList.remove("err");
  if (state.tokenSet === true) {
    el.textContent = t("hub.door.has",
      "This console already has a key — paste it here. Where it lives is below.");
  } else if (state.tokenSet === false) {
    el.textContent = t("hub.door.none",
      "This console has no key yet — CREATE ONE HERE makes one on this machine.");
  } else {
    el.textContent = t("hub.door.first",
      "No key is saved in this window yet. Paste the console's key, or create one here.");
  }
}

function openDoor(reason) {
  state.doorReason = reason || "";
  $("doorNote").textContent = state.doorReason;
  $("doorNote").classList.remove("err");
  $("doorInput").value = localStorage.getItem(TOKEN_KEY) || "";
  $("door").hidden = false;
  paintDoorWhere();
  paintDoorNote();
  requestAnimationFrame(() => $("doorInput").focus());
}

function closeDoor() {
  $("door").hidden = true;
}

async function useToken() {
  const tok = $("doorInput").value.trim();
  if (!tok) return;
  if (!tokenHeaderSafe(tok)) {
    $("doorNote").textContent = t("hub.door.badChars",
      "That does not look like an access token — paste only the WEB_TOKEN value (letters, digits and symbols, no spaces or other text).");
    $("doorNote").classList.add("err");
    return;
  }
  localStorage.setItem(TOKEN_KEY, tok);
  try {
    const res = await api("/api/console");
    if (!res.ok) throw new Error("refused");
    closeDoor();
    toast(t("hub.door.ok", "This window is unlocked."));
    saveMode(state.mode);
    await refreshAll();
    paintAll();
  } catch (e) {
    localStorage.removeItem(TOKEN_KEY);
    $("doorNote").textContent = t("hub.door.bad", "That token was refused. Paste the current one.");
    $("doorNote").classList.add("err");
  }
}

async function mintToken() {
  try {
    const res = await fetch("/api/setup/token", {
      method: "POST", headers: { "Content-Type": "application/json" }, body: "{}",
    });
    const body = await readJson(res);
    if (res.ok && typeof body.token === "string" && body.token) {
      localStorage.setItem(TOKEN_KEY, body.token);
      closeDoor();
      toast(t("hub.door.made", "A key was created for this machine."));
      saveMode(state.mode);
      await refreshAll();
      paintAll();
    } else {
      $("doorNote").textContent = (body.details && body.details[0]) || body.error ||
        t("hub.door.mintNo", "This install already has a key — paste it instead.");
      $("doorNote").classList.add("err");
    }
  } catch (e) {
    $("doorNote").textContent = t("hub.door.mintFail", "Could not reach the local server.");
    $("doorNote").classList.add("err");
  }
}

boot().catch((err) => {
  announceAlert(String(err && err.message || err));
});

/* ------------------------------------------------- car V-4: away beacon ----
   Same witness as the console page, for the window the owner actually walks
   away from. The rules are identical (token required, errors swallowed,
   "hidden" reported honestly); only the `api()` helper differs. */
(function wireAwayBeacon() {
  const CLIENT_KEY = "aidog_away_client";
  const RESTATE_MS = 25000;
  function clientId() {
    let id = "";
    try { id = sessionStorage.getItem(CLIENT_KEY) || ""; } catch (e) { id = ""; }
    if (/^[A-Za-z0-9_-]{6,40}$/.test(id)) return id;
    const bytes = new Uint8Array(9);
    try { crypto.getRandomValues(bytes); } catch (e) {
      for (let i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
    }
    id = "w" + Array.prototype.map.call(bytes, (b) => b.toString(36)).join("").slice(0, 23);
    try { sessionStorage.setItem(CLIENT_KEY, id); } catch (e) { /* per-load id is fine */ }
    return id;
  }
  const cid = clientId();
  function tell(state) {
    if (!localStorage.getItem(TOKEN_KEY)) return;
    Promise.resolve()
      .then(() => api("/api/away", { json: { client: cid, state: state } }))
      .catch(() => { /* a beacon never surfaces an error */ });
  }
  function restate() { tell(document.hidden ? "away" : "present"); }
  document.addEventListener("visibilitychange", restate);
  window.addEventListener("pagehide", () => tell("away"));
  window.addEventListener("pageshow", restate);
  /* Car HUB-19: coming back to the window is the moment to notice a layout
     chosen in the console (the console is usually another window). Cheap,
     throttled, and read-only -- see syncLayoutFromSettings. */
  window.addEventListener("focus", () => { syncLayoutFromSettings(); });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) syncLayoutFromSettings();
  });
  restate();
  setInterval(() => { if (!document.hidden) tell("present"); }, RESTATE_MS);
})();


/* --- SSOT Phase A (E-UX-5): watch the dog's desktop assist state ---------
   When a real desktop batch runs, the window shrinks out of the way and the
   compact bar appears at top center; when it finishes, the window returns.
   Hidden main window keeps this poll alive so a quick batch still restores. */
(function watchAssistMode() {
  const shell = window.aidogShell;
  if (!shell || typeof shell.assistEnter !== "function") return;
  let seen = false;
  async function tick() {
    try {
      const res = await fetch("/api/computer/assist", { cache: "no-store" });
      if (!res.ok) return;
      const d = await res.json();
      const on = !!(d && d.active === true);
      if (on === seen) return;
      seen = on;
      if (on) { if (typeof shell.assistEnter === "function") shell.assistEnter(); }
      else if (typeof shell.assistExit === "function") shell.assistExit();
    } catch (e) { /* offline console: stay quiet */ }
  }
  setTimeout(tick, 800);
  setInterval(tick, 1500);
})();
