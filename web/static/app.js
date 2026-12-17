/* I'm AiDog console — app-shell logic (side-nav views + ?view= deep links,
   service status cards, usage metrics, advisory takeover, typewriter stream,
   settings writes with access token, update banner).
   All user-facing strings come from locale packs; upstream names: zero. */
"use strict";

const LANG_KEY = "aidog_lang";
const TOKEN_KEY = "aidog_token";
const params = new URLSearchParams(location.search);
const QS_LANG = params.get("lang");  // one-off ?lang= override (beats saved settings.language for this view)

/* Car HUB-9: a browser that asks for Chinese gets Chinese on the FIRST open.
   Precedence, highest first: `?lang=` (this view only), the choice this
   browser saved with the language button, `settings.language` (the shared
   server fact — see loadSettings), the browser's own language, then en.
   Nothing here writes: the packs that ship are en + zh, so a zh tag means
   zh and everything else means en. */
function browserLang() {
  const tags = (Array.isArray(navigator.languages) && navigator.languages.length)
    ? navigator.languages : [navigator.language || ""];
  for (const tag of tags) { if (/^zh\b/i.test(String(tag || ""))) return "zh"; }
  return "en";
}
const reduced = matchMedia("(prefers-reduced-motion: reduce)").matches;

let dict = {};
let settings = { refresh_sec: 10, sound: false, voice_volume: 80, alert_preview: "off" };
let statusData = null, usageData = null;
let bootDone = false, audioCtx = null;
let voiceReady = false, voiceBusy = false, voiceEngine = null, voiceError = "";
let voiceLastText = "", voiceLastAt = 0;

async function refreshVoiceCap() {   // capability at load (#4: not only on tap)
  try { voiceEngine = await fetch("/api/voice").then(r => r.json()); }
  catch (e) { voiceEngine = { available: false, engine: null }; }
  renderVoice();
}
let lastAdvLevel = null, dismissedLevel = null;
let typedKeys = new Set(), typedT = null, typingNow = false;
const evNodes = new Map();

function t(key, fallback) { return dict[key] !== undefined ? dict[key] : (fallback || key); }

/* Strict lookup for the derived-shortcut surface: a template the loaded pack
   has no word for does not exist for this build, so it is NOT rendered (the
   closed vocabulary is enforced on the client too). `t(k, "")` cannot serve
   that purpose: it falls back to the key itself by design. */
function tHas(key) { return dict[key] !== undefined && String(dict[key]) !== ""; }

/* --- discoverability car: the Help view's Telegram command table -------- *
   Rendered from the SAME cmd.help.body pack key the /help command answers
   with, so the console table and the bot can never drift apart: each pack
   line is either a group guide (beginner car — plain language, no "/"
   prefix) rendered as its own row, or "<command> — <description>". A command
   line without the separator keeps its own text (honest, never invented).
   Repainted on every language switch (loadLang) — the view fetches nothing. */
function renderHelpCmds() {
  const box = document.getElementById("helpTgList");
  if (!box) return;
  const rows = String(t("cmd.help.body", "") || "").split("\n")
    .map(s => s.trim()).filter(Boolean);
  box.textContent = "";
  if (!rows.length) {                       // pack without the key: say so
    const row = document.createElement("div");
    row.className = "help-row";
    row.textContent = t("help.tg.empty",
      "the command list is not in this language pack yet");
    box.appendChild(row);
    return;
  }
  rows.forEach(line => {
    if (line[0] !== "/") {                   // group guide, not a command
      const head = document.createElement("div");
      head.className = "help-row help-group";
      head.textContent = line;
      box.appendChild(head);
      return;
    }
    const dash = line.indexOf(" — ");
    const cmd = line.split(/\s+/)[0];       // first token: /help, /model, …
    const row = document.createElement("div");
    row.className = "help-row";
    const code = document.createElement("code");
    code.textContent = cmd;
    const desc = document.createElement("span");
    desc.className = "help-txt";
    desc.textContent = dash > 0 ? line.slice(dash + 3) : line.slice(cmd.length).trim();
    row.appendChild(code);
    row.appendChild(desc);
    box.appendChild(row);
  });
}

function paintTrust(trust) {
  const el = document.getElementById("chatTrust");
  if (!el) return;
  if (!trust || !trust.calls) { el.hidden = true; el.textContent = ""; return; }
  const hosts = Array.isArray(trust.hosts) ? trust.hosts.filter(Boolean) : [];
  const host = hosts.join(", ");
  let line = trust.cloud
    ? t("chat.trust.cloud", "left this machine: {sent} to {host}")
        .replace("{sent}", trust.sent || "0 B").replace("{host}", host || "?")
    : t("chat.trust.local", "stayed on this machine: {sent}")
        .replace("{sent}", trust.sent || "0 B");
  if (trust.calls > 1) {
    line += " \u00b7 " + t("chat.trust.calls", "{n} calls")
      .replace("{n}", String(trust.calls));
  }
  if (trust.received) {
    line += " \u00b7 " + t("chat.trust.back", "{received} back")
      .replace("{received}", trust.received);
  }
  el.textContent = line;
  el.hidden = false;
}

/* ------------------------------------------------------------------ i18n -- */
async function loadLang(lang) {
  try {
    const res = await fetch(`/static/i18n/${lang}.json`);
    dict = await res.json();
  } catch (e) { dict = {}; }
  document.documentElement.lang = lang;
  // Car I18N-1: the console's language toggle used to say "ZH" — a language
  // CODE, which is jargon to anyone who has not met one before. A button that
  // switches a language must be readable by somebody who cannot read the
  // current one, so it shows the TARGET language's own autonym (see AUTONYM)
  // and states the whole action in the current language as its accessible name
  // and tooltip (both packs already carry that sentence).
  const btn = document.getElementById("langBtn");
  if (btn) {
    const target = lang === "en" ? "zh" : "en";
    const AUTONYM = { en: "English", zh: "\u4e2d\u6587" };
    btn.textContent = AUTONYM[target] || target.toUpperCase();
    const label = t("ctl.langBtn", target === "zh" ? "Chinese" : "English");
    btn.title = label;
    btn.setAttribute("aria-label", label);
  }
  document.querySelectorAll("[data-i18n]").forEach(el => {
    el.textContent = t(el.dataset.i18n, el.textContent);
  });
  document.querySelectorAll("[data-i18n-ph]").forEach(el => {
    el.placeholder = t(el.dataset.i18nPh, el.placeholder);
  });
  document.querySelectorAll("[data-i18n-t]").forEach(el => {
    el.title = t(el.dataset.i18nT, el.title);
  });
  document.querySelectorAll("[data-i18n-alt]").forEach(el => {
    el.alt = t(el.dataset.i18nAlt, el.alt);
  });
  applyStaticText();
  renderStatus(); renderUsage(); renderSelf(selfData); renderVersion(); renderVoice();
  // Car CONS-5: dynamic chrome painted by t() at fetch time has no data-i18n
  // node for the sweep above. Repaint each cached pane so a language switch
  // (and a first visit whose pack arrives after the first fetch) never leaves
  // yesterday's words beside today's.
  if (presenceData) renderCompanion();
  relangChatDoors();
  renderWriteTarget();          // batch 4-5: the write destination re-translates
  foldRepaint();                // batch 4-5: folded reasoning lines re-translate
  mediaLangRefresh();          // voice session + image badge texts follow too
  settingsRelang();            // rows built by JS keep their pack strings too
  renderExchange();            // venue rows / probe labels follow the language too
  renderCommunity();           // delta4: reason note / filter / rows re-translate
  renderHall();                // car F: task-hall card text follows the language too
  renderFleet(); renderFleetApprovals();
  refreshHelpStart();   // the Help next step re-translates too
  if (memBrowseData) renderMemoryBrowse();   // the memory entries + provenance
  if (memForgetState) memForgetRender();     // the open confirmation follows
  if (sessData) renderSessions(sessQuery);   // the session hits + their actions
  renderProfiling();          // the owner-profile rows + provenance follow too
  renderHelpCmds();            // discoverability: the TG command table repaints too
  chatBadge(chatBusy);            // badge label follows the active language
  renderCtx(lastCtx);             // X14: context line label follows too
  refreshEventTexts();
  // Round C (owner report 2026-10-31): every pane whose chrome is baked with
  // t() at PAINT time has no data-i18n node for the sweep above to rewrite,
  // so a zh -> en switch used to leave it behind: tail chip + guardrail
  // numbers, decision row, profiles, checkpoint note, skills tags,
  // evolution badge/status/log and the bridge status line. Same repaints the
  // boot sequence performs; the async ones are loopback GETs.
  renderControl();             // tail chip + guardrail stats (car 7)
  paintDecisionStatus();       // decision status row (car 4)
  if (homeData) paintHomeState();
  if (eyesData) paintEyesState();
  if (homePlans) paintHomePlans();
  if (ladderData) paintLadderStatus();
  if (routeData) paintRouteStatus();
  if (routineData) paintRoutineStatus();
  if (brokerData) paintBrokerStatus();
  if (voiceInfo) renderConvEngine();
  renderProfiles();            // profile rows (X11)
  refreshCheckpoints();        // checkpoint note (X10)
  refreshSkills();             // armory tags + descriptions (repaints ORCH too)
  renderSkillCatalog();        // car H: chips/badges follow the pack too (rows cached)
  refreshEvolution();          // evolution badge / status / log
  loadBridgeStatus();          // bridge status line (car 6)
  renderOvState();             // round C (P4): status sentence follows the pack
  renderOvTech();              // round C (P4): technical rows follow the pack
  paintOvTechBtn();            // round C (P4): disclosure label follows the pack
  paintSaveBar();              // round C (P6): bar state follows the pack
  applyRegion();               // car I: region tier (dim notes / TG row / exchange gate)
  setView(currentView, false);    // re-resolve the view title in the new language
  trayLangSync();              // car HUB-28: the shell's tray speaks this language too
}

/* Car HUB-28: one authority for words, two surfaces. The desktop shell owns no
   locale pack -- its tray menu is seven labels -- so the PAGE resolves them
   here (the same `t()` every other string uses) and hands them over. Outside
   Electron `window.aidogShell` does not exist and this is two field reads. */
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
  } catch (e) { /* a browser, or a shell older than this car: stay quiet */ }
}

function applyStaticText() {
  const set = (id, key, fb) => { const el = document.getElementById(id);
    if (el) el.textContent = t(key, fb); };
  set("title", "app.title", "I'M AIDOG");
  set("subtitle", "app.subtitle", "situational console");
  set("footnote", "app.footnote", "loopback · free forever");
  paintA2hs();
}

/* car S1 (0.5.123): the Access card's Add-to-Home-Screen hint is shown only
   when this page is NOT already running as the installed app. The check is
   pure in-page state — the display-mode media query (Android/desktop
   Chromium, Safari 13+) plus iOS's own navigator.standalone — so it costs
   zero network and is evaluated again on every language repaint. */
function paintA2hs() {
  const el = document.getElementById("accessA2hs");
  if (!el) return;
  let standalone = false;
  try {
    standalone = Boolean((window.matchMedia
      && window.matchMedia("(display-mode: standalone)").matches)
      || window.navigator.standalone === true);
  } catch (e) { standalone = false; }
  el.hidden = standalone;
}

/* ------------------------------------------------------------------ boot -- */
const BOOT_LINES = [
  ["> aidog kernel ......... ", "ok"],
  ["> memory core .......... ", "ok"],
  ["> service status ....... ", "ok"],
  ["> advisory protocol ..... ", "ok"],
  ["> channel link ......... ", "warn"],
  ["> SYSTEM ONLINE", "ok"],
];

function runBoot() {
  const boot = document.getElementById("boot");
  const log = document.getElementById("bootLog");
  const fill = document.getElementById("bootFill");
  const finish = () => { if (bootDone) return; bootDone = true;
    boot.classList.add("done"); setTimeout(() => boot.remove(), 600); };
  const skip = params.has("skipboot") || reduced || sessionStorage.getItem("aidog_booted");
  if (skip) { sessionStorage.setItem("aidog_booted", "1"); boot.remove(); bootDone = true; return; }
  document.getElementById("bootSkip").addEventListener("click", finish);
  let i = 0;
  const step = () => {
    if (i >= BOOT_LINES.length) {
      sessionStorage.setItem("aidog_booted", "1");
      setTimeout(finish, 420); return;
    }
    const [txt, cls] = BOOT_LINES[i];
    const line = document.createElement("span");
    line.className = cls; line.textContent = txt;
    log.appendChild(line);
    let c = 0;
    const type = setInterval(() => {
      line.textContent = txt.slice(0, ++c);
      if (c >= txt.length) {
        clearInterval(type);
        if (txt.endsWith(" ")) {  // dotted label lines get a status badge
          const badge = document.createElement("span");
          badge.className = cls; badge.textContent = cls === "ok" ? "ONLINE\n" : "LINKED\n";
          line.after(badge);
        }
        fill.style.width = Math.round(((i + 1) / BOOT_LINES.length) * 100) + "%";
        i++; setTimeout(step, 120);
      }
    }, 14);
  };
  step();
}

/* ----------------------------------------------------------------- sound -- */
function beep(freq = 760, dur = 0.07) {
  if (!settings.sound) return;
  try {
    audioCtx = audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const o = audioCtx.createOscillator(), g = audioCtx.createGain();
    o.frequency.value = freq; o.type = "square";
    g.gain.setValueAtTime(0.04, audioCtx.currentTime);
    g.gain.exponentialRampToValueAtTime(0.0001, audioCtx.currentTime + dur);
    o.connect(g).connect(audioCtx.destination);
    o.start(); o.stop(audioCtx.currentTime + dur);
  } catch (e) { /* autoplay policy: silent */ }
}

/* ---------------------------------------------------------------- voice --
   Phase ② owner-approved pilot: spoken advisory lines. Playback order:
   server edge-tts (/api/say) -> local speechSynthesis fallback -> give up
   honestly (orb shows the failure state, never pretends to have spoken).
   Autoplay policy: playback only arms after a user gesture (orb tap). */

function voiceVolume() {
  const v = parseInt(settings.voice_volume, 10);
  return Math.max(0, Math.min(100, isNaN(v) ? 80 : v)) / 100;
}

function renderVoice() {
  const orb = document.getElementById("voiceOrb");
  if (!orb) return;
  const st = document.getElementById("voiceState");
  const sub = document.getElementById("voiceSub");
  orb.classList.remove("locked", "armed", "speaking", "offline", "muted");
  st.classList.remove("warn", "err");
  const engineName = voiceEngine && voiceEngine.available ? voiceEngine.engine : null;
  let key, cls, subText;
  if (voiceBusy) {
    cls = "speaking"; key = "voice.state.speaking";
    subText = t("voice.state.speakingSub", "synthesizing…");
  } else if (!voiceReady) {
    cls = "locked"; key = "voice.state.locked";
    subText = t("voice.state.lockedSub", "tap the orb to unlock voice");
  } else if (engineName === null && voiceEngine) {
    cls = "offline"; key = "voice.state.offline"; st.classList.add("warn");
    subText = t("voice.state.offlineSub", "engine offline — local voice fallback");
  } else if (!settings.sound) {
    cls = "muted"; key = "voice.state.muted"; st.classList.add("warn");
    subText = t("voice.state.mutedSub", "auto announcements off (UI sound)");
  } else {
    cls = "armed"; key = "voice.state.armed";
    subText = engineName
      ? t("voice.state.armedSub", "engine: {e}").replace("{e}", engineName)
      : t("voice.state.armedLocal", "local voice ready");
  }
  if (voiceError) {          // honest one-shot failure notice (then reset)
    cls = cls === "speaking" ? cls : "offline";
    st.classList.add("err");
    subText = voiceError;
    voiceError = "";
  }
  orb.classList.add(cls);
  orb.setAttribute("aria-pressed", String(voiceReady));
  st.textContent = t(key, key.split(".").pop().toUpperCase());
  // engine label on EVERY state (#4 owner feedback): probing / name / absent
  const eng = voiceEngine
    ? (voiceEngine.available ? voiceEngine.engine
                             : t("voice.engine.absent", "engine absent"))
    : t("voice.state.probing", "probing engine…");
  sub.textContent = subText + " · " + eng;
  orb.title = t("voice.tip", "tap to arm voice");
}

async function playBuf(buf) {
  const url = URL.createObjectURL(new Blob([buf], { type: "audio/mpeg" }));
  try {
    await new Promise((resolve, reject) => {
      const a = new Audio(url);
      a.volume = voiceVolume();
      a.onended = resolve;
      a.onerror = () => reject(new Error("audio decode/play failed"));
      a.play().catch(reject);
    });
  } finally { URL.revokeObjectURL(url); }
}

function speakLocal(text, onDeviceOnly = false) {
  return new Promise((resolve) => {
    try {
      if (!("speechSynthesis" in window)) return resolve(false);
      const u = new SpeechSynthesisUtterance(text);
      u.lang = document.documentElement.lang === "zh" ? "zh-CN" : "en-GB";
      if (onDeviceOnly) {
        const lang = u.lang.toLowerCase();
        const local = speechSynthesis.getVoices().filter(voice => voice.localService);
        u.voice = local.find(voice => voice.lang.toLowerCase() === lang)
          || local.find(voice => voice.lang.toLowerCase().split("-")[0] === lang.split("-")[0]);
        if (!u.voice) return resolve(false);
      }
      u.volume = voiceVolume();
      u.onend = () => resolve(true);
      u.onerror = () => resolve(false);
      speechSynthesis.cancel();
      speechSynthesis.speak(u);
    } catch (e) { resolve(false); }
  });
}

async function speak(text, { onDeviceOnly = false } = {}) {
  if (!text || voiceBusy) return false;      // one utterance at a time
  const now = Date.now();
  if (text === voiceLastText && now - voiceLastAt < 8000) return false;  // anti-repetition
  voiceLastText = text; voiceLastAt = now;
  voiceBusy = true; renderVoice();
  try {
    if (onDeviceOnly) return await speakLocal(text, true);
    const res = await fetch("/api/say", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 // P1-3: the byok engine spends the owner's TTS credential
                 // and now needs this Bearer; the edge engine ignores it.
                 "Authorization": "Bearer " +
                   (localStorage.getItem(TOKEN_KEY) || "") },
      body: JSON.stringify({ text: text.slice(0, 200), lang: document.documentElement.lang }),
    });
    if (res.ok) { await playBuf(await res.arrayBuffer()); return true; }
    const body = await res.json().catch(() => ({}));
    if (body.error) voiceError = String(body.error).slice(0, 80);
    return await speakLocal(text);           // engine down/rate-limited: go local
  } catch (e) {
    return await speakLocal(text);           // network/endpoint failure: go local
  } finally {
    voiceBusy = false; renderVoice();
  }
}

async function armVoice() {
  voiceReady = true;                          // must happen inside a user gesture
  if (!voiceEngine) await refreshVoiceCap();
  renderVoice();
  if (settings.sound) speak(t("voice.greet", "Voice channel online."), { onDeviceOnly: true });
}

/* ---------------------------------------------------- media face (4c) ----
   Voice session: one independent MediaRecorder segment every 2.5s -> POST
   /api/stt (local contract, no token) -> wake-phrase match over normalized
   text -> short command capture -> the existing send chain -> the reply's
   first 200 chars through the existing /api/say chain (same volume logic).
   Image trial: POST /api/image with the existing Bearer token -> thumbnails
   from /api/media/<name>. Every failure shows its real reason — never a
   silent pretend. All new strings go through t(key, fallback). */

const VS_CYCLE_MS = 2500;       // one self-contained audio segment per tick
const VS_CMD_MS = 10000;        // command capture window after the wake phrase
const VS_REPLY_MAX_MS = 120000; // wait for the streamed reply before giving up
let capsData = null;
let capsSeen = false;        // B2: false until the FIRST catalog fetch settles
let vsOn = false, vsStream = null, vsRec = null, vsMime = "";
let vsPhase = "wake", vsCmdText = "", vsPending = false;
let vsCycleTimer = null, vsCmdTimer = null, vsReplyIv = null;
let imgBusy = false;

async function refreshCaps() {
  try {
    // P1-5: carry the Bearer so the server may refresh the live registry
    // (the MCP attach handshake) on our behalf — an anonymous read is
    // served from the cached snapshot instead.
    const tok = localStorage.getItem(TOKEN_KEY) || "";
    capsData = await fetch("/api/capabilities", {
      headers: { "Authorization": "Bearer " + tok } }).then(r => r.json());
  } catch (e) { capsData = null; }
  capsSeen = true;
  imgCapHint();
  sttCapHint();                // car VOICE-2: the ear row's honest sentence
  renderExchange();            // exchange block rides the same capability fetch
  renderToolsOff();            // B1: tools_off grid + env-override note ride along
  renderEnvOverride();
  renderCapGrid();             // B2: Overview system card rides along too
  renderOrch();                // Lane I: orchestration summary repaints too
  applyExNav();                // 0.5.56: auto mode follows the fresh catalog
}

function mediaLangRefresh() {
  vsUi();
  sttCapHint();
  if (!vsOn) vsState(t("voice.vs.idle", "mic off — tap MIC to listen"), false);
  imgCapHint();
}

function vsState(text, err) {
  const el = document.getElementById("vsState");
  if (!el) return;
  el.textContent = text;
  el.classList.toggle("err", !!err);
}

function vsLive(text) {
  const el = document.getElementById("vsLive");
  if (!el) return;
  el.textContent = text || "";
  el.hidden = !text;
}

function vsUi() {
  const btn = document.getElementById("micBtn");
  if (btn) {
    btn.setAttribute("aria-pressed", String(vsOn));
    btn.classList.toggle("primary", vsOn);
    btn.textContent = vsOn ? t("voice.vs.micStop", "STOP")
                           : t("voice.vs.micStart", "MIC");
  }
  const badge = document.getElementById("vsBadge");
  if (badge) {
    badge.textContent = !vsOn ? t("voice.vs.badgeIdle", "idle")
      : vsPhase === "cmd" ? t("voice.vs.badgeCmd", "command")
      : t("voice.vs.badgeListen", "listening");
    badge.classList.toggle("live", vsOn);
  }
}

function vsNormalize(s) {          // lower + punctuation/symbols -> spaces
  return String(s).toLowerCase().replace(/[^\p{L}\p{N}]+/gu, " ")
    .replace(/\s+/g, " ").trim();
}

// Normalized text + per-char map back to the ORIGINAL string (so the wake
// matcher can slice the command out of the untouched transcript). Built
// char-by-char; a non-alnum run collapses to ONE space whose map entry points
// at the next original alnum char (trailing space = trimmed).
function vsNormMap(s) {
  const src = String(s);
  const chars = [], idx = [];
  let space = false;
  for (let i = 0; i < src.length; i++) {
    if (/[\p{L}\p{N}]/u.test(src[i])) {
      if (space && chars.length) { chars.push(" "); idx.push(i); }
      space = false;
      const lc = src[i].toLowerCase();
      chars.push(lc.slice(0, 1)); idx.push(i);
    } else if (chars.length) {
      space = true;
    }
  }
  return { norm: chars.join(""), map: idx, len: src.length };
}

function vsCompact(norm) {         // drop spaces; norm-index of every kept char
  const cp = [], idx = [];
  for (let i = 0; i < norm.length; i++) {
    if (norm[i] !== " ") { cp.push(norm[i]); idx.push(i); }
  }
  return { cp: cp.join(""), idx };
}

function vsEditDist(a, b, max) {   // bounded Levenshtein; > max => max + 1
  if (Math.abs(a.length - b.length) > max) return max + 1;
  let prev = Array.from({ length: b.length + 1 }, (_, j) => j);
  for (let i = 1; i <= a.length; i++) {
    const cur = [i];
    for (let j = 1; j <= b.length; j++) {
      const cost = a[i - 1] === b[j - 1] ? 0 : 1;
      cur[j] = Math.min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost);
    }
    prev = cur;
  }
  return prev[b.length];
}

function vsPhrasesRaw() {          // settings.media.wake_phrases, honest default
  const raw = settings.media && Array.isArray(settings.media.wake_phrases)
    ? settings.media.wake_phrases : [];
  const list = raw.filter(p => typeof p === "string" && p.trim())
                  .map(p => p.trim());
  return list.length ? list : ["hey aidog", "\u4f60\u597d\u827e\u591a"];
}

function vsPhrases() { return vsPhrasesRaw().map(vsNormalize).filter(Boolean); }

// Wake match over the normalized transcript: exact substring first, then a
// fuzzy pass on the space-stripped forms — ASR renders "Hey Aidog" as
// "Hey A-Dog" (and the zh default as a homophone variant), so bounded edit
// distance keeps the shipped defaults usable; tol = 2 for >= 8 chars else 1. Returns the
// original-text span AFTER the phrase, or null when the phrase is absent.
function vsMatchWake(src) {
  const nm = vsNormMap(src);
  for (const p of vsPhrases()) {
    if (!p) continue;
    const ei = nm.norm.indexOf(p);
    if (ei >= 0) {
      const e = ei + p.length;
      const orig = e < nm.map.length ? nm.map[e]
        : (nm.map.length ? nm.map[nm.map.length - 1] + 1 : nm.len);
      return { rest: String(src).slice(orig).trim() };
    }
    const cpP = p.replace(/ /g, "");
    if (!cpP) continue;
    const cpN = vsCompact(nm.norm);
    const tol = cpP.length >= 8 ? 2 : 1;
    let best = null;   // (dist, -w, i): tightest match, then longest window,
    //                   then earliest position — a short window with dist==tol
    //                   must not steal the span from a longer tighter one
    for (let w = Math.max(1, cpP.length - tol);
         w <= cpP.length + tol; w++) {
      for (let i = 0; i + w <= cpN.cp.length; i++) {
        const d = vsEditDist(cpN.cp.substr(i, w), cpP, tol);
        if (d > tol) continue;
        if (!best || d < best.d || (d === best.d && w > best.w)) {
          best = { d, w, i };
        }
      }
    }
    if (best) {
      const e = best.i + best.w;
      const orig = e < cpN.idx.length ? nm.map[cpN.idx[e]] : nm.len;
      return { rest: String(src).slice(orig).trim() };
    }
  }
  return null;
}

function vsWakeHit(text) { return vsMatchWake(text) !== null; }

function vsRestAfter(text) {       // words spoken after the wake phrase
  const m = vsMatchWake(text);
  return m ? m.rest : "";
}

async function vsToggle() { if (vsOn) vsStop(); else await vsStart(); }

async function vsStart() {
  if (vsOn) return;
  if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia ||
      typeof MediaRecorder === "undefined") {
    vsState(t("voice.vs.noSupport",
              "this browser cannot record audio (no MediaRecorder)"), true);
    return;
  }
  if (capsData && capsData.media && capsData.media.stt &&
      capsData.media.stt.available === false) {
    vsState(t("voice.vs.sttDown",
              "speech-to-text unavailable on the server — voice session not started"),
            true);
    return;
  }
  let stream = null;
  try {
    stream = await navigator.mediaDevices.getUserMedia({ audio: true });
  } catch (e) {
    vsState(t("voice.vs.noMic",
              "microphone access denied — allow it in the browser and retry"), true);
    return;
  }
  const cands = ["audio/webm;codecs=opus", "audio/webm",
                 "audio/ogg;codecs=opus", "audio/mp4"];
  let mime = "";
  try {
    mime = cands.find(m => MediaRecorder.isTypeSupported &&
                           MediaRecorder.isTypeSupported(m)) || "";
  } catch (e) { mime = ""; }
  let rec = null;
  try {
    rec = mime ? new MediaRecorder(stream, { mimeType: mime })
               : new MediaRecorder(stream);
  } catch (e) {
    stream.getTracks().forEach(tr => { try { tr.stop(); } catch (e2) {} });
    vsState(t("voice.vs.noSupport",
              "this browser cannot record audio (no MediaRecorder)"), true);
    return;
  }
  vsStream = stream; vsRec = rec; vsMime = mime;
  vsOn = true; vsPhase = "wake"; vsCmdText = "";
  vsUi(); vsLive(""); vsDoubt(null);
  vsState(t("voice.vs.wake", "listening for the wake phrase…"), false);
  vsCycle();
}

function vsStop() {
  vsOn = false;
  clearTimeout(vsCmdTimer); vsCmdTimer = null;
  clearTimeout(vsCycleTimer); vsCycleTimer = null;
  if (vsReplyIv) { clearInterval(vsReplyIv); vsReplyIv = null; }
  if (vsRec) {
    vsRec.onstop = null; vsRec.ondataavailable = null;
    try { if (vsRec.state !== "inactive") vsRec.stop(); } catch (e) {}
    vsRec = null;
  }
  if (vsStream) {
    vsStream.getTracks().forEach(tr => { try { tr.stop(); } catch (e) {} });
    vsStream = null;
  }
  vsPhase = "wake"; vsCmdText = "";
  vsUi(); vsLive(""); vsDoubt(null);
  vsState(t("voice.vs.idle", "mic off — tap MIC to listen"), false);
}

function vsCycle() {
  if (!vsOn || !vsRec) return;
  const chunks = [];
  vsRec.ondataavailable = e => { if (e.data && e.data.size) chunks.push(e.data); };
  vsRec.onstop = async () => {
    clearTimeout(vsCycleTimer);
    if (!vsOn) return;
    const blob = new Blob(chunks, { type: (vsMime || "audio/webm").split(";")[0] });
    await vsTranscribe(blob);
    if (vsOn) setTimeout(vsCycle, 80);   // next self-contained segment
  };
  try { vsRec.start(); } catch (e) {
    vsState(t("voice.vs.noSupport",
              "this browser cannot record audio (no MediaRecorder)"), true);
    vsStop();
    return;
  }
  vsCycleTimer = setTimeout(() => {
    try { if (vsRec && vsRec.state !== "inactive") vsRec.stop(); }
    catch (e) {}
  }, VS_CYCLE_MS);
}

async function vsTranscribe(blob) {
  if (vsPending) return;          // segments stay strictly sequential
  vsPending = true;
  vsState(t("voice.vs.hearing", "transcribing…"), false);
  try {
    let res = null, body = {};
    try {
      res = await fetch("/api/stt", {
        method: "POST",
        headers: { "Content-Type": (vsMime || blob.type || "audio/webm").split(";")[0] },
        body: blob,
      });
      body = await res.json().catch(() => ({}));
    } catch (e) {
      vsState(t("voice.vs.sttErr", "transcription failed ({reason})")
                .replace("{reason}", "network"), true);
      return;
    }
    if (!vsOn) return;
    if (!res.ok) {
      const reason = String(body.error || res.status).slice(0, 160);
      vsState(t("voice.vs.sttErr", "transcription failed ({reason})")
                .replace("{reason}", reason), true);
      if (res.status === 503 || res.status === 413 ||
          res.status === 415 || res.status === 403) {
        vsStop();       // no transcriber / refused payload: stop honestly
      }
      return;
    }
    // Car VOICE-3: the ears' own verdict on what they just heard. A canned
    // line is what these models say to SILENCE — feeding it to the turn is
    // how "thank you for watching" becomes a command. Doubtful text is still
    // used: the person sees what was heard and can correct it.
    const q = (body && body.quality) || null;
    vsDoubt(q);
    if (q && q.noise) {
      vsStep("");       // nothing was said; the line above says why
      return;
    }
    vsStep(String(body.text || "").trim());
  } finally {
    vsPending = false;
  }
}

/* car VOICE-3: one line that says what the ears think of what they heard.
   Silent when there is nothing to say (a clean clip is not an event). The
   order is "what happened" > "why" > "what to do":
     noise / canned   -> the engines' silence answer was ignored
     empty            -> nothing was in the clip
     thin / fast      -> the rate does not match a person talking
     short            -> a long clip with two words in it
     repeat           -> word-for-word the previous clip
     weak             -> whisper tiny/base is the measured mis-hearer */
function vsDoubt(q) {
  const el = document.getElementById("vsDoubt");
  if (!el) return;
  if (!q || !q.flags || (!q.flags.length)) { el.hidden = true; el.textContent = "";
    el.classList.remove("err"); return; }
  const has = f => q.flags.indexOf(f) >= 0;
  const secs = Math.max(1, Math.round(Number(q.seconds) || 0));
  const cmd = (capsData && capsData.media && capsData.media.stt
               && capsData.media.stt.command) || "python3 -m mycore.stt install";
  let line = "", red = false;
  if (has("canned")) {
    line = t("voice.vs.doubt.canned",
      "That clip was silence, and these models answer silence with a canned "
      + "phrase \u2014 I ignored it. Say it again.");
    red = true;
  } else if (has("empty")) {
    line = t("voice.vs.doubt.empty",
      "Nothing was in that clip \u2014 no words, just room noise. Say it again, "
      + "a little closer to the mic.");
    red = true;
  } else if (has("thin")) {
    line = t("voice.vs.doubt.thin",
      "That is {u} words from {d}s of audio \u2014 it sounds like the room, not a "
      + "sentence. Say it again.")
      .replace("{u}", String(q.units || 0)).replace("{d}", String(secs));
  } else if (has("fast")) {
    line = t("voice.vs.doubt.fast",
      "{u} words out of {d}s is faster than anyone talks \u2014 the ear probably "
      + "filled a silence. Say it again.")
      .replace("{u}", String(q.units || 0)).replace("{d}", String(secs));
  } else if (has("short")) {
    line = t("voice.vs.doubt.short",
      "Only {u} words came back from {d}s \u2014 too little to act on. Say it "
      + "again, a little longer.")
      .replace("{u}", String(q.units || 0)).replace("{d}", String(secs));
  } else if (has("repeat")) {
    line = t("voice.vs.doubt.repeat",
      "That is word-for-word what I heard last time \u2014 if you said something "
      + "new, the ears missed it. Say it again.");
  }
  if (has("weak")) {
    const soft = t("voice.vs.doubt.weak",
      "whisper {m} is the weight that mis-hears short Chinese \u2014 SenseVoice "
      + "fixes it: {c}")
      .replace("{m}", (q.model || "base")).replace("{c}", cmd);
    line = line ? line + " " + soft : soft;
  }
  if (!line) { el.hidden = true; el.textContent = "";
    el.classList.remove("err"); return; }
  el.textContent = line;
  el.hidden = false;
  el.classList.toggle("err", red);
}

function vsStep(text) {
  if (vsPhase === "wake") {
    if (!text) { vsLive("");
      vsState(t("voice.vs.wake", "listening for the wake phrase…"), false); return; }
    vsLive(text);                    // not awake yet: show only what we heard
    if (!vsWakeHit(text)) {
      vsState(t("voice.vs.wake", "listening for the wake phrase…"), false);
      return;
    }
    vsPhase = "cmd";
    vsCmdText = vsRestAfter(text);
    vsUi();
    beep(880, 0.05);
    vsState(t("voice.vs.wakeHit", "wake phrase detected — go ahead"), false);
    if (vsCmdText) vsLive(vsCmdText);
    clearTimeout(vsCmdTimer);
    vsCmdTimer = setTimeout(() => vsFinishCmd(), VS_CMD_MS);   // 10s cap
    return;
  }
  if (!text) { vsFinishCmd(); return; }   // empty segment = end of command
  vsCmdText += (vsCmdText ? " " : "") + text;
  vsLive(vsCmdText);
  vsState(t("voice.vs.cmd", "capturing command…"), false);
}

function vsFinishCmd() {
  clearTimeout(vsCmdTimer); vsCmdTimer = null;
  const cmd = vsCmdText.trim();
  vsPhase = "wake"; vsCmdText = "";
  vsUi();
  if (!cmd) {
    vsState(t("voice.vs.noCommand",
              "wake phrase heard, but no command followed — try again"), true);
    vsLive("");
    return;
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    vsLive(cmd);
    inlineDoor(document.getElementById("vsState"), t("chat.tokenNeeded",
      "I cannot answer yet \u2014 this console needs its access token, and it is one click away."));
    return;
  }
  const input = document.getElementById("chatInput");
  if (input) input.value = cmd;
  vsLive(cmd);
  vsState(t("voice.vs.sent", "command sent — waiting for the reply"), false);
  vsAwaitReplyStart();
  chatSend();
}

function vsAwaitReplyStart() {
  if (vsReplyIv) clearInterval(vsReplyIv);
  const before = document.querySelectorAll("#chatLog .chat-row.assistant").length;
  let waited = 0;
  vsReplyIv = setInterval(() => {
    waited += 500;
    const settled = !chatBusy && !chatQPending && !chatQueue.length;
    const grew = document.querySelectorAll("#chatLog .chat-row.assistant").length > before;
    if (waited >= VS_REPLY_MAX_MS) {
      clearInterval(vsReplyIv); vsReplyIv = null;
      vsState(t("voice.vs.replyTimeout", "still working — no voice summary yet"), true);
      return;
    }
    if (!settled || (!grew && waited < 2000)) return;
    clearInterval(vsReplyIv); vsReplyIv = null;
    const rows = document.querySelectorAll("#chatLog .chat-row.assistant .chat-bubble");
    const last = rows.length ? rows[rows.length - 1] : null;
    const text = (last ? last.textContent : "").trim().slice(0, 200);
    if (!grew || !text) {
      vsState(t("voice.vs.noReply", "no reply to speak"), true);
      return;
    }
    vsSpeakReply(text);
  }, 500);
}

async function vsSpeakReply(text) {
  const serverOk = !!(voiceEngine && voiceEngine.available);
  if (!settings.sound) return;
  const spoken = await speak(text);   // microphone reply: selected engine -> browser fallback
  if (spoken && serverOk) {
    vsState(t("voice.vs.spoken", "reply spoken"), false);
  } else if (spoken) {
    vsState(t("voice.vs.spokenLocal", "reply spoken by the browser voice"), false);
  } else {
    vsState(t("voice.vs.speakDown", "reply ready — voice could not be spoken"), true);
  }
}

/* --- image trial panel (car 4c) --- */
function imgState(text, err) {
  const el = document.getElementById("imgState");
  if (!el) return;
  el.textContent = text;
  el.classList.toggle("err", !!err);
}

function imgCapHint() {
  const badge = document.getElementById("imgBadge");
  const img = capsData && capsData.media ? capsData.media.image : null;
  if (badge) {
    badge.textContent = !img ? "–"
      : (img.configured ? t("img.badgeReady", "ready")
                        : t("img.badgeOff", "not configured"));
    badge.classList.toggle("live", !!(img && img.configured));
  }
  if (img && img.configured === false && !imgBusy) {
    imgState(img.reason || t("img.notConfigured",
      "image generation not configured — set an endpoint in Settings → Media"), true);
  }
}

/* car VOICE-2: the one line under the ear rows that answers "will it hear me?".
   Four honest states, in the order a person hits them: nothing installed /
   the engine you picked is missing / whisper is the fallback / SenseVoice is
   listening. The command is printed, never run — the console is a reader. */
function sttInstallDoor(stt) {
  /* car VOICE-4: the sentence above says "run this once" — this is the door.
     It appears only when there IS something to install, it copies the command
     (the console never runs it, never downloads), and it says how big the step
     is before the click. A person deciding whether to spend 163 MB deserves
     the number first; a wall of progress bars after the fact does not. */
  const box = document.getElementById("sttInstall");
  if (!box) return;
  const cmd = (stt && stt.command) || "python3 -m mycore.stt install";
  const need = !!(stt && (!stt.available || !stt.engine
                          || !((stt.installed || {}).sensevoice)));
  box.hidden = !need;
  if (!need) {
    const msg = document.getElementById("sttCopyMsg");
    if (msg) { msg.textContent = ""; msg.classList.remove("err"); }
    return;
  }
  const code = document.getElementById("sttCmd");
  if (code) code.textContent = cmd;
  const size = document.getElementById("sttSize");
  if (size) {
    const mb = Number((stt && stt.install_mb) || 0);
    size.textContent = mb > 0
      ? t("media.stt.size", "The better engine downloads once — {m} MB — and "
        + "then it is yours offline.").replace("{m}", String(mb))
      : t("media.stt.sizeUnknown", "The better engine downloads once, then it "
        + "is yours offline; this build could not measure how big it is.");
    size.classList.remove("err");
  }
}

async function sttCopy() {
  /* One clipboard write, then a sentence that says what happened. The fallback
     is the same one the federation card uses: park the text, select it, let the
     browser copy it — a headless or plain-http page has no clipboard. */
  const code = document.getElementById("sttCmd");
  const text = code ? String(code.textContent || "").trim() : "";
  const msg = document.getElementById("sttCopyMsg");
  if (!msg) return;
  msg.classList.remove("err");
  if (!text) return;
  let ok = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      ok = true;
    }
  } catch (e) { ok = false; }
  if (!ok) {
    try {
      const box = document.createElement("textarea");
      box.value = text;
      box.setAttribute("readonly", "");
      box.style.position = "fixed";
      box.style.left = "-9999px";
      document.body.appendChild(box);
      box.select();
      ok = document.execCommand ? document.execCommand("copy") : false;
      box.remove();
    } catch (e) { ok = false; }
  }
  msg.textContent = ok
    ? t("media.stt.copied", "Copied — paste it into a terminal and press Enter.")
    : t("media.stt.copyFail", "Copy failed — the command is right there; "
        + "select it and copy it yourself.");
  msg.classList.toggle("err", !ok);
}

function sttCapHint() {
  const el = document.getElementById("sttState");
  if (!el) return;
  const stt = capsData && capsData.media ? capsData.media.stt : null;
  const cmd = (stt && stt.command) || "python3 -m mycore.stt install";
  el.classList.remove("err");
  if (!stt) { el.textContent = ""; sttInstallDoor(null); return; }
  sttInstallDoor(stt);
  if (!stt.available) {
    el.textContent = t("media.stt.missing",
      "Nothing can hear you yet — run this once, then the mic works: {c}")
      .replace("{c}", cmd);
    el.classList.add("err");
    return;
  }
  if (!stt.engine) {
    el.textContent = t("media.stt.absent",
      "You picked {e}, but it is not installed — run this once: {c}")
      .replace("{e}", stt.preferred || "?")
      .replace("{c}", cmd);
    el.classList.add("err");
    return;
  }
  if (stt.engine === "sensevoice") {
    el.textContent = t("media.stt.heard.sensevoice",
      "SenseVoice is listening — Chinese comes back fast, in Simplified "
      + "characters, with punctuation.");
    return;
  }
  el.textContent = t("media.stt.heard.whisper",
    "whisper {m} is listening. SenseVoice is more accurate on Chinese and "
    + "installs with one command: {c}")
    .replace("{m}", stt.model_resolved || "base")
    .replace("{c}", cmd);
}

async function imgGenerate() {
  const input = document.getElementById("imgPrompt");
  const prompt = (input ? input.value : "").trim();
  if (!prompt) {
    imgState(t("img.needPrompt", "describe what to generate first"), true);
    return;
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    const el = document.getElementById("imgState");
    inlineDoor(el, t("chat.tokenNeeded",
      "I cannot answer yet \u2014 this console needs its access token, and it is one click away."));
    if (el) el.classList.add("err");
    return;
  }
  imgBusy = true;
  imgState(t("img.working", "generating…"), false);
  try {
    const res = await fetch("/api/image", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ prompt }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      inlineDoor(document.getElementById("imgState"), t("chat.tokenExpired",
        "The token this browser holds was refused. Paste the current one and I will answer."));
      return;
    }
    if (!res.ok) {
      const reason = String(body.error || res.status).slice(0, 160);
      imgState(t("img.fail", "generation failed ({reason})")
                 .replace("{reason}", reason), true);
      if (res.status === 503 && capsData && capsData.media && capsData.media.image) {
        capsData.media.image.configured = false;   // keep the badge honest
        imgCapHint();
      }
      return;
    }
    const imgs = Array.isArray(body.images) ? body.images : [];
    if (!imgs.length) {
      imgState(t("img.none", "no image returned"), true);
      return;
    }
    const grid = document.getElementById("imgGrid");
    if (grid) {
      imgs.forEach(it => {
        if (!it || !it.url) return;
        const a = document.createElement("a");
        a.href = it.url; a.target = "_blank"; a.rel = "noopener";
        const im = document.createElement("img");
        im.src = it.url;
        im.alt = prompt.slice(0, 120);
        im.loading = "lazy";
        a.appendChild(im);
        grid.prepend(a);
      });
      while (grid.children.length > 12) grid.removeChild(grid.lastChild);
    }
    imgState(t("img.ok", "generated ✓"), false);
    beep(880, 0.05);
    if (artData !== null) refreshArtifacts();   // X17: an open gallery follows
  } catch (e) {
    imgState(t("img.fail", "generation failed ({reason})")
               .replace("{reason}", String(e).slice(0, 80)), true);
  } finally {
    imgBusy = false;
  }
}

/* ----------------------------------------------------------- exchange --
   Web3 phase-2 W2 approval-gated venue panel. It renders ONLY from the
   `exchange` + `web3` blocks of GET /api/capabilities and from
   GET /api/exchange/plans: when those blocks have not shipped yet the
   panel states so honestly instead of pretending. Public market reads are
   keyless; orders exist only as PLANS the owner decides in this panel —
   the model's execute step carries a plan id and can never self-approve.
   Withdrawals and on-chain transfers do not exist in this product at all.
   Server text (label / summary / reason / fee_note / status / venue /
   quote lines / error strings) is rendered verbatim as DATA and never
   translated; every UI label goes through t(key, fallback) and re-renders
   on a language switch (renderExchange() is called from loadLang and
   refreshCaps).
   The probe is a GET with an optional symbol: an empty input omits the
   parameter so the venue default applies. Writes go through one path only:
   POST /api/exchange/plans/<id> with the Bearer token (same contract as
   evoPost()). */
let exBusy = false;
let exMsg = null;     // probe status: {k,f,a} translated · {raw} verbatim · null
let exMsgErr = false;
let exOut = null;     // last probe payload (string) · null = idle line

function exBlock() { return (capsData && capsData.exchange) ? capsData.exchange : null; }

function exRows() {
  const ex = exBlock();
  return ex && Array.isArray(ex.venues) ? ex.venues : [];
}

function exSetMsg(msg, err) {
  exMsg = msg || null; exMsgErr = !!err;
  const el = document.getElementById("exProbeMsg");
  if (!el) return;
  el.textContent = !msg ? ""
    : (msg.raw !== undefined ? String(msg.raw)
      : t(msg.k, msg.f).replace("{reason}", (msg.a && msg.a.reason) || ""));
  el.classList.toggle("err", !!err);
}

/* one venue's honest state: an unconfigured key slot always shows the
   server's reason string VERBATIM (exact why, never a vague label) */
function exStateHtml(v) {
  if (v && v.configured === false) {
    const why = v.reason ? String(v.reason)
      : t("ex.state.unconfigured", "not configured");
    return `<div class="vs-state err">${escapeHtml(why)}</div>`;
  }
  if (v && (v.auth === "public" || v.kind === "chain")) {
    return `<div class="vs-state">${escapeHtml(t("ex.state.keyless", "ready (keyless)"))}</div>`;
  }
  if (v && v.configured === true) {
    return `<div class="vs-state">${escapeHtml(t("ex.state.configured", "configured"))}</div>`;
  }
  return `<div class="vs-state">${escapeHtml(t("ex.state.unknown", "state unknown"))}</div>`;
}

function exScopeHtml(v) {
  // Only a venue that holds a key has a scope to observe. The six keyless
  // sources have no account, so there is nothing to show — say nothing
  // rather than show an empty row.
  if (!v || v.auth !== "key") return "";
  const key = String(v.key || "");
  return `<div class="ex-scope" data-scope-venue="${escapeHtml(key)}">` +
    `<div class="stat-note">${escapeHtml(t("ex.scope.label",
      "key scope (what the venue says this key may do)"))}</div>` +
    `<button class="btn" type="button" data-scope-check="${escapeHtml(key)}" ` +
    `data-i18n="ex.scope.check">CHECK SCOPE</button>` +
    `<div class="ex-scope-out" data-scope-out="${escapeHtml(key)}"></div>` +
    `</div>`;
}

async function runExScope(venue) {
  const out = document.querySelector(`[data-scope-out="${CSS.escape(venue)}"]`);
  if (!out) return;
  out.innerHTML = `<span class="stat-note">${escapeHtml(t(
    "ex.scope.working", "asking the venue..."))}</span>`;
  try {
    const res = await fetch("/api/exchange/scope?venue=" +
      encodeURIComponent(venue), {
        // P1-3: this probe is signed with the owner's exchange key, so the
        // endpoint now requires the same Bearer every other owner-credential
        // route uses.
        headers: { "Authorization": "Bearer " +
          (localStorage.getItem(TOKEN_KEY) || "") } });
    const r = await res.json().catch(() => null);
    if (res.status === 401) {
      out.innerHTML = `<span class="vs-state err">${escapeHtml(t(
        "chat.needToken", "access token required (set it in Settings)"))}</span>`;
      return;
    }
    if (!r || r.error) {
      out.innerHTML = `<span class="vs-state err">${escapeHtml(String(
        (r && r.error) || "scope probe failed"))}</span>`;
      return;
    }
    out.innerHTML = exScopeResultHtml(venue, r);
  } catch (e) {
    out.innerHTML = `<span class="vs-state err">${escapeHtml(String(e))}</span>`;
  }
}

function exScopeResultHtml(venue, r) {
  const obs = (r && r.observed) || {};
  const grants = obs.grants || {};
  const req = (r && r.requested) || {};
  const flags = (r && r.flags) || [];
  const state = String(obs.state || "");
  if (state !== "granted") {
    const word = t("ex.scope." + state, state || "unknown");
    const detail = obs.detail ? ` — ${String(obs.detail)}` : "";
    return `<div class="vs-state">${escapeHtml(word + detail)}</div>`;
  }
  const grantText = Object.keys(grants).length
    ? Object.keys(grants).map(k => `${k}=${grants[k]}`).join(" · ")
    : t("ex.scope.noFields", "no scope fields reported");
  const uses = Array.isArray(req.uses) && req.uses.length
    ? req.uses.join(", ") : t("ex.scope.unknownUse", "unknown");
  let html = `<div class="vs-state">${escapeHtml(t(
    "ex.scope.granted", "granted"))}</div>` +
    `<div class="stat-note">${escapeHtml(t("ex.scope.observed",
      "observed: {g}").replace("{g}", grantText))}</div>` +
    `<div class="stat-note">${escapeHtml(t("ex.scope.requested",
      "the product uses: {u}").replace("{u}", uses))}</div>`;
  if (flags.length) {
    html += `<div class="vs-state err">${escapeHtml(t("ex.scope.flagged",
      "wider than the product needs: {f}").replace("{f}",
      flags.join(", ")))}</div>`;
  }
  return html;
}

function exSyncSymbol() {
  const inp = document.getElementById("exSymbol");
  const sel = document.getElementById("exVenueSel");
  if (!inp) return;
  const key = sel ? String(sel.value || "") : "";
  const v = exRows().find(x => String(x.key) === key);
  const sym = v && v.symbol ? String(v.symbol) : "";
  inp.placeholder = sym
    ? t("ex.probe.symbolPh", "default {sym}").replace("{sym}", sym)
    : t("ex.probe.symbolAny", "venue default symbol");
}

function renderExchange() {
  const ex = exBlock();
  const rows = exRows();

  const count = document.getElementById("exVenueCount");
  if (count) count.textContent = rows.length ? `\u00d7${rows.length}` : "";

  const list = document.getElementById("exVenues");
  if (list) {
    if (!rows.length) {
      list.innerHTML = `<div class="gal-empty">${escapeHtml(t(
        "ex.unavailable",
        "exchange capability not available yet — this build has no exchange backend block"))}</div>`;
    } else {
      list.innerHTML = rows.map(v => `
        <div class="gal-card" data-venue="${escapeHtml(String(v.key))}" tabindex="0">
          <span class="gal-tag">${escapeHtml(t("ex.kind." + v.kind, String(v.kind)))}</span>
          <div class="gal-name">${escapeHtml(String(v.label || v.key))}</div>
          <div><span class="head-status"><span class="chat-badge">${escapeHtml(t("ex.auth." + v.auth, String(v.auth)))}</span>${v.orderable ? `<span class="chat-badge">${escapeHtml(t("ex.orderable", "orderable"))}</span>` : ""}</span></div>
          <div class="stat-note">${escapeHtml(t("ex.defaultPair", "default pair {sym}")
            .replace("{sym}", String(v.symbol || "\u2014")))}</div>
          <div class="gal-desc">${escapeHtml(String(v.summary || "\u2014"))}</div>
          ${exStateHtml(v)}
          ${exScopeHtml(v)}
        </div>`).join("");
      list.querySelectorAll(".gal-card").forEach(el => {
        const flip = () => el.classList.toggle("open");
        el.addEventListener("click", flip);
        el.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") {
          e.preventDefault(); flip(); } });
      });
      list.querySelectorAll("[data-scope-check]").forEach(btn => {
        btn.addEventListener("click", e => {
          e.stopPropagation();
          runExScope(String(btn.dataset.scopeCheck || ""));
        });
      });
    }
  }

  const toolsEl = document.getElementById("exTools");
  if (toolsEl) {
    toolsEl.textContent = !ex
      ? t("ex.unavailable",
          "exchange capability not available yet — this build has no exchange backend block")
      : (Array.isArray(ex.tools) && ex.tools.length ? ex.tools.join("  \u00b7  ")
        : t("ex.toolsEmpty", "no exchange_* tool registered"));
  }
  const noteEl = document.getElementById("exNote");
  if (noteEl) {
    const note = ex && ex.note ? String(ex.note) : "";
    noteEl.textContent = note;
    noteEl.hidden = !note;
  }

  const sel = document.getElementById("exVenueSel");
  if (sel) {
    const prev = String(sel.value || "");
    if (!rows.length) {
      sel.innerHTML = `<option value="">${escapeHtml(
        t("ex.probe.needVenue", "venue list not loaded"))}</option>`;
      sel.disabled = true;
    } else {
      sel.disabled = false;
      sel.innerHTML = rows.map(v => `<option value="${escapeHtml(String(v.key))}">${
        escapeHtml(String(v.label || v.key))}</option>`).join("");
      if (Array.prototype.some.call(sel.options, o => o.value === prev)) sel.value = prev;
    }
  }
  exSyncSymbol();

  const btn = document.getElementById("exProbeBtn");
  if (btn) btn.disabled = exBusy || !rows.length;

  const out = document.getElementById("exQuoteOut");
  if (out) {
    out.textContent = exOut !== null ? exOut
      : t("ex.probe.idle", "pick a venue, then press FETCH QUOTE");
  }
  if (exMsg) exSetMsg(exMsg, exMsgErr);   // re-translate the live status line

  // Phase B: the quote readout rides the same render pass (a language switch
  // re-translates the idle/working line and keeps the last honest result)
  renderExtQuotes();

  // W2: the threshold line and the approval queue ride the same render pass
  // (language switch / capability refresh re-translate them too)
  renderExThreshold();
  renderExPlans();
}

async function exProbe() {
  if (exBusy) return;
  const sel = document.getElementById("exVenueSel");
  const venue = sel ? String(sel.value || "") : "";
  if (!venue) {
    exSetMsg({ k: "ex.probe.needVenue", f: "venue list not loaded" }, true);
    return;
  }
  const inp = document.getElementById("exSymbol");
  const sym = (inp ? inp.value : "").trim();
  const btn = document.getElementById("exProbeBtn");
  const out = document.getElementById("exQuoteOut");
  exBusy = true;
  if (btn) btn.disabled = true;
  exSetMsg({ k: "ex.probe.working", f: "fetching\u2026" }, false);
  const url = "/api/exchange/quote?venue=" + encodeURIComponent(venue) +
    (sym ? "&symbol=" + encodeURIComponent(sym) : "");
  try {
    const res = await fetch(url);
    const body = await res.json().catch(() => null);
    const lines = res.ok && body && Array.isArray(body.lines) ? body.lines : null;
    if (lines) {
      exOut = lines.length ? lines.map(String).join("\n")
        : t("ex.probe.empty", "no lines returned");
      exSetMsg({ k: "ex.probe.ok", f: "quote \u2713" }, false);
    } else {
      // honest failure: the server's own error string, verbatim, in the output box
      const reason = body && body.error ? String(body.error) : "HTTP " + res.status;
      exOut = reason;
      exSetMsg({ k: "ex.probe.fail", f: "request failed" }, true);
    }
  } catch (e) {
    exOut = String(e).slice(0, 200);
    exSetMsg({ k: "ex.probe.fail", f: "request failed" }, true);
  } finally {
    exBusy = false;
    if (btn) btn.disabled = !exRows().length;
  }
  renderExchange();
}

/* -------------------------------------- Extensions tabs (Phase B) -------
   The tab STRIP is a DOM registry: every .ext-tab[data-tab] button inside
   #view-exchange owns exactly one [data-tabpanel="<name>"] panel. Adding a
   category later = one button + one panel in index.html and nothing here.
   Finance is the default and carries every exchange card (thresholds,
   plans, venues, tools, probe + the new quote and external-link cards);
   Home/Vehicle are thin launchers onto the SENSE board — they call the very
   same setView() the sidebar uses and never duplicate SNIFF collection. */
/* car D: which tab is open — declared BEFORE the first setExtTab() call
   (the boot path switches to finance during script evaluation, so a later
   `let` would be a TDZ ReferenceError that kills the whole page). */
let extLastTab = "finance";

function setExtTab(name) {
  const tabs = Array.prototype.slice.call(
    document.querySelectorAll("#view-exchange .ext-tab"));
  if (!tabs.length) return;
  if (!tabs.some(b => b.dataset.tab === name)) name = tabs[0].dataset.tab;
  extLastTab = name;              // car D: user tabs re-render keeps the view
  tabs.forEach(b => {
    const on = b.dataset.tab === name;
    b.classList.toggle("is-active", on);
    b.setAttribute("aria-selected", String(on));
    b.tabIndex = on ? 0 : -1;          // roving tabindex (WAI-ARIA tabs)
  });
  document.querySelectorAll("#view-exchange [data-tabpanel]").forEach(p => {
    p.hidden = p.dataset.tabpanel !== name;
  });
}

function initExtTabs() {
  const tabs = Array.prototype.slice.call(
    document.querySelectorAll("#view-exchange .ext-tab"));
  tabs.forEach((b, i) => {
    b.addEventListener("click", () => setExtTab(b.dataset.tab));
    b.addEventListener("keydown", e => {
      const step = e.key === "ArrowRight" ? 1 : (e.key === "ArrowLeft" ? -1 : 0);
      if (!step) return;
      e.preventDefault();
      const next = tabs[(i + step + tabs.length) % tabs.length];
      next.focus();
      setExtTab(next.dataset.tab);
    });
  });
}
initExtTabs();
setExtTab("finance");                  // default tab, whatever the markup says

/* --------------------------- keyless quotes (GET /api/quotes) ----------
   READ-ONLY public market data behind one route: market=cn (Sina wire,
   GBK + its mandatory Referer) or market=us (Yahoo chart JSON), symbol as
   typed. The SERVER is the only source of numbers — a failure renders its
   honest error verbatim (never a guess, never a stale figure), exactly like
   the exchange probe above. The endpoint carries its own 10/60s budget and
   an offline seam (AIDOG_QUOTES_URL) for the tests. */
let extQuoteMsg = null;     // {k, f, err} — re-translated on every render
let extQuoteData = null;    // last 200 payload (rendered verbatim)
let extQuoteErr = null;     // honest server error string, or null
let extQuoteBusy = false;

function extQuoteDefault(market) { return market === "us" ? "AAPL" : "sh600519"; }

function extQuoteNum(v) {
  return typeof v === "number" && isFinite(v) ? Math.round(v * 10000) / 10000 : null;
}

function extQuoteLine(d) {
  const price = extQuoteNum(d.price);
  const chg = extQuoteNum(d.change);
  const pct = extQuoteNum(d.pct);
  let line = String(d.name || d.symbol || "") + " (" + String(d.symbol || "") + ")";
  if (price !== null) line += "  " + price + (d.currency ? " " + d.currency : "");
  if (chg !== null && pct !== null) {
    line += "  " + (chg >= 0 ? "+" : "") + chg + " (" +
      (pct >= 0 ? "+" : "") + pct.toFixed(2) + "%)";
  }
  if (d.ts) line += "  · " + new Date(Number(d.ts) * 1000).toLocaleString();
  return line;
}

function renderExtQuotes() {
  const msg = document.getElementById("extQuoteMsg");
  if (msg) {
    msg.textContent = extQuoteMsg ? t(extQuoteMsg.k, extQuoteMsg.f) : "";
    msg.classList.toggle("err", !!(extQuoteMsg && extQuoteMsg.err));
  }
  const out = document.getElementById("extQuoteResult");
  if (out) {
    out.textContent = extQuoteErr ? extQuoteErr
      : (extQuoteData ? extQuoteLine(extQuoteData)
        : t("ext.quotes.idle", "pick a market, type a symbol, then press FETCH"));
    out.classList.toggle("is-err", !!extQuoteErr);
  }
  const btn = document.getElementById("extQuoteBtn");
  if (btn) btn.disabled = extQuoteBusy;
}

async function extQuoteFetch() {
  if (extQuoteBusy) return;
  const sel = document.getElementById("extQuoteMarket");
  const market = sel ? String(sel.value || "cn") : "cn";
  const inp = document.getElementById("extQuoteSymbol");
  const symbol = inp ? String(inp.value || "").trim() : "";
  extQuoteBusy = true;
  extQuoteErr = null;
  extQuoteMsg = { k: "ext.quotes.working", f: "fetching…" };
  renderExtQuotes();
  try {
    const res = await fetch("/api/quotes?market=" + encodeURIComponent(market) +
      "&symbol=" + encodeURIComponent(symbol));
    const body = await res.json().catch(() => null);
    if (res.ok && body && body.ok === true) {
      extQuoteData = body;
      extQuoteMsg = { k: "ext.quotes.ok", f: "quote ✓" };
    } else {
      extQuoteData = null;
      extQuoteErr = body && body.error ? String(body.error) : ("HTTP " + res.status);
      extQuoteMsg = { k: "ext.quotes.failed", f: "quote fetch failed", err: true };
    }
  } catch (e) {
    extQuoteData = null;
    extQuoteErr = String(e).slice(0, 200);
    extQuoteMsg = { k: "ext.quotes.failed", f: "quote fetch failed", err: true };
  } finally {
    extQuoteBusy = false;
    renderExtQuotes();
  }
}

/* --------------------------------------------- W2 order approval panel --
   Plans are prepared server-side (exchange_prepare_order) and decided by
   the OWNER here: the model's execute step receives only the plan id, so it
   can never approve its own plan. GET /api/exchange/plans lists them newest
   first; POST /api/exchange/plans/<id> {action: approve|reject|cancel} with
   the Bearer token makes a decision (same write-op contract as evoPost()).
   Every server string (reason / fee_note / status / venue / error text) is
   rendered VERBATIM as data through escapeHtml(); only labels come from the
   locale packs. Nothing is ever invented: an empty queue says so. */
let exPlans = null;        // array of plan objects | null (never loaded)
let exActivity = null;     // audit #11 c2: the local activity baseline fact
let exPlansErr = null;     // honest failure string from the list GET (verbatim)
let exPlansBusy = false;   // list fetch in flight
const exDeciding = {};     // plan id -> action while its POST is in flight
let exPlanMsg = null;      // {id, raw} last decision error, shown on that card

function exW3() {
  return (capsData && capsData.web3 && typeof capsData.web3 === "object")
    ? capsData.web3 : null;
}

/* numbers are DATA: fixed-point, trailing zeros trimmed, never localized */
function exNum(v, dp) {
  if (v === null || v === undefined || v === "") return "\u2014";
  const n = Number(v);
  if (!isFinite(n)) return String(v);
  let s = n.toFixed(dp === undefined ? 6 : dp);
  if (s.indexOf(".") >= 0) s = s.replace(/0+$/, "").replace(/\.$/, "");
  return s;
}

function exClock(epoch) {           // epoch SECONDS -> local HH:MM:SS
  const ms = Number(epoch) * 1000;
  if (!isFinite(ms)) return "\u2014";
  const d = new Date(ms);
  const p = x => String(x).padStart(2, "0");
  return p(d.getHours()) + ":" + p(d.getMinutes()) + ":" + p(d.getSeconds());
}

function exDur(sec) {
  const s = Math.max(0, Math.floor(sec));
  const p = x => String(x).padStart(2, "0");
  return p(Math.floor(s / 3600)) + ":" + p(Math.floor(s / 60) % 60) +
    ":" + p(s % 60);
}

function exExpiryText(p) {          // "" when the plan carries no expiry
  const exp = p && p.expires_at !== null && p.expires_at !== undefined
    ? Number(p.expires_at) : NaN;
  if (!isFinite(exp) || exp <= 0) return "";
  const clock = exClock(exp);
  const left = exp - Date.now() / 1000;
  return left > 0
    ? t("ex.plan.expires", "expires {time} \u00b7 in {left}")
        .replace("{time}", clock).replace("{left}", exDur(left))
    : t("ex.plan.expired", "expired {time}").replace("{time}", clock);
}

/* the server's own failure string, verbatim — never a vague substitute */
function exErrText(res, body) {
  if (body && typeof body === "object") {
    if (typeof body.error === "string" && body.error) return body.error;
    if (typeof body.message === "string" && body.message) return body.message;
    if (Array.isArray(body.details) && body.details.length) {
      return body.details.map(String).join("; ");
    }
  }
  return "HTTP " + (res && res.status ? res.status : 0);
}

async function exPlansLoad() {
  if (exPlansBusy) return;
  exPlansBusy = true;
  renderExPlans();
  try {
    const res = await fetch("/api/exchange/plans");
    const body = await res.json().catch(() => null);
    if (res.ok && body && Array.isArray(body.plans)) {
      exPlans = body.plans.filter(p => p && typeof p === "object");
      exActivity = (body.activity && typeof body.activity === "object")
        ? body.activity : null;
      exPlansErr = null;
    } else {
      exPlansErr = exErrText(res, body);   // keep any last good list visible
    }
  } catch (e) {
    exPlansErr = String(e).slice(0, 200);
  } finally {
    exPlansBusy = false;
    renderExPlans();
  }
}

async function exDecide(id, action) {
  id = String(id === null || id === undefined ? "" : id);
  if (!id || exDeciding[id]) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {                 // same honest token rule as every write op
    exPlanMsg = { id: id, raw: t("save.needToken", "token required") };
    renderExPlans();
    return;
  }
  exPlanMsg = null;
  exDeciding[id] = action;
  renderExPlans();               // buttons go disabled while the POST flies
  try {
    const res = await fetch("/api/exchange/plans/" + encodeURIComponent(id), {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: action }) });
    const body = await res.json().catch(() => null);
    if (res.ok && body && body.plan && typeof body.plan === "object") {
      const list = Array.isArray(exPlans) ? exPlans.slice() : [];
      const i = list.findIndex(p => p && String(p.id) === id);
      if (i >= 0) list[i] = body.plan; else list.unshift(body.plan);
      exPlans = list;
      exPlanMsg = null;
      refreshCaps();              // pending/approved/spent counts follow
    } else if (res.status === 409 && body && body.needs_signature
               && body.request) {
      // Car V-2: the click asked the broker for a signature instead of
      // approving. The row must say WHO can give it and HOW — a 409 with no
      // road is the dead end the update car spent a release removing.
      const req = body.request || {};
      const cmd = String(req.command || "");
      exPlanMsg = {
        id: id,
        raw: t("ex.needsSig", "a signature is needed: run this in a terminal")
          + " — " + cmd + (req.expires_in_sec
            ? "  (" + t("broker.left", "{n}s left")
                .replace("{n}", String(req.expires_in_sec)) + ")" : ""),
      };
      loadBrokerStatus();        // the broker card lists it right away
    } else {
      exPlanMsg = { id: id, raw: exErrText(res, body) };  // 401 et al., verbatim
    }
  } catch (e) {
    exPlanMsg = { id: id, raw: String(e).slice(0, 200) };
  } finally {
    delete exDeciding[id];
    renderExPlans();
  }
}

function exPlanCard(p) {
  const id = String(p.id === null || p.id === undefined ? "" : p.id);
  const rows = exRows();
  const vrow = rows.find(v => String(v.key) === String(p.venue));
  const venue = vrow && vrow.label ? String(vrow.label)
    : (p.venue === null || p.venue === undefined ? "" : String(p.venue));
  const sym = p.symbol === null || p.symbol === undefined ? "" : String(p.symbol);
  const raw = v => (v === null || v === undefined ? "" : String(v));
  const g1 = [raw(p.side), raw(p.order_type)].filter(Boolean).join(" \u00b7 ");
  const status = raw(p.status);
  const g2 = [status, raw(p.approval)].filter(Boolean).join(" \u00b7 ");
  const badges = [g1, g2].filter(Boolean).map(b =>
    `<span class="chat-badge">${escapeHtml(b)}</span>`).join("");

  const price = (p.price === null || p.price === undefined)
    ? (raw(p.order_type) || "\u2014") : exNum(p.price);
  const slip = (p.slippage_bps === null || p.slippage_bps === undefined)
    ? t("ex.plan.slippageNa", "slippage n/a")
    : t("ex.plan.slippage", "slippage {v} bps")
        .replace("{v}", exNum(p.slippage_bps, 2));
  const fee = (p.fee_usd === null || p.fee_usd === undefined)
    ? t("ex.plan.feeNote", "fee {note}")
        .replace("{note}", raw(p.fee_note) || "\u2014")   // note verbatim
    : t("ex.plan.fee", "fee {v} USD").replace("{v}", exNum(p.fee_usd));

  const lines = [
    t("ex.plan.qty", "qty {v}").replace("{v}", exNum(p.qty)) + " \u00b7 " +
      t("ex.plan.price", "price {v}").replace("{v}", price),
    t("ex.plan.notional", "notional {v} USD")
        .replace("{v}", exNum(p.notional_usd)) + " \u00b7 " + slip,
    fee,
  ];
  const exp = exExpiryText(p);
  const expEl = exp ? `<div class="stat-note" data-ex-exp="${escapeHtml(id)}">` +
    `${escapeHtml(exp)}</div>` : "";
  const tail = [];
  if (raw(p.order_id)) tail.push(
    t("ex.plan.orderId", "order {v}").replace("{v}", raw(p.order_id)));
  if (raw(p.reason)) tail.push(
    t("ex.plan.reason", "reason: {v}").replace("{v}", raw(p.reason)));

  const busy = !!exDeciding[id];
  const acts = status === "pending"
    ? [["approve", "ex.plan.approve", "APPROVE", true],
       ["reject", "ex.plan.reject", "REJECT", false]]
    : status === "approved"
      ? [["cancel", "ex.plan.cancel", "CANCEL", false]] : [];
  const buttons = acts.map(a =>
    `<button class="btn${a[3] ? " primary" : ""}" type="button"` +
    ` data-ex-act="${a[0]}" data-plan="${escapeHtml(id)}"${busy ? " disabled" : ""}>` +
    `${escapeHtml(t(a[1], a[2]))}</button>`).join("");
  let msg = "";
  if (busy) {
    msg = `<span class="save-state">${escapeHtml(
      t("ex.plan.working", "working\u2026"))}</span>`;
  } else if (exPlanMsg && exPlanMsg.id === id) {
    msg = `<span class="save-state err">${escapeHtml(String(exPlanMsg.raw))}</span>`;
  }

  return `<div class="mini" data-plan="${escapeHtml(id)}">` +
    `<div class="gal-name">${escapeHtml(venue)}${sym ? " \u00b7 " + escapeHtml(sym) : ""}</div>` +
    (badges ? `<div class="head-status" style="margin-top:6px">${badges}</div>` : "") +
    lines.map(l => `<div class="stat-note">${escapeHtml(l)}</div>`).join("") +
    expEl +
    tail.map(l => `<div class="stat-note">${escapeHtml(l)}</div>`).join("") +
    ((acts.length || msg)
      ? `<div class="ctl-actions">${buttons}${msg}</div>` : "") +
    `</div>`;
}

function renderExThreshold() {
  const line = document.getElementById("exThreshold");
  const hint = document.getElementById("exThresholdHint");
  const w = exW3();
  if (!line) return;
  if (!w) {
    line.innerHTML = `<span class="chip">${escapeHtml(t("ex.thr.needCaps",
      "threshold data unavailable \u2014 this build has no web3 capability block"))}</span>`;
    if (hint) hint.hidden = true;
    return;
  }
  const chips = [
    t("ex.thr.perTx", "per-tx cap {v} USD")
      .replace("{v}", exNum(w.auto_usd_per_tx)),
    t("ex.thr.daily", "daily cap {v} USD")
      .replace("{v}", exNum(w.auto_usd_daily)),
    t("ex.thr.spent", "spent today {v} USD \u00b7 {day}")
      .replace("{v}", exNum(w.spent_today_usd))
      .replace("{day}", w.ledger_day ? String(w.ledger_day) : "\u2014"),
  ];
  line.innerHTML = chips.map(c =>
    `<span class="chip">${escapeHtml(c)}</span>`).join("");
  if (hint) {
    const zero = Number(w.auto_usd_per_tx) === 0 && Number(w.auto_usd_daily) === 0;
    hint.hidden = !zero;
    if (zero) hint.textContent = t("ex.thr.hint",
      "both caps are 0 \u2014 nothing auto-approves; every plan waits for your decision here");
  }
}

function renderExPlans() {
  const act = document.getElementById("exActivity");
  if (act) {
    const a = exActivity;
    if (a && a.above === true) {
      act.hidden = false;
      act.textContent = t("ex.activity.above",
        "Today is above your recent order activity ({c} orders, ${s} USD vs a baseline of {bc} / ${bs} USD) — check the orders below if this was not you.")
        .replace("{c}", String(a.today?.count ?? 0))
        .replace("{s}", String(a.today?.spent_usd ?? 0))
        .replace("{bc}", String(a.baseline?.count ?? 0))
        .replace("{bs}", String(a.baseline?.spent_usd ?? 0));
    } else {
      act.hidden = true;
      act.textContent = "";
    }
  }
  const w = exW3();
  const cnt = document.getElementById("exPlansCount");
  if (cnt) {
    cnt.textContent = w
      ? t("ex.plans.count", "{p} pending \u00b7 {a} approved")
          .replace("{p}", exNum(w.pending_plans, 0))
          .replace("{a}", exNum(w.approved_plans, 0))
      : "";
  }
  const ex = exBlock();
  const gate = document.getElementById("exGate");
  if (gate) {
    const g = ex && ex.order_gate ? String(ex.order_gate) : "";
    gate.textContent = g
      ? t("ex.gate", "approval gate {v}").replace("{v}", g) : "";
    gate.hidden = !g;
  }

  const list = document.getElementById("exPlans");
  if (!list) return;
  const parts = [];
  if (exPlansErr) {   // the server's own string, verbatim — never silent
    parts.push(`<div class="save-state err">${escapeHtml(exPlansErr)}</div>`);
  }
  if (exPlans === null) {
    if (!exPlansErr) parts.push(`<div class="gal-empty">${escapeHtml(
      t("ex.plans.loading", "loading plans\u2026"))}</div>`);
  } else if (!exPlans.length) {
    parts.push(`<div class="gal-empty">${escapeHtml(t("ex.plans.empty",
      "no plans waiting \u2014 plans are created by exchange_prepare_order; nothing here executes by itself"))}</div>`);
  } else {
    parts.push(exPlans.map(exPlanCard).join(""));
  }
  list.innerHTML = parts.join("");
  list.querySelectorAll("[data-ex-act]").forEach(btn => {
    btn.addEventListener("click", () =>
      exDecide(btn.getAttribute("data-plan"), btn.getAttribute("data-ex-act")));
  });
}

/* per-second expiry line refresh (only the clock/countdown text changes —
   no full re-render, so in-flight buttons keep their state) */
function exTick() {
  if (currentView !== "exchange" || !Array.isArray(exPlans) || !exPlans.length) return;
  document.querySelectorAll("[data-ex-exp]").forEach(el => {
    const id = el.getAttribute("data-ex-exp");
    const p = exPlans.find(x => x && String(x.id) === id);
    if (p) el.textContent = exExpiryText(p);
  });
}

/* ---------------------------------------------------------------- status -- */
/* batch 4-5 (amber write target): the profile this console WRITES to stays
   on screen above every view — settings, memory, the chat session and the
   approval gates all land in the ACTIVE profile, so the owner reads it
   BEFORE a write, not after. Text comes from /api/status (statusData.profile,
   "" = default) and is repainted on every status refresh and language
   switch; it is only rebuilt when the string actually changes, so the
   role=status region never re-announces an unchanged destination. */
function renderWriteTarget() {
  const el = document.getElementById("wbText");
  if (!el) return;
  const p = (statusData && typeof statusData.profile === "string" &&
             statusData.profile) ? statusData.profile : "default";
  const tpl = t("wb.body",
    "profile {p} — settings, memory, chat session and approvals are written here");
  const at = tpl.indexOf("{p}");
  const full = at >= 0 ? tpl.slice(0, at) + p + tpl.slice(at + 3) : tpl;
  if (el.dataset.rendered === full) return;
  el.textContent = "";
  if (at < 0) {
    el.textContent = full;
  } else {
    el.appendChild(document.createTextNode(tpl.slice(0, at)));
    const b = document.createElement("span");
    b.className = "wb-profile";
    b.textContent = p;
    el.appendChild(b);
    el.appendChild(document.createTextNode(tpl.slice(at + 3)));
  }
  el.dataset.rendered = full;
  // keep an OPEN panel truthful when the active profile changes underneath it
  const _wp = document.getElementById("wbPanel");
  if (_wp && !_wp.hidden) renderWriteTargetPanel();
}

/* batch 4-5 follow-up (2026-12-01): the amber strip was read-only, so a
   newcomer could read "profile default" and have nowhere to go with it.
   It is now a disclosure: the tag line is the button, the panel says in one
   sentence what a profile is, lists what GET /api/profiles already reports,
   and the ONE action jumps to the profile card that already lives in
   Settings. No new backend, no new write path — the entry point was the
   missing half. */
function wbFill(tpl, p) {
  const at = tpl.indexOf("{p}");
  return at >= 0 ? tpl.slice(0, at) + p + tpl.slice(at + 3) : tpl;
}

function renderWriteTargetPanel() {
  const lead = document.getElementById("wbLead");
  if (!lead) return;
  const p = (statusData && typeof statusData.profile === "string" &&
             statusData.profile) ? statusData.profile : "default";
  lead.textContent = wbFill(t("wb.lead",
    "Everything you change here — settings, memory, chat history and " +
    "approval decisions — is saved under one profile, and right now that " +
    "profile is {p}."), p);

  const list = document.getElementById("wbList");
  if (!list) return;
  list.textContent = "";
  const rows = (profData && Array.isArray(profData.profiles))
    ? profData.profiles : null;
  if (!rows || !rows.length) {
    const empty = document.createElement("p");
    empty.className = "wb-empty";
    empty.textContent = t("wb.unavailable",
      "The profile list could not be read — the profile card in Settings has the detail.");
    list.appendChild(empty);
    return;
  }
  rows.forEach(row => {
    const name = String((row && row.name) || "");
    if (!name) return;
    const chip = document.createElement("span");
    const active = row.active || (p === name) || (!name && p === "default");
    chip.className = "wb-chip" +
      (active ? " is-active" : "") + (row.default ? " is-default" : "");
    const bits = [name];
    if (active) bits.push(t("wb.activeMark", "current"));
    if (row.default) bits.push(t("prof.defaultBadge", "default"));
    chip.textContent = bits.join(" · ");
    chip.title = name;
    list.appendChild(chip);
  });
}

const wbToggleEl = document.getElementById("wbToggle");
if (wbToggleEl) {
  wbToggleEl.addEventListener("click", async () => {
    const panel = document.getElementById("wbPanel");
    const open = wbToggleEl.getAttribute("aria-expanded") === "true";
    wbToggleEl.setAttribute("aria-expanded", open ? "false" : "true");
    if (panel) panel.hidden = open;
    if (open) return;
    renderWriteTargetPanel();
    if (!profData) {                 // first open only: one read, then cached
      await refreshProfiles();
      renderWriteTargetPanel();
    }
  });
}

const wbManageEl = document.getElementById("wbManage");
if (wbManageEl) {
  wbManageEl.addEventListener("click", () => {
    const panel = document.getElementById("wbPanel");
    if (panel) panel.hidden = true;
    if (wbToggleEl) wbToggleEl.setAttribute("aria-expanded", "false");
    setView("settings", true);
    const block = document.getElementById("profBlock");
    if (block) {
      block.scrollIntoView({ block: "center", behavior: "smooth" });
      const first = block.querySelector("input, button");
      if (first) first.focus({ preventScroll: true });
    }
  });
}

function renderStatus() {
  if (!statusData) return;
  const panels = statusData.panels || [];
  const adv = statusData.advisory || { level: "info", reasons: [] };

  // service health summary — the retired ring's information, carried as text
  const up = panels.filter(p => p.state === "up").length;
  // Car CONS-2: two honesty rules for the first sentence an owner reads.
  //   * an empty panel list is NOT a healthy one -- `0 === 0` used to print
  //     "All systems nominal · 0 of 5 online", a reassuring claim about
  //     nothing. Nominal needs at least one component that says it is up.
  //   * the denominator is the number of panels the payload actually carries,
  //     never a literal 5 written into the pack: the console may not claim a
  //     whole it was not told about (the server sends five today, and the
  //     sentence has to keep telling the truth if that ever changes).
  const total = panels.length;
  document.getElementById("svcSummary").textContent =
    (total && up === total ? t("svc.all", "All systems nominal")
                           : t("svc.degraded", "System degraded")) +
    " · " + t("svc.sub", "{n} of {total} online")
      .replace("{n}", up).replace("{total}", total) +
    " · " + (statusData.version || "") +
    // Car F: active profile name (bare noun, no locale key); absent/empty
    // field = default profile = pre-car-F output, byte for byte.
    ((statusData.profile || "") ? " · " + statusData.profile : "");

  // advisory chip + ticker
  const chip = document.getElementById("advChip");
  chip.className = "chip adv-" + adv.level;
  chip.textContent = t("adv." + adv.level, adv.level.toUpperCase());
  const ticker = document.getElementById("ticker");
  ticker.className = "ticker " + adv.level;
  const tickText = document.getElementById("tickerText");
  if (adv.level === "info") {
    tickText.textContent = t("ticker.ok", "All monitored systems nominal — advisory protocol idle.");
  } else {
    tickText.textContent = t("ticker." + adv.level,
      adv.level === "urgent" ? "Intervention required." : "Attention advised.");
  }
  document.getElementById("reasonList").innerHTML =
    (adv.reasons || []).map(reasonHtml).join("<br>");

  // uptime / reboot chip
  const sys = statusData.system || {};
  const boot = document.getElementById("uptimeChip");
  if (sys.boot_ts) {
    const d = new Date(sys.boot_ts * 1000);
    const hh = String(d.getHours()).padStart(2, "0") + ":" + String(d.getMinutes()).padStart(2, "0");
    const upH = Math.floor(sys.uptime_sec / 3600), upM = Math.floor((sys.uptime_sec % 3600) / 60);
    boot.textContent = t("head.boot", "BOOT") + " " + hh + " · UP " + upH + "h" +
      String(upM).padStart(2, "0") + "m";
    if ((sys.reboots || []).length) {
      // relayout P3: semantic class, not an inline colour (inline would
      // outrank the chip stylesheet and leave a slate dot under amber text)
      boot.classList.add("st-warn");
      boot.title = t("head.rebootSeen", "reboot detected (see stream)");
    }
  }

  // relayout 4.1 (0.5.82): the Overview panels are TABLE rows now — same
  // data, same #panels id, same four-state chip vocabulary as everywhere else
  // (.st-ok / .st-err / .st-warn / .st-off carry dot + ink, never colour
  // alone). The detail column prints exactly what the cards used to print.
  const stateChip = { up: "st-ok", down: "st-err", unknown: "st-warn" };
  document.getElementById("panels").innerHTML = panels.map(p => `
    <tr>
      <td class="svc-name">${escapeHtml(t("panel." + p.id, p.id))}</td>
      <td class="svc-state"><span class="chip ${stateChip[p.state] || "st-off"}">${escapeHtml(t("state." + p.state, p.state.toUpperCase()))}</span></td>
      <td class="svc-detail">${escapeHtml(p.detail || "—")}</td>
    </tr>`).join("");

  // Wave 3 (X3): the raw status.mycore block — the panels only summarize it.
  renderMycoreFacts();

  // memory gauges
  const mem = statusData.memory || {};
  const pct = (v, l) => Math.min(100, Math.round((v / l) * 100));
  document.getElementById("memBar").style.width = pct(mem.curated_chars || 0, mem.curated_limit || 2200) + "%";
  document.getElementById("memNum").textContent = `${mem.curated_chars || 0}/${mem.curated_limit || 0}`;
  document.getElementById("userBar").style.width = pct(mem.user_chars || 0, mem.user_limit || 1375) + "%";
  document.getElementById("userNum").textContent = `${mem.user_chars || 0}/${mem.user_limit || 0}`;

  // channel table
  const cfg = statusData.config || {};
  const rows = [
    [t("config.provider", "Provider"), cfg.model_provider],
    [t("config.endpoint", "Endpoint"), cfg.model_base_url],
    [t("config.model", "Model"), cfg.model_default],
    [t("config.fallback", "Fallback chain"), cfg.fallback_enabled ? t("common.on", "enabled") : t("common.off", "off")],
    [t("config.telemetry", "Telemetry"), cfg.telemetry_off ? t("config.telemetry_off", "disabled") : "⚠ CHECK"],
    [t("config.skills", "External skills"), (cfg.external_skill_dirs || []).length],
  ];
  document.getElementById("cfgTable").innerHTML = rows.map(([k, v]) =>
    `<tr><td>${escapeHtml(k)}</td><td>${escapeHtml(v == null ? "—" : String(v))}</td></tr>`).join("");

  // audio on level escalation (beep) + spoken line (Phase ② voice;
  // spoken only when armed and UI sound is on — owner: sound switch reused)
  if (lastAdvLevel && lastAdvLevel !== adv.level) {
    beep(adv.level === "urgent" ? 420 : adv.level === "warn" ? 620 : 880, 0.1);
    if (voiceReady && settings.sound && !voiceBusy) {
      const line = adv.level === "info" ? t("ticker.ok", "All systems nominal.")
        : adv.level === "urgent" ? t("ticker.urgent", "Intervention required.")
        : t("ticker.warn", "Attention advised.");
      speak(line, { onDeviceOnly: true });
    }
  }
  lastAdvLevel = adv.level;

  applyAlert(adv);
}

/* car AE-1: taking over the screen means taking over the reader too -------
   A layer can be visible and still be invisible: no dialog role, no label,
   and focus left outside it. These two helpers move focus IN when the layer
   appears (the SAVE/CANCEL row for the unsaved prompt, the box itself for an
   URGENT takeover, which carries no actions) and put it BACK where it was on
   close, so a keyboard user never has to hunt for where they came from. */
let alertFocusReturn = null;

function alertTakeFocus() {
  const layer = document.getElementById("alertLayer");
  if (!layer || layer.hidden) return;
  const active = document.activeElement;
  if (!alertFocusReturn && active && active !== document.body) {
    alertFocusReturn = active;
  }
  const actions = document.getElementById("alertActions");
  const target = (actions && !actions.hidden)
    ? document.getElementById("alertSaveBtn")
    : document.getElementById("alertBox");
  if (target && target !== document.activeElement) {
    try { target.focus({ preventScroll: true }); } catch (e) { /* best effort */ }
  }
}

function alertRestoreFocus() {
  const el = alertFocusReturn;
  alertFocusReturn = null;
  if (el && el.isConnected && typeof el.focus === "function") {
    try { el.focus({ preventScroll: true }); } catch (e) { /* best effort */ }
  }
}

function applyAlert(adv) {
  const forced = (params.get("alert") || settings.alert_preview || "off").toLowerCase();
  const isPreview = forced === "urgent" || forced === "warn";
  const effective = isPreview ? forced : adv.level;
  const layer = document.getElementById("alertLayer");
  const show = effective === "urgent" && dismissedLevel !== forced + "|" + (adv.reasons || []).join(";");
  // unsaved-changes prompt (owner 2026-11-13) owns the layer until it is
  // answered: a non-urgent poll must never hide it, and a REAL urgent
  // takeover drops it (mutual exclusion — urgent wins).
  if (unsavedMode && !show) return;
  if (show && unsavedMode) closeUnsavedAlert();
  const newlyShown = show && layer.hidden;   // speak once per takeover, not per poll
  layer.hidden = !show;
  document.getElementById("previewTag").hidden = !isPreview;
  if (show) {
    const reasons = (adv.reasons || []);
    document.getElementById("alertReasons").innerHTML =
      (reasons.length ? reasons : [t("alert.previewReason", "forced preview state")])
        .map(reasonLi).join("");
    document.getElementById("alertActions").hidden = true;   // URGENT carries no actions
    beep(420, 0.12);
    if (newlyShown && voiceReady && settings.sound) {
      speak(t("alert.speak", "Urgent. Intervention required."), { onDeviceOnly: true });
    }
  }
  if (show && newlyShown) alertTakeFocus();
}

/* -------------------------------- unsaved-changes prompt (2026-11-13) --
   Leaving Settings with pending edits raises the SAME takeover layer the
   watchdog uses (two buttons, zero new locale keys) instead of silently
   dropping them. SAVE runs the real save and only a clean save leaves;
   CANCEL discards via saveBarCancel() and leaves; Esc / any other tap
   dismisses and STAYS (the edits stay in the DOM). `pendingLeave` holds
   the target view while the prompt is open. */
let pendingLeave = null;      // target view once the prompt is answered
let unsavedMode = false;      // the alert layer hosts the unsaved prompt
let unsavedJustOpened = false; // the click that RAISED the prompt is still
                               // bubbling — it must never count as a dismiss
                               // (otherwise nav-with-dirty flashes the prompt
                               // shut and the click looks like a dead button)

function dirtyCards() {
  return Array.from(
    document.querySelectorAll(".set-grid > .card[data-dirty='1']"));
}

function showUnsavedAlert(dirty) {
  unsavedMode = true;
  unsavedJustOpened = true;
  setTimeout(() => { unsavedJustOpened = false; }, 0);   // next tick only
  const title = document.getElementById("alertTitle");
  title.dataset.i18n = "save.dirty";       // relang repaints the right face
  title.textContent = t("save.dirty", "unsaved changes");
  document.getElementById("alertReasons").innerHTML = dirty.map(c => {
    const h = c.querySelector("h2");
    return `<li>&gt; ${escapeHtml(h ? h.textContent.trim() : "")}</li>`;
  }).join("");
  document.getElementById("previewTag").hidden = true;
  document.getElementById("alertActions").hidden = false;
  document.getElementById("alertLayer").hidden = false;
  alertTakeFocus();
}

function closeUnsavedAlert() {
  unsavedMode = false;
  pendingLeave = null;
  document.getElementById("alertActions").hidden = true;
  const title = document.getElementById("alertTitle");
  title.dataset.i18n = "alert.title";
  title.textContent = t("alert.title", "⚠ URGENT");
  document.getElementById("alertLayer").hidden = true;
  alertRestoreFocus();
}

async function unsavedSaveThenLeave() {
  const target = pendingLeave;
  await saveSettings();                       // err rows keep the user here
  const st = document.getElementById("saveState");
  const ok = !!(st && st.dataset.saveKind && !st.classList.contains("err"));
  closeUnsavedAlert();
  if (ok && target) {
    // success clears every dirty mark (observer) — belt-and-suspenders so
    // the gate can never re-fire on a lagging microtask
    document.querySelectorAll(".set-grid > .card[data-dirty='1']")
      .forEach(c => delete c.dataset.dirty);
    setView(target, true);
  }
}

async function unsavedCancelThenLeave() {
  const target = pendingLeave;
  try { await saveBarCancel(); } catch (e) { /* dirty flags already down */ }
  closeUnsavedAlert();
  if (target) setView(target, true);
}

document.getElementById("alertSaveBtn").addEventListener("click",
  e => { e.stopPropagation(); unsavedSaveThenLeave().catch(() => {}); });
document.getElementById("alertCancelBtn").addEventListener("click",
  e => { e.stopPropagation(); unsavedCancelThenLeave().catch(() => {}); });

// native prompt for reload / tab close while edits are pending
window.addEventListener("beforeunload", e => {
  if (dirtyCards().length) { e.preventDefault(); e.returnValue = ""; }
});

document.addEventListener("keydown", e => {
  if (e.key === "Escape") {
    if (unsavedMode) { closeUnsavedAlert(); return; }   // dismiss = STAY
    const adv = (statusData && statusData.advisory) || { reasons: [] };
    const forced = (params.get("alert") || settings.alert_preview || "off").toLowerCase();
    dismissedLevel = forced + "|" + (adv.reasons || []).join(";");
    document.getElementById("alertLayer").hidden = true;
    alertRestoreFocus();
  }
});
document.addEventListener("click", e => {
  const layer = document.getElementById("alertLayer");
  if (layer.hidden) return;
  if (unsavedMode) {
    // the two buttons own their own flow; ANY other tap dismisses and STAYS
    if (unsavedJustOpened) return;     // the opening click itself — not a dismiss
    if (e.target.closest && e.target.closest("#alertActions")) return;
    closeUnsavedAlert();
    return;
  }
  if ((layer.contains(e.target)) && !e.target.closest(".alert-box") === false) {
    layer.hidden = true;
    alertRestoreFocus();
  } else if (e.target === layer) {
    layer.hidden = true;
    alertRestoreFocus();
  }
});

/* --------------------------------------------------------------- usage -- */
function dispInfo() {
  // cost is computed in source CNY; display converts per /api/usage `display`.
  // Missing FX keeps the chosen unit and an unknown amount.
  const d = (usageData && usageData.display) || null;
  const rate = d && typeof d.rate_cny_per_unit === "number" && d.rate_cny_per_unit > 0
    ? d.rate_cny_per_unit : null;
  if (!d) return { sym: "", code: "", rate: null, fxOff: true };
  return { sym: d.currency + " ", code: d.currency, rate, fxOff: !rate };
}
function fmtCost(cny) {
  const d = dispInfo();
  if (cny == null || !Number.isFinite(Number(cny)) || !d.rate) return "?";
  const v = cny / d.rate;
  const n = v >= 100 ? Math.round(v).toLocaleString()
    : v >= 1 ? v.toFixed(1) : v.toFixed(2);
  return d.sym + n;
}

/* Wave 3 (X3): status.mycore{service,watchdog} rendered as its own readout
   under the Services panels — service pid / last event, watchdog liveness /
   state-file age / per-target verdicts / last sanitized line.
   Labels use reserved keys whose fallback is the English metric name: the
   0.5.53 i18n completion lane added both pack entries (795 keys per pack),
   so t() resolves in each locale and still falls back honestly if a key is
   ever missing.
   Fail-soft by shape: no mycore object, or neither sub-object with a state,
   hides the whole block — never a guessed state. */
function renderMycoreFacts() {
  const box = document.getElementById("mycoreFacts");
  if (!box) return;
  const m = statusData && statusData.mycore;
  const svc = (m && typeof m.service === "object" && m.service) ? m.service : null;
  const wdf = (m && typeof m.watchdog === "object" && m.watchdog) ? m.watchdog : null;
  const cell = (key, label, value) =>
    `<div><div class="k">${escapeHtml(t(key, label))}</div>` +
    `<div class="v">${escapeHtml(value)}</div></div>`;
  const out = [];
  if (svc && svc.state) {
    const bits = [String(svc.state)];
    if (svc.pid) bits.push("pid " + svc.pid);
    if (svc.last_event) {
      bits.push("last " + String(svc.last_event) +
        (svc.last_event_at ? " · " + String(svc.last_event_at) : ""));
    }
    out.push(cell("myc.svc", "MYCORE SERVICE", bits.join(" · ")));
  }
  if (wdf && wdf.state) {
    const bits = [String(wdf.state), wdf.process ? "process on" : "process off"];
    if (typeof wdf.age_sec === "number") bits.push("age " + wdf.age_sec + "s");
    const tg = (wdf.targets && typeof wdf.targets === "object")
      ? Object.entries(wdf.targets) : [];
    if (tg.length) bits.push("targets " + tg.map(([k, v]) => k + ":" + v).join(", "));
    if (wdf.last) bits.push("last " + String(wdf.last).slice(0, 140));
    out.push(cell("myc.wd", "MYCORE WATCHDOG", bits.join(" · ").slice(0, 400)));
  }
  box.innerHTML = out.join("");
  box.hidden = out.length === 0;
}

/* ---------------------------------------- Wave 4 lane gamma: X5 + X6 -----
   Settings -> Model card. X5 = one connectivity probe of the EFFECTIVE
   failover chain; X6 = the modeltier health/cooling readout from /api/status.
   Red line: only the server's sanitized `name` and an error CLASS are ever
   rendered — no URL rewriting, no key material, no response bodies. */
async function upstreamTest() {
  const btn = document.getElementById("upTestBtn");
  const msg = document.getElementById("upTestMsg");
  const out = document.getElementById("upTestOut");
  if (!btn || !msg || !out) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("cred.needToken", "access token required — set it in Access");
    return;
  }
  btn.disabled = true;                       // loading state until answered
  msg.className = "save-state";
  msg.textContent = t("chan.testWorking", "sending…");
  out.hidden = false;
  out.textContent = "";
  try {
    const res = await fetch("/api/mycore/upstreams/test", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: "{}" });
    let body = null;
    try { body = await res.json(); } catch (e) { body = null; }
    if (!res.ok) {
      const details = (body && Array.isArray(body.details)) ? body.details : [];
      msg.className = "save-state err";
      msg.textContent = res.status + " · " +
        (details.length ? details[0]
          : ((body && body.error) || t("myc.testFail", "test failed")));
      return;
    }
    if (!Array.isArray(body)) {
      msg.className = "save-state err";
      msg.textContent = t("myc.testBadBody", "unexpected answer — honest failure");
      return;
    }
    msg.className = "save-state";
    msg.textContent = "";
    if (!body.length) {
      const note = document.createElement("div");
      note.className = "stat-note test-note";
      note.textContent = t("myc.noChain",
        "no active failover chain — add endpoints in Failover upstreams above");
      out.appendChild(note);
      return;
    }
    body.forEach(r => {
      const row = (r && typeof r === "object") ? r : {};
      const ok = row.ok === true;
      const name = String(row.name || "endpoint");
      const tail = ok
        ? (Number.isFinite(Number(row.latency_ms))
            ? Math.round(Number(row.latency_ms)) + "ms" : "—")
        : String(row.error_class || "failed");
      const el = document.createElement("div");
      el.className = "test-row " + (ok ? "ok" : "bad");
      el.textContent = (ok ? "✓ " : "✗ ") + name + " · " + tail;
      out.appendChild(el);
    });
  } catch (e) {
    // network failure stays an honest error line, never a guessed result
    msg.className = "save-state err";
    msg.textContent = t("myc.testNet", "request failed — ") +
      String((e && e.message) || e).slice(0, 80);
  } finally {
    btn.disabled = false;
  }
}

/* ------------------------------------------- D1: model discovery (round D) --
   Settings -> Model card. ONE read-only GET {base}/models through
   POST /api/models/discover (Bearer gate on the server): a directory read,
   so discovery spends ZERO tokens and never reaches a completion.
   Hard rules, mirroring the X5/X6 block above:
     - #discKey is read into one request body and nowhere else — never
       stored, never rendered, never copied into another node, and it is not
       a settings field (SAVE_BAR_SKIP), so it can never promise a save;
       EMPTY it and runDiscover names the saved MODEL_API_KEY slot instead
       (model UX car: the key lives inline on this card, one row up);
     - only the SERVER's reason word is rendered (an HTTP status or an
       exception class), never a URL, a body line or a key;
     - ADD only edits the #mycModels field (hidden since the chips
       terminal state) and dispatches one `input` event: the dirty flag,
       the sticky bar and the existing saveSettings() stay the single
       writer — discovery and the manual add box add NO write route.
       (model UX car: ADD may also FILL #mycModel when it still holds the
       shipped default — still through that one input event, never a
       direct settings write, and never a model the operator typed.)
   The chips render from the field's value and write back through the same
   input event, so typed edits, chip x, discovery ADD and the add box all
   meet in one place; activation U6 now adds through the box. */
const DISCOVER_MAX = 32;              // mycore.models grammar: at most 32 ids
// model UX car: the shipped default kernel model (server-side default too).
// The ADD auto-fill below only ever touches a field still holding THIS id
// (or an empty one) — a model the operator typed themselves is never moved.
const DEFAULT_KERNEL_MODEL = "mimo-v2.6-flash";
/* owner 2026-11-13 (model settings UX): discovery state now carries a
   SOURCE label per model (one run reads every configured upstream), the
   active source filter, the current page (10 rows a page) and the collapsed
   flag — the result list must fold and page without a browser refresh. */
let discState = { models: [], total: 0, ready: false, srcs: [],
                  filter: "", page: 0, collapsed: false };
let discMsgState = null;              // {kind, a, b, reason, raw} — relang repaint

function modelIdList() {
  const el = document.getElementById("mycModels");
  if (!el) return [];
  return String(el.value || "").split(",").map(s => s.trim()).filter(Boolean);
}

/* chips = a mirror of #mycModels. Every write goes back through ONE input
   event on the field, so dirty tracking, the sticky save bar and
   mycoreExtraPayload() see it exactly like a typed edit.
   0.5.122 (owner ask, novice usability): a chip is no longer read-only —
   tapping its label makes THAT id the kernel model (setKernelModel). The
   active one carries aria-pressed + a check mark. The × still removes it
   from the whitelist only. */
function renderModelChips() {
  const box = document.getElementById("mycModelChips");
  if (!box) return;
  const ids = modelIdList();
  const cur = String(((document.getElementById("mycModel") || {}).value) || "")
    .trim();
  box.innerHTML = "";
  box.hidden = ids.length === 0;
  ids.forEach(id => {
    const on = cur === id;
    const chip = document.createElement("span");
    chip.className = "chip" + (on ? " is-kernel" : "");
    chip.dataset.modelId = id;
    const label = document.createElement("span");
    label.className = "model-chip-use";
    label.textContent = on ? "\u2713 " + id : id;
    // The label IS the switch (role/tabindex live here, never on the wrapper,
    // so the × button is not nested inside another button).
    label.setAttribute("role", "button");
    label.setAttribute("tabindex", "0");
    label.setAttribute("aria-pressed", on ? "true" : "false");
    label.title = on ? t("myc.chipActive", "kernel model") :
      t("myc.chipUse", "use {v} as the kernel model").replace("{v}", id);
    label.setAttribute("aria-label", label.title);
    const x = document.createElement("button");
    x.type = "button";
    x.className = "model-chip-x";
    x.textContent = "\u00d7";
    x.setAttribute("aria-label",
      t("myc.chipDel", "remove {v}").replace("{v}", id));
    x.addEventListener("click", () => {
      const el = document.getElementById("mycModels");
      if (!el) return;
      el.value = modelIdList().filter(m => m !== id).join(", ");
      el.dispatchEvent(new Event("input", { bubbles: true }));
    });
    label.addEventListener("click", () => setKernelModel(id));
    label.addEventListener("keydown", e => {
      if (e.key === "Enter" || e.key === " " || e.key === "Spacebar") {
        e.preventDefault();
        setKernelModel(id);
      }
    });
    chip.appendChild(label);
    chip.appendChild(x);
    box.appendChild(chip);
  });
}

/* 0.5.122 (owner ask): is ANY other block still waiting for the sticky bar?
   Every flag saveSettings() would join, plus the card-level dirty marks the
   bar paints from. The cards that own their own SAVE button (bridge, proxy,
   backup, mission, orchestration, credentials) are deliberately absent —
   clicking a chip must never write THOSE behind the operator's back. */
function unsavedElsewhere() {
  if (document.querySelector(".set-grid > .card[data-dirty='1']")) return true;
  // bridgeDirty / proxyDirty belong here even though those cards have their
  // own SAVE button: saveSettings() joins their half-edited blocks too, so a
  // chip must never commit them on the operator's behalf. The decision row
  // (decDirty) is NOT in this list — it has its own write path and never
  // enters saveSettings().
  return [mycDirty, mycRestartDirty, epDirty, usageDirty, chanDirty, toolsDirty,
          guardDirty, obedDirty, ledDirty, regionDirty, bmDirty, chatDirty,
          teDirty,
          bridgeDirty, proxyDirty].some(Boolean)
    || (typeof hookDirty !== "undefined" && hookDirty.size > 0);
}

/* 0.5.122: tap-to-switch. One input event on #mycModel — the existing single
   write path (dirty tracking, the sticky bar, saveSettings()) stays the only
   writer. When NOTHING else is unsaved the save is immediate ("tap = the
   kernel model changed"); when other edits are pending only the selection
   moves and the sticky bar asks for SAVE, so no unrelated edit is ever
   written without the operator's consent. A server refusal renders in
   #saveState exactly like a manual save. */
function setKernelModel(id) {
  const mEl = document.getElementById("mycModel");
  if (!mEl || !id) return;
  if (String(mEl.value || "").trim() === id) { renderModelChips(); return; }
  const solo = !unsavedElsewhere();
  mEl.value = id;
  mEl.dispatchEvent(new Event("input", { bubbles: true }));
  renderModelChips();                      // repaint the active marker
  if (solo) saveSettings();
}

function discSelected() {
  return Array.prototype.map.call(
    document.querySelectorAll("#discOut input.disc-chk:checked"),
    el => String(el.value || ""));
}

function discMsg(state) { discMsgState = state || null; discPaintMsg(); }

/* ONE painter for the status line, re-run on a language switch (same idea as
   repaintSaveState): a server detail stays verbatim, our own sentences come
   from the current pack every time. */
function discPaintMsg() {
  const el = document.getElementById("discMsg");
  if (!el) return;
  const s = discMsgState;
  if (!s) { el.className = "save-state"; el.textContent = ""; return; }
  const own = s.kind === "run" || s.kind === "none" || s.kind === "found" ||
              s.kind === "full" || s.kind === "fail" || s.kind === "filled" ||
              s.kind === "missing";
  el.className = "save-state" + (own ? "" : " err");
  if (s.kind === "run") {
    el.textContent = t("myc.discoverRun", "reading the model directory…");
  } else if (s.kind === "none") {
    el.textContent = t("myc.discoverNone",
      "the endpoint answered, but listed no models");
  } else if (s.kind === "found") {
    el.textContent = t("myc.discoverFound",
      "{a} of {b} models listed — tick the ones to add")
      .replace("{a}", String(s.a)).replace("{b}", String(s.b));
  } else if (s.kind === "full") {
    el.textContent = t("myc.discoverFull",
      "only {n} added — the whitelist holds at most 32 entries")
      .replace("{n}", String(s.a));
  } else if (s.kind === "fail") {
    const reason = String(s.reason || "?");
    // model UX car: a 401 (or the slot-not-set refusal behind it) is not
    // troubleshooting material — say what to DO, in plain words.
    el.textContent = (s.needKey || reason.indexOf("401") >= 0)
      ? t("myc.discover401",
          "the endpoint needs an API key — save one above, or fill the probe field")
      : t("myc.discoverFail", "discovery failed — {reason}")
          .replace("{reason}", reason);
  } else if (s.kind === "filled") {
    el.textContent = t("myc.modelFilled",
      "kernel model set to {v} — change it above if you prefer")
      .replace("{v}", String(s.v || ""));
  } else if (s.kind === "missing") {
    el.textContent = t("myc.modelMissing",
      "kernel model {v} is not listed by the endpoint — the chat will fail; pick one from the list")
      .replace("{v}", String(s.v || ""));
  } else if (s.kind === "net") {
    el.textContent = t("myc.testNet", "request failed — ") + String(s.raw || "");
  } else {
    el.textContent = String(s.raw || "");   // a server detail: verbatim only
  }
}

function discPaintAdd() {
  const btn = document.getElementById("discAddBtn");
  if (!btn) return;
  const n = discState.ready ? discSelected().length : 0;
  btn.textContent = t("myc.discoverAdd", "ADD {n} SELECTED")
    .replace("{n}", String(n));
}

const DISC_PAGE = 10;                 // owner 2026-11-13: 10 models a page

/* Source label for one endpoint URL: host:port only (scheme and path drop
   out); the path is re-attached later only when two sources share a host. */
function epSrcLabel(u) {
  const s = String(u || "").trim().replace(/^[a-z][a-z0-9+.-]*:\/\//i, "");
  const slash = s.indexOf("/");
  return { host: (slash >= 0 ? s.slice(0, slash) : s) || "?",
           path: slash >= 0 ? s.slice(slash + 1).replace(/\/+$/, "") : "" };
}

/* One painter for the bar above the list: fold glyph, source filter chips
   (shown only when a run actually spanned more than one upstream) and the
   pager. Pure symbols and numbers — no new locale keys. */
function discPaintBar() {
  const out = document.getElementById("discOut");
  const tog = document.getElementById("discToggle");
  const srcBox = document.getElementById("discSrcs");
  const pager = document.getElementById("discPager");
  const has = discState.ready && discState.models.length > 0;
  if (tog) {
    tog.textContent = discState.collapsed ? "+" : "\u2212";
    // the glyph is the state; the name and `aria-expanded` say it too,
    // because a lone "−" is not a name (car Z-1)
    tog.setAttribute("aria-expanded", String(!discState.collapsed));
  }
  if (srcBox) {
    const multi = has && !discState.collapsed &&
                  (discState.srcs || []).length > 1;
    srcBox.hidden = !multi;
    srcBox.innerHTML = "";
    if (multi) {
      const mk = (key, label, count, bad, title) => {
        const b = document.createElement("button");
        b.type = "button";
        b.className = "disc-src" +
          (String(discState.filter) === String(key) ? " on" : "") +
          (bad ? " bad" : "");
        b.textContent = label + " (" + count + ")";
        if (title) b.title = title;
        if (bad) b.disabled = true;
        else b.addEventListener("click", () => {
          discState.filter = key;
          discState.page = 0;
          discPaintBar();
          discApplyView();
        });
        srcBox.appendChild(b);
      };
      mk("", t("set.grp.all", "All"), discState.models.length, false, "");
      (discState.srcs || []).forEach(s => {
        mk(s.label, s.label, s.count || 0, !s.ok, s.reason || "");
      });
    }
  }
  if (pager) {
    const match = discState.models.filter(m =>
      !discState.filter || m.src === discState.filter).length;
    const pages = Math.max(1, Math.ceil(match / DISC_PAGE));
    if (discState.page > pages - 1) discState.page = pages - 1;
    const show = has && !discState.collapsed && pages > 1;
    pager.hidden = !show;
    const no = document.getElementById("discPageNo");
    if (no) no.textContent = (discState.page + 1) + "/" + pages;
    const prev = document.getElementById("discPrev");
    const next = document.getElementById("discNext");
    if (prev) prev.disabled = discState.page <= 0;
    if (next) next.disabled = discState.page >= pages - 1;
  }
  if (out && has) out.hidden = discState.collapsed;
}

/* Visibility: every row STAYS in the DOM (the probes and select-all address
   them all); page and filter only toggle a class — folding or paging can
   never destroy a selection, and expanding needs no refresh. */
function discApplyView() {
  const out = document.getElementById("discOut");
  if (!out) return;
  const match = [];
  discState.models.forEach((m, i) => {
    if (!discState.filter || m.src === discState.filter) match.push(i);
  });
  const pages = Math.max(1, Math.ceil(match.length / DISC_PAGE));
  if (discState.page > pages - 1) discState.page = pages - 1;
  if (discState.page < 0) discState.page = 0;
  const onPage = {};
  match.slice(discState.page * DISC_PAGE,
              discState.page * DISC_PAGE + DISC_PAGE)
       .forEach(i => { onPage[i] = 1; });
  out.querySelectorAll(":scope > .disc-row").forEach((row, idx) => {
    row.classList.toggle("pg-off", !onPage[idx]);
  });
  out.hidden = !discState.ready || discState.models.length === 0 ||
               discState.collapsed;
  discPaintBar();
}

function discWireBar() {
  const bar = document.getElementById("discBar");
  if (!bar || bar.dataset.wired) return;
  bar.dataset.wired = "1";
  const tog = document.getElementById("discToggle");
  if (tog) tog.addEventListener("click", () => {
    discState.collapsed = !discState.collapsed;
    discApplyView();
  });
  const prev = document.getElementById("discPrev");
  if (prev) prev.addEventListener("click", () => {
    if (discState.page > 0) { discState.page--; discApplyView(); }
  });
  const next = document.getElementById("discNext");
  if (next) next.addEventListener("click", () => {
    discState.page++; discApplyView();
  });
}

function renderDiscResults() {
  const out = document.getElementById("discOut");
  const add = document.getElementById("discAddBtn");
  const bar = document.getElementById("discBar");
  if (!out) return;
  out.innerHTML = "";
  const has = discState.ready && discState.models.length > 0;
  out.hidden = !has;
  if (add) add.hidden = !has;
  if (bar) bar.hidden = !has;
  if (!has) { discPaintAdd(); return; }
  const all = document.createElement("label");
  all.className = "disc-all";
  const allBox = document.createElement("input");
  allBox.type = "checkbox";
  allBox.id = "discAll";
  allBox.addEventListener("change", () => {
    out.querySelectorAll("input.disc-chk").forEach(x => {
      const row = x.closest(".disc-row");
      const src = row ? String(row.dataset.src || "") : "";
      // select-all scopes to the ACTIVE source filter (the whole filtered
      // list, every page — the label promises "select all", not "this page")
      x.checked = allBox.checked &&
        (!discState.filter || src === discState.filter);
    });
    discPaintAdd();
  });
  const allText = document.createElement("span");
  allText.setAttribute("data-i18n", "myc.discoverAll");
  allText.textContent = t("myc.discoverAll", "select all");
  all.appendChild(allBox);
  all.appendChild(allText);
  out.appendChild(all);
  discState.models.forEach(m => {
    const row = document.createElement("label");
    row.className = "disc-row";
    row.dataset.src = m.src || "";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.className = "disc-chk";
    box.value = m.id;
    box.addEventListener("change", discPaintAdd);
    const text = document.createElement("span");
    text.textContent = m.id;
    row.appendChild(box);
    row.appendChild(text);
    if (m.src && (discState.srcs || []).length > 1) {
      const tag = document.createElement("span");
      tag.className = "disc-src-tag";
      tag.textContent = m.src;
      row.appendChild(tag);
    }
    out.appendChild(row);
  });
  discWireBar();
  discApplyView();
  discPaintAdd();
}

/* ADD writes only into #mycModels — and only up to the 32 entries the server
   grammar accepts. Anything that does not fit says so; nothing is dropped
   silently. model UX car: a successful ADD also re-checks the KERNEL model
   field — an untouched default (or an empty box) would 404 against a
   third-party endpoint, so it is filled from the picked list through the
   same one-writer input event; a model the operator set themselves is
   never moved. */
function discAdd() {
  const el = document.getElementById("mycModels");
  if (!el) return;
  const picked = discSelected();
  if (!picked.length) return;
  const have = modelIdList();
  const fresh = picked.filter(m => have.indexOf(m) < 0);
  const free = Math.max(0, DISCOVER_MAX - have.length);
  const add = fresh.slice(0, free);
  let filled = null;
  if (add.length) {
    el.value = have.concat(add).join(", ");
    el.dispatchEvent(new Event("input", { bubbles: true }));
    filled = modelFieldAutofill(add[0]) ? add[0] : null;
  }
  if (fresh.length > add.length) discMsg({ kind: "full", a: add.length });
  else if (filled) discMsg({ kind: "filled", v: filled });
}

/* model UX car: fill the Kernel model field ONLY when it is empty or still
   the shipped default that the fresh whitelist no longer offers (the
   "config did not succeed" 404). One `input` event — dirty tracking, the
   sticky bar and saveSettings() stay the single writer; this never touches
   the stored settings. Returns whether the field moved. */
function modelFieldAutofill(pickId) {
  const mEl = document.getElementById("mycModel");
  if (!mEl || !pickId) return false;
  const cur = String(mEl.value || "").trim();
  const white = modelIdList();
  const move = cur === "" ||
    (cur === DEFAULT_KERNEL_MODEL && white.indexOf(cur) < 0);
  if (!move) return false;
  mEl.value = pickId;
  mEl.dispatchEvent(new Event("input", { bubbles: true }));
  return true;
}

/* Manual add box (chips terminal state, round D car 2): same rules as
   discAdd — commas are accepted (a paste of the old format), duplicates
   drop silently, the 32-entry ceiling talks through the discovery status
   line instead of failing silently, and the box clears on submit either
   way. One write into #mycModels + one input event, like every other path. */
function modelAdd() {
  const box = document.getElementById("mycModelAdd");
  const el = document.getElementById("mycModels");
  if (!box || !el) return;
  const picked = String(box.value || "").split(",")
    .map(s => s.trim()).filter(Boolean);
  if (!picked.length) return;
  const have = modelIdList();
  const fresh = picked.filter(m => have.indexOf(m) < 0);
  const free = Math.max(0, DISCOVER_MAX - have.length);
  const add = fresh.slice(0, free);
  if (add.length) {
    el.value = have.concat(add).join(", ");
    el.dispatchEvent(new Event("input", { bubbles: true }));
  }
  box.value = "";
  if (fresh.length > add.length) discMsg({ kind: "full", a: add.length });
}

async function runDiscover() {
  const btn = document.getElementById("discBtn");
  const urlEl = document.getElementById("mycUrl");
  const keyEl = document.getElementById("discKey");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    discMsg({ kind: "raw",
      raw: t("cred.needToken", "access token required — set it in Access") });
    return;
  }
  if (btn) btn.disabled = true;
  discState = { models: [], total: 0, ready: false, srcs: [],
                filter: "", page: 0, collapsed: false };
  renderDiscResults();
  discMsg({ kind: "run" });
  try {
    const probeKey = ((keyEl && keyEl.value) || "").trim();
    // owner 2026-11-13: ONE run now reads EVERY configured upstream — the
    // primary endpoint plus each route row — and tags every model with the
    // source that listed it, so the same id from two routes is visibly two
    // entries. (The whitelist itself stays a flat id list; ADD de-dupes.)
    // An EMPTY probe field names the saved MODEL_API_KEY slot (as before);
    // a filled probe key stays inline and travels with the primary call only.
    const srcs = [];
    const primUrl = ((urlEl && urlEl.value) || "").trim();
    const primBody = { base_url: primUrl };
    if (probeKey) primBody.api_key = probeKey;
    else primBody.slot = "MODEL_API_KEY";
    srcs.push({ url: primUrl, body: primBody });
    (Array.isArray(epRows) ? epRows : []).forEach(r => {
      const u = String(r.url || "").trim();
      if (!u) return;
      const slot = (r.keys || []).find(s => epPresence[s]) || "";
      srcs.push({ url: u, body: slot ? { base_url: u, slot } : { base_url: u } });
    });
    // labels: host:port; a shared host gains its path, a residual clash an
    // index — every chip and row tag stays unique and honest
    const parts = srcs.map(s => epSrcLabel(s.url));
    const perHost = {};
    parts.forEach(p => { perHost[p.host] = (perHost[p.host] || 0) + 1; });
    srcs.forEach((s, i) => {
      s.label = perHost[parts[i].host] > 1 && parts[i].path
        ? parts[i].host + "/" + parts[i].path : parts[i].host;
    });
    const seen = {};
    srcs.forEach(s => {
      seen[s.label] = (seen[s.label] || 0) + 1;
      if (seen[s.label] > 1) s.label = s.label + "\u00b7" + seen[s.label];
    });
    const results = await Promise.all(srcs.map(async s => {
      try {
        const res = await fetch("/api/models/discover", {
          method: "POST",
          headers: { "Content-Type": "application/json",
                     "Authorization": "Bearer " + token },
          body: JSON.stringify(s.body)
        });
        let body = null;
        try { body = await res.json(); } catch (e) { body = null; }
        if (!res.ok) {
          const details = (body && Array.isArray(body.details)) ? body.details : [];
          // no key saved yet: the server's "slot not set" refusal is the same
          // call-to-action as a 401 — plain words, not grammar.
          if (res.status === 400 && details.length &&
              /slot .*not set/.test(String(details[0]))) {
            return { s, ok: false, needKey: true, reason: String(details[0]) };
          }
          return { s, ok: false, raw: res.status + " \u00b7 " +
            (details.length ? details[0]
              : ((body && body.error) || t("myc.testFail", "test failed"))) };
        }
        if (!body || body.ok !== true) {
          return { s, ok: false, reason: String((body && body.reason) || "?") };
        }
        const models = (Array.isArray(body.models) ? body.models : [])
          .map(m => (m && typeof m === "object") ? String(m.id || "") : "")
          .filter(Boolean);
        const total = Number.isFinite(Number(body.total))
          ? Number(body.total) : models.length;
        return { s, ok: true, models, total };
      } catch (e) {
        return { s, ok: false, net: true,
                 reason: String((e && e.message) || e).slice(0, 80) };
      }
    }));
    const good = results.filter(r => r.ok);
    if (!good.length) {
      // no source answered: paint the FIRST failure with the original
      // single-endpoint grammar (the one-endpoint case is byte-identical)
      const f = results[0] || {};
      if (f.needKey) discMsg({ kind: "fail", reason: f.reason, needKey: true });
      else if (f.raw != null) discMsg({ kind: "raw", raw: f.raw });
      else if (f.net) discMsg({ kind: "net", raw: f.reason });
      else discMsg({ kind: "fail", reason: f.reason });
      return;
    }
    const items = [];
    good.forEach(r => r.models.forEach(id =>
      items.push({ id: id, src: r.s.label })));
    const total = good.reduce((n, r) => n + r.total, 0);
    discState = {
      models: items, total: total, ready: true,
      srcs: results.map(r => ({
        label: r.s.label, ok: r.ok, count: r.ok ? r.models.length : 0,
        reason: r.ok ? "" : (r.reason || r.raw || "")
      })),
      filter: "", page: 0, collapsed: false
    };
    renderDiscResults();
    // a partially-failed run still shows what DID answer — the failed
    // sources stay visible as disabled chips carrying the server's reason
    discMsg(items.length
      ? { kind: "found", a: items.length, b: total }
      : { kind: "none" });
  } catch (e) {
    discMsg({ kind: "net", raw: String((e && e.message) || e).slice(0, 80) });
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* model UX car: did this payload move kernel model / base_url against the
   STORED settings? Both keys always join the payload, so a bare "payload
   has mycore" test would fire a directory read on every unrelated save. */
function payloadMycoreDiffers(payload, pre) {
  const cur = (payload && payload.mycore) || {};
  const norm = v => String(v == null ? "" : v).trim();
  return norm(cur.model) !== norm(pre.model) ||
         norm(cur.base_url) !== norm(pre.base_url);
}

/* model UX car: post-save read-only check. After a save that could move the
   mycore block, re-read the endpoint's directory (GET /models — zero
   tokens) and warn on the discovery status line when the configured kernel
   model is NOT in it: that is exactly the "config looked fine but chat
   404s" experience this car fixes.
   Contract: SILENT by design — it never paints the run state, never
   re-renders the result list and never raises the save bar; if a discovery
   the operator started is in flight or its results are on screen, their
   view wins and this returns without a word; a failed probe stays silent
   too (the operator has DISCOVER for diagnosis). The warning is cleared by
   the next run or by a model that IS listed. */
let modelVerifySeq = 0;
async function verifyKernelModel() {
  const btn = document.getElementById("discBtn");
  const urlEl = document.getElementById("mycUrl");
  const mEl = document.getElementById("mycModel");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token || !urlEl || !mEl) return;
  if (btn && btn.disabled) return;          // a discover run is in flight
  if (discState.ready) return;              // the operator's results are up
  const mine = String(mEl.value || "").trim();
  if (!mine) return;
  const seq = ++modelVerifySeq;
  try {
    const res = await fetch("/api/models/discover", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({
        base_url: String(urlEl.value || "").trim(),
        slot: "MODEL_API_KEY"
      })
    });
    const body = await res.json().catch(() => null);
    if (seq !== modelVerifySeq) return;      // a newer run owns the line
    if (!res.ok || !body || body.ok !== true) return;   // honest silence
    const ids = (Array.isArray(body.models) ? body.models : [])
      .map(m => (m && typeof m === "object") ? String(m.id || "") : "")
      .filter(Boolean);
    // the operator's view may have appeared while we were fetching
    if ((btn && btn.disabled) || discState.ready) return;
    if (!ids.length) return;
    if (ids.indexOf(mine) < 0) {
      discMsg({ kind: "missing", v: mine });
    } else if (discMsgState && discMsgState.kind === "missing") {
      discMsg(null);                          // stale warning: it is listed now
    }
  } catch (e) { /* silent by contract — DISCOVER is the diagnosis path */ }
}

/* model UX car: paste hygiene for the three Model-card inputs. The clipboard
   text is cleaned BEFORE it lands (single-line inputs already drop CR/LF;
   this also drops other control bytes and trims), then ONE input event
   fires so dirty tracking / the sticky bar see it exactly like typing. */
function cleanPaste(e) {
  const el = e.currentTarget;
  if (!el || !e.clipboardData) return;
  const raw = String(e.clipboardData.getData("text") || "");
  const clean = raw.replace(/[\u0000-\u001f\u007f]/g, "").trim();
  e.preventDefault();
  const v = String(el.value || "");
  const start = Number.isInteger(el.selectionStart) ? el.selectionStart : v.length;
  const end = Number.isInteger(el.selectionEnd) ? el.selectionEnd : start;
  el.value = v.slice(0, start) + clean + v.slice(end);
  const pos = start + clean.length;
  if (el.setSelectionRange) { try { el.setSelectionRange(pos, pos); } catch (err) {} }
  el.dispatchEvent(new Event("input", { bubbles: true }));
}

/* ---- v0.5.55 gateway car: structured endpoint manager ------------------
   Source of truth is GET /api/mycore/endpoints (the server resolves env >
   structured > one-line). The panel edits a LOCAL row list; nothing is
   written until the normal settings save runs, where the endpoints array
   joins the payload and the one-line field is sent empty (dual-track mutex —
   the server refuses both non-empty in one patch).
   Red lines kept: a key VALUE never enters the DOM (rows carry slot NAMES
   + presence booleans only; the pool editor writes through /api/secrets and
   clears its password input immediately); every fetch fails soft to an
   honest note, never to a fake row. */
let epData = null;        // last /api/mycore/endpoints payload
let epFailed = false;     // last load failed (the note must survive repaints)
let epRows = [];          // local editable rows (primary excluded)
let epPrim = null;        // primary row (read-only: edited in Kernel endpoint)
let epDirty = false;
// Car 4 (D6): the decision row edits independently of mycDirty/epDirty, so
// the settings payload ships `mycore.decision` only when the operator
// actually touched it (an untouched form never rewrites the document).
let decDirty = false;
let epPresence = {};      // slot -> bool (model-key slot catalog)
let epKeysOpen = false;

// P1-4: OPENAI_API_TOKEN is the console's INBOUND /v1 gate token — it is
// deliberately absent here: this list is the OUTBOUND key-slot picker, and
// every name in it can be resolved and sent to an external provider.
const EP_SLOT_OPTIONS = ["MODEL_API_KEY",
  "MODEL_UP_K1", "MODEL_UP_K2", "MODEL_UP_K3", "MODEL_UP_K4",
  "MODEL_UP_K5", "MODEL_UP_K6", "MODEL_UP_K7", "MODEL_UP_K8"];

async function loadEndpoints() {
  const list = document.getElementById("epList");
  if (!list) return;
  try {
    const doc = await fetch("/api/mycore/endpoints").then(r => r.json());
    if (!doc || typeof doc !== "object" || !Array.isArray(doc.endpoints))
      throw new Error("shape");
    epData = doc;
    epFailed = false;
    epPresence = (doc.key_presence && typeof doc.key_presence === "object")
      ? doc.key_presence : {};
    if (!epDirty) {                 // an in-progress edit is never clobbered
      epPrim = doc.endpoints.find(e => e && e.primary) || null;
      epRows = doc.endpoints.filter(e => e && !e.primary).map(e => ({
        url: String(e.url || ""),
        model: String(e.model || ""),
        keys: (Array.isArray(e.keys) ? e.keys : [])
          .map(k => String((k && k.slot) || "")).filter(Boolean),
        // v0.5.124: this endpoint's own caps — number when declared (0 is a
        // real value: "no cap here"), undefined when it inherits the globals.
        rpm: (typeof e.rpm === "number") ? e.rpm : undefined,
        tpm: (typeof e.tpm === "number") ? e.tpm : undefined,
      }));
      // Repaint ONLY with the clean data: while an edit is pending the rows
      // cannot change, and a repaint would detach the operator's focused
      // input mid-keystroke (and lose the fill under an E2E action) — the
      // documented in-flight-read race. The chip/decision/key-pool paints
      // below stay outside: they do not rebuild the row inputs.
      renderEndpoints();
    }
    paintDecisionStatus();
    if (epKeysOpen) renderKeyPool();
  } catch (e) {
    epData = null;
    epFailed = true;
    list.textContent = "";
    const note = document.createElement("div");
    note.className = "stat-note";
    note.textContent = t("myc.epUnavailable",
      "endpoint manager unavailable on this build");
    list.appendChild(note);
    const chip = document.getElementById("epSourceChip");
    if (chip) chip.hidden = true;
  }
}

function epSetMsg(text, isErr) {
  const msg = document.getElementById("epMsg");
  if (!msg) return;
  msg.className = isErr ? "save-state err" : "save-state";
  msg.textContent = text || "";
}

function renderEndpoints() {
  const list = document.getElementById("epList");
  const chip = document.getElementById("epSourceChip");
  if (!list) return;
  if (!epData) {                  // not loaded yet / load failed: no fake rows
    list.textContent = "";
    if (chip) chip.hidden = true;
    if (epFailed) {                // the honest failure note survives repaints
      const note = document.createElement("div");
      note.className = "stat-note";
      note.textContent = t("myc.epUnavailable",
        "endpoint manager unavailable on this build");
      list.appendChild(note);
    }
    return;
  }
  const src = epData.source || "none";
  if (chip) {
    const map = { env: ["envOverride", "ENV OVERRIDES", "env"],
                  invalid: ["invalid", "CONFIG INVALID", "invalid"],
                  endpoints: ["structured", "STRUCTURED", ""],
                  upstreams: ["oneLine", "ONE-LINE", ""] };
    const hit = map[src];
    chip.hidden = !hit;
    if (hit) {
      chip.textContent = t("myc.src." + hit[0], hit[1]);
      chip.className = "ep-src " + hit[2];
    }
  }
  if (src === "invalid" && epData && epData.note) {
    epSetMsg(String(epData.note).slice(0, 200), true);
  }
  list.textContent = "";
  const readonly = src === "env";
  const rowEl = (row, idx) => {
    const el = document.createElement("div");
    el.className = "ep-row";
    const line = document.createElement("div");
    line.className = "ep-line";
    const url = document.createElement("input");
    url.type = "text"; url.className = "ep-url";
    url.maxLength = 512; url.spellcheck = false;
    url.placeholder = "https://api.example/v1";
    url.value = row.url || "";
    url.disabled = readonly;
    url.addEventListener("input", () => { row.url = url.value; epDirty = true; epSetMsg(""); });
    const model = document.createElement("input");
    model.type = "text"; model.className = "ep-model";
    model.maxLength = 100; model.spellcheck = false;
    model.placeholder = t("myc.epModelPh", "model (empty = inherit)");
    model.value = row.model || "";
    model.disabled = readonly;
    model.addEventListener("input", () => { row.model = model.value; epDirty = true; epSetMsg(""); });
    const del = document.createElement("button");
    del.type = "button"; del.className = "btn ep-del";
    del.textContent = "✕";
    del.title = t("myc.epDel", "remove endpoint");
    del.disabled = readonly;
    del.addEventListener("click", () => {
      epRows.splice(idx, 1); epDirty = true; epSetMsg(""); renderEndpoints();
    });
    line.appendChild(url); line.appendChild(model); line.appendChild(del);
    el.appendChild(line);
    // keys: slot-name chips (presence dot from the catalog), click removes
    const keys = document.createElement("div");
    keys.className = "ep-keys";
    (row.keys || []).forEach((slot, ki) => {
      const c = document.createElement("button");
      c.type = "button";
      c.className = "ep-key" + (epPresence[slot] ? " set" : "");
      const dot = document.createElement("span");
      dot.className = "dot";
      c.appendChild(dot);
      c.appendChild(document.createTextNode(slot));
      c.title = t("myc.epKeyHint",
        "click to remove this key slot from the endpoint");
      if (!readonly) c.addEventListener("click", () => {
        row.keys.splice(ki, 1); epDirty = true; epSetMsg(""); renderEndpoints();
      });
      else c.disabled = true;
      keys.appendChild(c);
    });
    if (!readonly) {
      const add = document.createElement("select");
      add.className = "ep-key add-select";
      const opt0 = document.createElement("option");
      opt0.value = "";
      opt0.textContent = t("myc.epAddKey", "+ key slot…");
      add.appendChild(opt0);
      EP_SLOT_OPTIONS.filter(s => !(row.keys || []).includes(s)).forEach(s => {
        const o = document.createElement("option");
        o.value = s; o.textContent = s + (epPresence[s] ? " ●" : "");
        add.appendChild(o);
      });
      add.addEventListener("change", () => {
        if (!add.value) return;
        row.keys = (row.keys || []).concat([add.value]);
        epDirty = true; epSetMsg(""); renderEndpoints();
      });
      keys.appendChild(add);
    }
    const test = document.createElement("button");
    test.type = "button"; test.className = "btn ep-test";
    test.textContent = t("myc.epTest", "TEST");
    test.addEventListener("click", () => epTestRow(row, test));
    keys.appendChild(test);
    // console fix car (owner 2026-11-05): every ROUTE row can discover its
    // own model directory (the primary row's discover IS the #discPanel
    // above — its model field lives in the Kernel model input, not here).
    if (idx >= 0) {
      const disc = document.createElement("button");
      disc.type = "button"; disc.className = "btn ep-test ep-disc";
      disc.textContent = t("myc.discover", "DISCOVER MODELS");
      disc.addEventListener("click", () => epDiscRow(row, disc));
      keys.appendChild(disc);
    }
    el.appendChild(keys);
    // v0.5.124: per-endpoint rate caps. Empty = inherit the global knobs
    // (the pair above), 0 = no cap for THIS endpoint. Numbers only, no new
    // network call: the values ride the normal settings save.
    const caps = document.createElement("div");
    caps.className = "ep-caps";
    const capLabel = document.createElement("span");
    capLabel.className = "ep-caps-label";
    capLabel.textContent = t("myc.epCapsLabel", "rate caps");
    capLabel.title = t("myc.epCapsHint",
      "This endpoint's own sliding-window caps. Empty = inherit the global caps above; 0 = no cap for this endpoint.");
    caps.appendChild(capLabel);
    [["rpm", 1000, "myc.epRpmPh", "req/min"],
     ["tpm", 10000000, "myc.epTpmPh", "tok/min"]].forEach(([field, ceiling, key, fb]) => {
      const inp = document.createElement("input");
      inp.type = "number"; inp.min = "0"; inp.max = String(ceiling); inp.step = "1";
      inp.className = "ep-cap ep-cap-" + field;
      inp.inputMode = "numeric";
      inp.placeholder = t(key, fb);
      inp.setAttribute("aria-label", field === "rpm"
        ? "requests per minute for this endpoint"
        : "tokens per minute for this endpoint");
      inp.title = t("myc.epCapsHint",
        "This endpoint's own sliding-window caps. Empty = inherit the global caps above; 0 = no cap for this endpoint.");
      inp.value = (typeof row[field] === "number") ? String(row[field]) : "";
      inp.disabled = readonly;
      inp.addEventListener("input", () => {
        const raw = String(inp.value || "").trim();
        if (!raw) { delete row[field]; }
        else {
          const n = parseInt(raw, 10);
          if (!Number.isFinite(n)) { delete row[field]; }
          else row[field] = Math.min(ceiling, Math.max(0, n));
        }
        epDirty = true; epSetMsg("");
      });
      caps.appendChild(inp);
    });
    el.appendChild(caps);
    const res = document.createElement("div");
    res.className = "ep-result"; res.hidden = true;
    el.appendChild(res);
    return el;
  };
  if (epPrim) {
    const p = rowEl({ url: epPrim.url, model: epPrim.model,
                      keys: (epPrim.keys || []).map(k => k.slot).filter(Boolean) }, -1);
    const badge = document.createElement("span");
    badge.className = "ep-badge";
    badge.textContent = t("myc.tierPrimary", "PRIMARY");
    const line0 = p.querySelector(".ep-line");
    if (line0) line0.insertBefore(badge, line0.firstChild);
    // the primary row is display-only: its endpoint/model live in the
    // Kernel endpoint / Kernel model fields above; the test button stays.
    p.querySelectorAll("input").forEach(i => { i.disabled = true; });
    const del0 = p.querySelector(".ep-del");
    if (del0) del0.hidden = true;
    const sel0 = p.querySelector(".ep-key.add-select");
    if (sel0) sel0.remove();
    p.querySelectorAll(".ep-key").forEach(c => { c.disabled = true; });
    list.appendChild(p);
  }
  epRows.forEach((row, i) => list.appendChild(rowEl(row, i)));
  if (!epPrim && !epRows.length) {
    const note = document.createElement("div");
    note.className = "stat-note";
    note.textContent = t("myc.epEmpty",
      "primary endpoint only — add model source routes below");
    list.appendChild(note);
  }
}

async function epTestRow(row, btn) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const el = btn.closest(".ep-row");
  const res = el ? el.querySelector(".ep-result") : null;
  const show = (ok, text) => {
    if (!res) return;
    res.hidden = false;
    res.className = "ep-result " + (ok ? "ok" : "bad");
    res.textContent = (ok ? "✓ " : "✗ ") + text;
  };
  if (!token) return show(false, t("cred.needToken", "access token required — set it in Access"));
  const url = String(row.url || "").trim();
  if (!url) return show(false, t("myc.epNoUrl", "endpoint url required"));
  const slot = (row.keys || []).find(s => epPresence[s]) || "";
  btn.disabled = true;
  try {
    const r = await fetch("/api/mycore/upstreams/test", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(slot ? { url, slot } : { url }) });
    let body = null;
    try { body = await r.json(); } catch (e) { body = null; }
    if (!r.ok) {
      const det = (body && Array.isArray(body.details)) ? body.details : [];
      return show(false, r.status + " · " +
        (det[0] || (body && body.error) || t("myc.testFail", "test failed")));
    }
    const row0 = (Array.isArray(body) && body[0]) ? body[0] : {};
    if (row0.ok) {
      const ms = Number.isFinite(Number(row0.latency_ms))
        ? Math.round(Number(row0.latency_ms)) + "ms" : "—";
      return show(true, String(row0.name || url) + " · " + ms +
        (slot ? " · " + slot : ""));
    }
    return show(false, String(row0.error_class || "failed") +
      (slot ? " · " + slot : ""));
  } catch (e) {
    return show(false, t("myc.testNet", "request failed — ") +
      String((e && e.message) || e).slice(0, 60));
  } finally {
    btn.disabled = false;
  }
}

/* console fix car (owner 2026-11-05): per-route model discovery — one
   read-only GET of THIS row's model directory (the same D1 endpoint the
   #discPanel uses, with the row's first SET key slot so an authenticated
   route discovers too). The result renders into the row's existing
   .ep-result as a <select>: picking an option writes the row's model by
   dispatching a REAL input event on the model field, so the row listener,
   the sticky save bar and mycoreExtraPayload() all see it exactly like a
   typed edit — nothing lands until SAVE. The primary row has no button
   (its discover is the #discPanel above). */
async function epDiscRow(row, btn) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const el = btn.closest(".ep-row");
  const res = el ? el.querySelector(".ep-result") : null;
  const show = (ok, text) => {
    if (!res) return;
    res.hidden = false;
    res.className = "ep-result " + (ok ? "ok" : "bad");
    res.textContent = (ok ? "✓ " : "✗ ") + text;
  };
  if (!token) return show(false, t("cred.needToken", "access token required — set it in Access"));
  const url = String(row.url || "").trim();
  if (!url) return show(false, t("myc.epNoUrl", "endpoint url required"));
  const slot = (row.keys || []).find(s => epPresence[s]) || "";
  const modelInput = el.querySelector(".ep-model");
  const readonly = !!(modelInput && modelInput.disabled);
  btn.disabled = true;
  if (res) {
    res.hidden = false;
    res.className = "ep-result";
    res.textContent = t("myc.discoverRun", "reading the model directory…");
  }
  try {
    const r = await fetch("/api/models/discover", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(slot ? { base_url: url, slot } : { base_url: url })
    });
    let body = null;
    try { body = await r.json(); } catch (e) { body = null; }
    if (!r.ok) {
      const det = (body && Array.isArray(body.details)) ? body.details : [];
      return show(false, r.status + " · " +
        (det[0] || (body && body.error) || t("myc.testFail", "test failed")));
    }
    if (!body || body.ok !== true) {
      return show(false, t("myc.discoverFail", "discovery failed — {reason}")
        .replace("{reason}", String((body && body.reason) || "?")));
    }
    const models = (Array.isArray(body.models) ? body.models : [])
      .map(m => (m && typeof m === "object") ? String(m.id || "") : "")
      .filter(Boolean);
    if (!models.length) {
      return show(false, t("myc.discoverNone", "the endpoint answered, but listed no models"));
    }
    if (!res) return;
    // success: the select IS the result (no new locale keys — the
    // placeholder reuses myc.epModelPh, whose meaning fits exactly)
    res.hidden = false;
    res.className = "ep-result ok";
    res.textContent = "";
    const sel = document.createElement("select");
    sel.className = "ep-disc-sel";
    const ph = document.createElement("option");
    ph.value = "";
    ph.textContent = t("myc.epModelPh", "model (empty = inherit)");
    sel.appendChild(ph);
    models.forEach(id => {
      const o = document.createElement("option");
      o.value = id;
      o.textContent = id;
      sel.appendChild(o);
    });
    if (row.model && models.indexOf(row.model) >= 0) sel.value = row.model;
    if (readonly) sel.disabled = true;   // env-sourced rows never gain a write
    sel.addEventListener("change", () => {
      if (!modelInput) return;
      modelInput.value = sel.value;
      // a REAL input event: the row listener sets row.model + epDirty, the
      // delegated saveBarDirty lights the sticky bar, the payload ships it
      modelInput.dispatchEvent(new Event("input", { bubbles: true }));
    });
    res.appendChild(sel);
    // owner 2026-11-13 (same rule as the #discPanel list): the discovered
    // set must be foldable — a × puts the row back to its plain state
    // without a browser refresh.
    const clear = document.createElement("button");
    clear.type = "button";
    clear.className = "ep-disc-x";
    clear.textContent = "\u00d7";
    clear.addEventListener("click", () => {
      res.hidden = true;
      res.textContent = "";
      res.className = "ep-result";
    });
    res.appendChild(clear);
  } catch (e) {
    show(false, t("myc.testNet", "request failed — ") +
      String((e && e.message) || e).slice(0, 60));
  } finally {
    btn.disabled = false;
  }
}

function renderKeyPool() {
  const pool = document.getElementById("epKeyPool");
  if (!pool) return;
  pool.textContent = "";
  if (!epKeysOpen) { pool.hidden = true; return; }
  pool.hidden = false;
  const hint = document.createElement("div");
  hint.className = "stat-note";
  hint.style.flexBasis = "100%";
  hint.textContent = t("myc.poolHint",
    "model key slots — presence only; a value is written once and never shown again");
  pool.appendChild(hint);
  EP_SLOT_OPTIONS.forEach(slot => {
    const wrap = document.createElement("span");
    wrap.className = "ep-key" + (epPresence[slot] ? " set" : "");
    wrap.style.cursor = "default";
    const dot = document.createElement("span");
    dot.className = "dot";
    wrap.appendChild(dot);
    wrap.appendChild(document.createTextNode(slot));
    const inp = document.createElement("input");
    inp.type = "password"; inp.autocomplete = "new-password";
    inp.placeholder = epPresence[slot] ? "•••• (set)" : "";
    inp.style.width = "110px"; inp.style.fontSize = "11px";
    inp.setAttribute("aria-label", slot + " value");
    const set = document.createElement("button");
    set.type = "button"; set.className = "btn";
    set.textContent = t("myc.poolSet", "SET");
    set.addEventListener("click", async () => {
      const token = localStorage.getItem(TOKEN_KEY) || "";
      if (!token) return epSetMsg(t("cred.needToken", "access token required — set it in Access"), true);
      const val = inp.value;
      inp.value = "";                       // value leaves the input at once
      try {
        const r = await fetch("/api/secrets", {
          method: "POST",
          headers: { "Content-Type": "application/json",
                     "Authorization": "Bearer " + token },
          body: JSON.stringify({ name: slot, value: val }) });
        const body = await r.json().catch(() => null);
        if (!r.ok) {
          const det = (body && Array.isArray(body.details)) ? body.details : [];
          return epSetMsg(slot + ": " + (det[0] || (body && body.error) || "error"), true);
        }
        epPresence[slot] = Boolean(val);
        epSetMsg(slot + (val ? " set ✓" : " cleared ✓"));
        renderKeyPool(); renderEndpoints();
      } catch (e) {
        epSetMsg(String(e).slice(0, 80), true);
      }
    });
    wrap.appendChild(inp); wrap.appendChild(set);
    pool.appendChild(wrap);
  });
}

function epToggleKeys() {
  epKeysOpen = !epKeysOpen;
  renderKeyPool();
  if (epKeysOpen) {
    const pool = document.getElementById("epKeyPool");
    const first = pool && pool.querySelector("input");
    if (first) first.focus();
  }
}

/* ---- self-metered usage block (Overview, /api/usage/self) -------------- */
let selfData = null;      // last payload — repainted on language switch
let selfRange = null;     // C2 B-1: {from,to} UTC days; null = default 7d
const selfIso = d => d.toISOString().slice(0, 10);   // the meter's UTC day

async function refreshSelf() {
  try {
    let url = "/api/usage/self";
    if (selfRange && selfRange.from && selfRange.to) {
      url += "?from=" + encodeURIComponent(selfRange.from) +
             "&to=" + encodeURIComponent(selfRange.to);
    }
    const res = await fetch(url);
    const doc = await res.json().catch(() => null);
    // a refused range arrives as {ok:false,error} (HTTP 400) and is KEPT:
    // renderSelf says why the window did not load instead of a silent blank
    selfData = (doc && typeof doc === "object") ? doc : null;
    renderSelf(selfData);
  } catch (e) { selfData = null; renderSelf(null); }
}

function renderSelf(doc) {
  const head = document.getElementById("selfHead");
  const grid = document.getElementById("selfStats");
  const note = document.getElementById("selfNote");
  const row = document.getElementById("selfRange");
  const bud = document.getElementById("selfBudget");
  if (!head || !grid || !note) return;
  const range = (doc && doc.range && typeof doc.range === "object")
    ? doc.range : null;
  // a refused range still counts as "the custom window" for the labels
  const ranged = Boolean((range && range.from) || selfRange);
  if (!doc || (doc.available !== true && doc.ok !== false)) {
    head.hidden = true; grid.hidden = true; note.hidden = true;
    if (row) row.hidden = true;
    if (bud) { bud.hidden = true; bud.innerHTML = ""; }
    return;                     // inactive meter = silent absence (honest)
  }
  head.hidden = false; grid.hidden = false; note.hidden = false;
  if (row) row.hidden = false;
  // the title must never claim a window the data does not cover
  const hspan = head.querySelector("[data-i18n]");
  if (hspan) {
    const hk = ranged ? "usage.selfHeadRange" : "usage.selfHead";
    hspan.dataset.i18n = hk;
    hspan.textContent = t(hk, ranged ? "SELF-METERED (CUSTOM RANGE)"
                                     : "SELF-METERED (7 DAYS)");
  }
  if (doc.ok === false) {        // a refused range: the reason, no numbers
    grid.hidden = true;
    note.textContent = String(doc.error || "invalid range");
    renderSelfBudget();
    return;
  }
  grid.hidden = false;
  const d = (doc.display && typeof doc.display === "object") ? doc.display : null;
  const rate = d && Number(d.rate_cny_per_unit) > 0 ? Number(d.rate_cny_per_unit) : 0;
  /* relayout P3 (audit item 7): every KPI carries context. The self meter
     ships a real 7-day series (by_day), so its tiles earn a sparkline — a
     pure SVG shape with no words, hence no locale key (owner direction
     2026-11-09: sparkline + dedupe, zero new keys). Cost and month totals
     have no series and stay bare rather than borrowing another metric's
     shape — an honest absence beats a misleading line. */
  const dayKeys = (doc.by_day && typeof doc.by_day === "object")
    ? Object.keys(doc.by_day).sort() : [];
  const spark = (field) => {
    if (dayKeys.length < 2) return "";
    const vals = dayKeys.map(k => Number((doc.by_day[k] || {})[field]) || 0);
    const w = 60, h = 15;
    const max = Math.max.apply(null, vals), min = Math.min.apply(null, vals);
    const span = (max - min) || 1;
    const pts = vals.map((v, i) => {
      const x = (i / (vals.length - 1)) * (w - 2) + 1;
      const y = h - 1.5 - ((v - min) / span) * (h - 3);
      return x.toFixed(1) + "," + y.toFixed(1);
    }).join(" ");
    return `<svg class="spark" viewBox="0 0 ${w} ${h}" width="${w}" height="${h}" ` +
      `aria-hidden="true" focusable="false"><polyline points="${pts}" fill="none" ` +
      `stroke="currentColor" stroke-width="1.5" stroke-linecap="round" ` +
      `stroke-linejoin="round"/></svg>`;
  };
  const chip = (k, label, v, sp) => `<div><div class="k">${escapeHtml(t(k, label))}</div>` +
    `<div class="v">${escapeHtml(v)}</div>` + (sp || "") + `</div>`;
  const num = n => Number(n || 0).toLocaleString("en-US");
  /* G4 (prompt-cache lifecycle): the provider's OWN cache accounting, shown
     exactly as it was reported. null = the gateway said nothing about cache
     reads, so both tiles render an em dash and the note says why — silence is
     never painted over with a measured 0 (the API keeps it null for the same
     reason). A reported 0 IS a fact and renders as 0. */
  const cacheSeen = doc.cached_tokens !== null && doc.cached_tokens !== undefined;
  const hitSeen = doc.cached_ratio !== null && doc.cached_ratio !== undefined;
  const cacheTxt = cacheSeen ? num(doc.cached_tokens) : "—";
  const hitTxt = hitSeen ? (Number(doc.cached_ratio) * 100).toFixed(1) + "%" : "—";
  const fmtCost = (cnyVal) => {
    if (cnyVal == null) return "—";
    const cny = Number(cnyVal);
    if (d && d.currency !== "CNY" && rate > 0) {
      const v = cny / rate;
      return d.currency + " " + (v >= 100 ? Math.round(v).toLocaleString()
        : v >= 1 ? v.toFixed(1) : v.toFixed(2));
    }
    if (!d || !rate) return "?";
    return d.currency + " " +
      (cny >= 100 ? Math.round(cny).toLocaleString()
        : cny >= 1 ? cny.toFixed(1) : cny.toFixed(2));
  };
  let costTxt = "—";
  const pricing = (doc.pricing && typeof doc.pricing === "object") ? doc.pricing : {};
  if (pricing.configured && pricing.total_cny != null) costTxt = fmtCost(pricing.total_cny);
  // car B (mass-market 5.3): the cost-transparency pair — THIS month from
  // the same local meter; an unpriced table keeps the honest dash.
  const m = (doc.month && typeof doc.month === "object") ? doc.month : null;
  // window-scoped labels: over a custom range a "7D" title would be a lie
  const reqK = ranged ? "usage.selfReqRange" : "usage.selfReq";
  const costK = ranged ? "usage.selfCostRange" : "usage.selfCost";
  grid.innerHTML =
    chip(reqK, ranged ? "REQUESTS" : "REQUESTS 7D", num(doc.requests), spark("requests")) +
    chip("usage.selfOk", "OK", num(doc.ok), spark("ok")) +
    chip("usage.selfFail", "FAIL", num(doc.fail), spark("fail")) +
    chip("usage.selfIn", "IN TOKENS", num(doc.in_tokens), spark("in_tokens")) +
    chip("usage.selfOut", "OUT TOKENS", num(doc.out_tokens), spark("out_tokens")) +
    chip("usage.selfCache", "CACHE READ", cacheTxt) +
    chip("usage.selfCacheHit", "CACHE HIT", hitTxt) +
    chip(costK, ranged ? "COST" : "COST 7D", costTxt) +
    (m ? chip("usage.selfMonthReq", "REQUESTS THIS MONTH", num(m.requests)) : "") +
    (m ? chip("usage.selfMonthCost", "COST THIS MONTH",
       fmtCost(m.total_cny)) : "");
  const bits = [];
  if (d && !rate) bits.push(t("usage.fxOff", "rate unavailable — cost unknown"));
  // the server groups the unpriced list under `pricing` (D2 contract);
  // reading a top-level `doc.unpriced` made this note dead code (car B fix)
  const unpriced = Array.isArray(pricing.unpriced) ? pricing.unpriced : [];
  if (unpriced.length && pricing.total_cny == null) {
    bits.push(t("usage.selfNoPrice",
      "no price configured for {m} — cost stays unknown")
      .replace("{m}", unpriced.slice(0, 4).join(", ")));
  }
  if (Number(doc.no_usage) > 0) {
    bits.push(t("usage.selfNoUsage",
      "{n} calls reported no token usage (provider silence — not counted as 0)"
      ).replace("{n}", String(doc.no_usage)));
  }
  // G4: calls happened but no cache count came back — say so instead of
  // leaving an unexplained dash (an empty window explains itself above).
  if (!cacheSeen && Number(doc.requests) > 0) {
    bits.push(t("usage.selfCacheNone",
      "provider reports no prompt-cache counts — cache read unknown"));
  }
  if (doc.truncated) bits.push(t("usage.selfTrunc", "older rows truncated"));
  // C2 B-1: say the window was trimmed (never pretend the ask was honoured),
  // and name an empty window instead of showing unexplained zeros
  if (ranged && range && range.clamped) {
    const n = Array.isArray(doc.window_days) ? doc.window_days.length : 0;
    bits.push(t("usage.rangeClamped",
      "range trimmed to the last {n} days (retention window)")
      .replace("{n}", String(n)));
  }
  if (ranged && Number(doc.requests) === 0) {
    bits.push(t("usage.selfEmpty", "no usage recorded in this window"));
  }
  note.textContent = bits.join(" · ");
  renderSelfBudget();
}

/* ---- C2 B-1: window controls + JSON export + daily budget rings --------
   The range row drives refreshSelf(); both day inputs must be filled before
   a window travels (one filled = wait, never a half-sent 400). The 7 DAYS
   chip returns to the default face so the title can keep saying "7 DAYS".
   Export writes EXACTLY what is on screen — the fetched window, no second
   read — as a local Blob download (no endpoint, no upload, no server file). */
function selfApplyInputs() {
  const a = (document.getElementById("selfFrom") || {}).value || "";
  const b = (document.getElementById("selfTo") || {}).value || "";
  if (a && b) {
    if (selfRange && selfRange.from === a && selfRange.to === b) return;
    selfRange = { from: a, to: b };
  } else if (!a && !b) {
    selfRange = null;            // cleared inputs = the default 7-day face
  } else {
    return;                      // half a window: wait for the other input
  }
  refreshSelf();
}

function selfQuick(days) {       // days: 7 | 30 | "mtd" (all UTC, meter rule)
  const end = new Date();
  const start = days === "mtd"
    ? new Date(Date.UTC(end.getUTCFullYear(), end.getUTCMonth(), 1))
    : new Date(end.getTime() - (days - 1) * 86400000);
  const from = selfIso(start), to = selfIso(end);
  document.getElementById("selfFrom").value = from;
  document.getElementById("selfTo").value = to;
  if (days === 7) {
    selfRange = null;            // the default window IS the last 7 days
    refreshSelf();
    return;
  }
  selfRange = { from: from, to: to };
  refreshSelf();
}

function exportSelfJson() {
  if (!selfData || selfData.ok === false) return;   // nothing real to export
  const r = (selfData.range && selfData.range.from) ? selfData.range : null;
  const stamp = r ? r.from + "_" + r.to
    : "last" + ((selfData.window_days || []).length || 7) + "d";
  const payload = {
    exported_at: new Date().toISOString(),
    source: "aidog self-metered usage (local log)",
    window: r || { days: selfData.window_days || [] },
    usage: selfData,
  };
  const blob = new Blob([JSON.stringify(payload, null, 2)],
                        { type: "application/json" });
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = "aidog-usage-" + stamp + ".json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 4000);
}

/* The daily budget rings: guardrails numbers straight from /api/control
   (renderControl owns that payload and repaints us on every read). A cap of
   0 is OFF -> no ring at all: an honest absence beats a decorative 0/0.
   An unknown state draws the TRACK only — no arc is invented for a number
   nobody could measure. Labels reuse the pack's own guardrail strings. */
function renderSelfBudget() {
  const box = document.getElementById("selfBudget");
  if (!box) return;
  const b = (controlData && controlData.budget
             && typeof controlData.budget === "object") ? controlData.budget : null;
  const lim = (b && b.limits && typeof b.limits === "object") ? b.limits : {};
  const items = [];
  const ring = (money, st, used, limit, key, fb, serverPct) => {
    const cap = Number(limit);
    if (!Number.isFinite(cap) || cap <= 0) return;   // 0 = off: no ring
    const label = t(key, fb);
    const state = t(st === "over" ? "gr.over" : st === "near" ? "gr.near"
      : st === "unknown" ? "gr.unknown" : st === "off" ? "gr.off" : "gr.ok",
      st === "over" ? "OVER" : st === "near" ? "NEAR" : st === "unknown"
        ? "UNKNOWN" : st === "off" ? "OFF" : "OK");
    const num = v => money ? "USD " + Number(v || 0).toFixed(2)
                           : Number(v || 0).toLocaleString("en-US");
    const has = used != null && Number.isFinite(Number(used));
    // Car OPS-2: a 70%-spent budget is NEAR, and the number the server
    // measured is printed beside it — the ring never does its own rounding,
    // so the sentence and the arc cannot disagree. No percent when there is
    // nothing to divide (an unmeasured spend is not 0%).
    const shownPct = Number.isFinite(Number(serverPct)) ? Number(serverPct)
      : (has ? Math.round(Number(used) * 100 / cap) : null);
    const val = has ? `${state} ${num(used)} / ${num(cap)}`
                       + (shownPct == null ? "" : ` (${shownPct}%)`)
                    : `${state} / ${num(cap)}`;
    const pct = has ? Math.max(0, Math.min(1, Number(used) / cap)) : null;
    const C = 2 * Math.PI * 16;
    const color = st === "over" ? "var(--urgent, #c0392b)"
      : st === "near" ? "var(--amber, #a05a04)"
      : st === "unknown" ? "var(--muted, #8a97a5)" : "var(--blue, #2892ff)";
    const dash = pct === null ? `0 ${C.toFixed(2)}`
                              : `${(pct * C).toFixed(2)} ${C.toFixed(2)}`;
    items.push(
      `<div class="bud-item" title="${escapeHtml(label + (st === "near" ? " — " + t("gr.nearHint", "70% spent — still allowed; the limit refuses a turn at 100% (reset 00:00 UTC).") : ""))}">` +
      `<svg viewBox="0 0 42 42" width="40" height="40" aria-hidden="true" ` +
      `focusable="false"><circle class="bud-track" cx="21" cy="21" r="16"></circle>` +
      `<circle class="bud-fill" cx="21" cy="21" r="16" stroke="${color}" ` +
      `stroke-dasharray="${dash}" transform="rotate(-90 21 21)"></circle></svg>` +
      `<div class="bud-txt"><div class="k">${escapeHtml(label)}</div>` +
      `<div class="v">${escapeHtml(val)}</div></div></div>`);
  };
  const usd = (b && b.usd && typeof b.usd === "object") ? b.usd : {};
  const tok = (b && b.tokens && typeof b.tokens === "object") ? b.tokens : {};
  ring(true, usd.state || "off", usd.used,
       lim.usd_day != null ? lim.usd_day : usd.limit,
       "gr.usdDay", "SPEND PER DAY (USD)", usd.pct);
  ring(false, tok.state || "off", tok.used,
       lim.token_day != null ? lim.token_day : tok.limit,
       "gr.tokenDay", "Tokens per day", tok.pct);
  if (!items.length) { box.hidden = true; box.innerHTML = ""; return; }
  box.innerHTML = items.join("");
  box.hidden = false;
}

function wireSelfRange() {
  const from = document.getElementById("selfFrom");
  const to = document.getElementById("selfTo");
  if (from) from.addEventListener("change", selfApplyInputs);
  if (to) to.addEventListener("change", selfApplyInputs);
  const bind = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", fn);
  };
  bind("selfQ7", () => selfQuick(7));
  bind("selfQ30", () => selfQuick(30));
  bind("selfQm", () => selfQuick("mtd"));
  bind("selfExport", exportSelfJson);
}

/* Independent of status polling (which has unrelated connectivity probes)
   and endpoint editor inputs (which can contain unsaved changes). */
let endpointCooldownData = null;
let endpointCooldownLoading = false;

async function refreshEndpointCooldown() {
  if (endpointCooldownLoading) return;
  const btn = document.getElementById("endpointCooldownRefresh");
  endpointCooldownLoading = true;
  endpointCooldownData = null;
  if (btn) btn.disabled = true;
  renderEndpointCooldown();
  try {
    const res = await fetch("/api/mycore/endpoints?view=cooldown");
    if (res.ok) endpointCooldownData = await res.json();
  } catch (e) { /* unavailable, not an empty or healthy chain */ }
  finally {
    endpointCooldownLoading = false;
    if (btn) btn.disabled = false;
    renderEndpointCooldown();
  }
}

function renderEndpointCooldown() {
  const box = document.getElementById("modeltierBox");
  if (!box || !document.getElementById("endpointCooldown")?.open) return;
  const doc = endpointCooldownData;
  if (endpointCooldownLoading) {
    box.textContent = t("myc.cooldownLoading", "Reading cooldown snapshot…");
    return;
  }
  if (doc?.available !== true || doc.scope !== "console-process" ||
      !Array.isArray(doc.endpoints) || !doc.endpoints.length) {
    box.textContent = t("myc.cooldownUnavailable", "Cooldown snapshot unavailable.");
    return;
  }
  box.textContent = "";
  for (const endpoint of doc.endpoints) {
    if (!Number.isInteger(endpoint?.index) || !Array.isArray(endpoint.slots)) continue;
    const head = document.createElement("div");
    head.className = "mt-head";
    head.textContent = endpoint.index === 1 ? t("myc.tierPrimary", "PRIMARY") :
      t("myc.cooldownRoute", "Upstream {n}").replace("{n}", String(endpoint.index - 1));
    box.appendChild(head);
    for (const slot of endpoint.slots) {
      if (!Number.isInteger(slot?.index)) continue;
      const el = document.createElement("div");
      el.className = "mt-row";
      const name = document.createElement("span");
      name.className = "mt-name";
      name.textContent = EP_SLOT_OPTIONS.includes(slot.label) ? slot.label :
        t("myc.cooldownSlot", "Slot {n}").replace("{n}", String(slot.index));
      const state = document.createElement("span");
      state.className = "mt-state unknown";
      if (slot.state === "cooling") {
        state.className = "mt-state bad";
        state.textContent = Number.isFinite(slot.remaining_s) && slot.remaining_s > 0
          ? t("myc.tierCool", "cooling {s}s").replace("{s}", String(Math.ceil(slot.remaining_s)))
          : t("myc.tierCoolNow", "cooling");
      } else if (slot.state === "not-cooling") {
        state.textContent = t("myc.cooldownClear", "not cooling");
      } else {
        state.textContent = t("myc.tierUnk", "not observed yet");
      }
      el.append(name, state);
      box.appendChild(el);
    }
  }
}

const endpointCooldownDetails = document.getElementById("endpointCooldown");
endpointCooldownDetails?.addEventListener("toggle", () => {
  if (endpointCooldownDetails.open) refreshEndpointCooldown();
});
document.getElementById("endpointCooldownRefresh")?.addEventListener("click", refreshEndpointCooldown);

function renderUsage() {
  if (!usageData) return;
  document.getElementById("usageLive").hidden = !usageData.available;
  const today = usageData.today, ref = usageData.reference;
  const price = usageData.pricing || {};
  const d = dispInfo();
  const unitEl = document.getElementById("costUnit");
  const setUnit = () => {
    unitEl.textContent = t("usage.unitCny", "COST TODAY");
  };
  /* relayout P3 (audit item 7 — "same value twice with no context"): a KPI
     tile may carry a THIRD line, its context. Here the context is a number
     or an SVG shape, never a sentence, so it needs no locale key (owner
     direction 2026-11-09: sparkline + dedupe, zero new keys). */
  const st = (k, v, c) => `<div><div class="k">${escapeHtml(t(k[0], k[1]))}</div>` +
    `<div class="v">${escapeHtml(v)}</div>` +
    (c ? `<div class="c">${escapeHtml(c)}</div>` : "") + `</div>`;
  if (!today) {
    document.getElementById("costVal").textContent = "—";
    setUnit();
    // no daily log today — the pool counters live in the technical
    // disclosure now (renderOvTech), so they still paint from here; the
    // note keeps saying the *usage* source is down.
    document.getElementById("usageStats").innerHTML = "";
    document.getElementById("usageNote").textContent = t("usage.off", "usage source unavailable");
    renderOvTech();
    return;
  }
  document.getElementById("costVal").textContent = fmtCost(today.cost);
  setUnit();
  // the classic row keeps its three today-scoped tiles; the all-time pool
  // counters moved to #ovTechGrid (renderOvTech), so "REQUESTS today" no
  // longer sits beside "REQUESTS TOTAL" with no window to check it by.
  const errPct = today.requests
    ? Math.round(today.errors / today.requests * 100) : 0;
  document.getElementById("usageStats").innerHTML =
    st(["usage.req", "REQUESTS"], String(today.requests)) +
    st(["usage.err", "ERRORS"], String(today.errors), `${errPct}%`) +
    st(["usage.avg", "AVG LATENCY"], (today.avg_ms / 1000).toFixed(1) + "s");
  const numOf = (cny) => {   // vs7 puts the symbol separately via {s}
    if (!d.rate) return "?";
    const v = cny / d.rate;
    return v >= 100 ? Math.round(v).toLocaleString()
      : v >= 1 ? v.toFixed(1) : v.toFixed(2);
  };
  document.getElementById("usageNote").textContent =
    (ref ? t("usage.vs7", "charge = today ÷ 7-day avg ({a} {s}/day)")
          .replace("{a}", numOf(ref.avg_cost))
          .replace("{s}", d.sym)
       : t("usage.noRef", "no 7-day baseline yet")) +
    (price.available ? "" : " · " + t("usage.noPrice", "pricing unavailable")) +
    (d.fxOff ? " · " + t("usage.fxOff", "rate unavailable — cost unknown") : "");
  renderOvTech();            // relayout P3: pool counters live here now
}

/* ---------------------------------------------------------------- events -- */
function evKey(e) { return `${e.t}|${e.src}|${e.text}`; }

/* Unknown event codes fall back to the server's own text (raw log line):
   t(key, null) returns the key itself, which would print "event.<code>" in the
   stream instead of the real message. */
function eventText(e) {
  const key = e.code ? "event." + e.code : "";
  if (key && dict[key] !== undefined) {
    return t(key)
      .replace(/\{src\}/g, t("panel." + e.src, e.src))
      .replace("{v}", (statusData && statusData.version) || "…");
  }
  return e.text;
}

function renderEventsWindow(force) {
  const data = window.__events || { events: [] };
  const list = data.events.slice(0, 10);
  const box = document.getElementById("stream");
  const keep = new Set(list.map(evKey));
  let fresh = list.filter(e => !evNodes.has(evKey(e)));
  // oldest first, newest prepended LAST so the newest line sits on top
  fresh.slice().reverse().forEach((e, _i) => {
    const key = evKey(e);
    const el = document.createElement("div");
    el.className = "ev " + e.level;
    const time = new Date(e.t * 1000);
    const hh = String(time.getHours()).padStart(2, "0") + ":" +
               String(time.getMinutes()).padStart(2, "0") + ":" +
               String(time.getSeconds()).padStart(2, "0");
    el.innerHTML = `<span class="t">${hh}</span>` +
      `<span class="lv">${escapeHtml(t("adv." + (e.level || "info"),
        (e.level || "info").toUpperCase()))}</span>` +
      `<span class="src">${escapeHtml(t("panel." + e.src, e.src))}</span>` +
      `<span class="msg"></span>`;
    const msg = el.querySelector(".msg");
    const text = eventText(e);
    const isNewest = e === fresh[0] && !typingNow && !reduced && e.t > (typedT || 0);
    el.__ev = e;
    box.prepend(el);
    evNodes.set(key, el);
    if (isNewest) {
      typingNow = true; typedT = e.t;
      el.classList.add("typing");
      let i = 0;
      const iv = setInterval(() => {
        msg.textContent = text.slice(0, ++i);
        if (i >= text.length) {
          clearInterval(iv); el.classList.remove("typing");
          typingNow = false; typedKeys.add(key);
          msg.textContent = eventText(e);  // re-evaluate: locale may have swapped mid-type
        }
      }, 16);
    } else {
      msg.textContent = text;
    }
  });
  const box2 = document.getElementById("stream");
  while (box2.children.length > 10) box2.lastChild.remove();
  // prune nodes whose event dropped out of the window
  const keep2 = new Set(list.map(evKey));
  for (const [key, node] of evNodes) {
    if (!keep2.has(key)) { node.remove(); evNodes.delete(key); }
  }
}

/* re-render every stream line after a locale swap (first paint may run before
   the dictionary loads — keys would otherwise stick as literal text).
   Round C: the level and source chips are baked with t() at build time too,
   so they must follow the message text — without this a zh -> en switch
   leaves those two chips sitting in the old language. */
function refreshEventTexts() {
  for (const [, node] of evNodes) {
    if (!node.__ev || node.classList.contains("typing")) continue;
    const e = node.__ev;
    const lv = node.querySelector(".lv");
    if (lv) lv.textContent = t("adv." + (e.level || "info"),
                              (e.level || "info").toUpperCase());
    const src = node.querySelector(".src");
    if (src) src.textContent = t("panel." + e.src, e.src);
    const msg = node.querySelector(".msg");
    if (msg) msg.textContent = eventText(e);
  }
}

/* ---------------------------- round C (P4): one status sentence --------- */
/* Painted ONLY from /api/status + /api/control + /api/setup: the sentence may
   never read "all good" while any of those says otherwise (approved copy
   draft, red line 1). {what} is filled from the EXISTING plain act.item.*
   keys — no new name keys — and unknown data lands on ov.state.checking. */
function ovName(key) {
  const M = {
    service: "act.item.service", model_endpoint: "act.item.model_endpoint",
    web_token: "act.item.web_token", model_key: "act.item.model_key",
    tg_token: "act.item.tg_token", tg_allowlist: "act.item.tg_allowlist",
    watchdog: "myc.wd",
  };
  return M[key] ? t(M[key], key) : null;
}
function ovList(keys) {
  return keys.map(ovName).filter(Boolean).join(" · ");
}
function renderOvState() {
  const el = document.getElementById("ovState");
  if (!el) return;
  // English defaults mirror the pack verbatim: a failed pack fetch must read
  // as English prose, never as a raw key (the fallback-quality class of bug
  // this round already fixed twice).
  const EN = {
    "ov.state.checking": "Checking the console…",
    "ov.state.down": "Not running: {what} — the details are right below.",
    "ov.state.paused": "You paused it — new turns are held until you resume. Everything else is running.",
    "ov.state.attention": "One thing wants a look: {what}. Everything else is running.",
    "ov.state.ok": "All good — console, service and watchdog are up, and nothing needs you.",
  };
  const say = (key, what) => {
    el.dataset.state = key.slice("ov.state.".length);
    const raw = t(key, EN[key] || key);
    el.textContent = what ? raw.replace("{what}", what) : raw;
  };
  const st = statusData, ctl = controlData, su = setupData;
  if (!st) { say("ov.state.checking"); return; }
  const mc = st.mycore || {};
  const svc = mc.service && mc.service.state;
  const wd = mc.watchdog || {};
  const suIssues = (su && Array.isArray(su.items))
    ? su.items.filter(it => it && it.required && !it.ok) : [];
  const down = [];
  if (svc && svc !== "running") down.push("service");
  if (wd.state && wd.state !== "up") down.push("watchdog");
  suIssues.filter(it => it.fmt === false).forEach(it => down.push(it.id));
  if (down.length) { say("ov.state.down", ovList([...new Set(down)])); return; }
  if (ctl && ctl.paused) { say("ov.state.paused"); return; }
  const attention = [];
  suIssues.forEach(it => attention.push(it.id));
  if (su && su.model && su.model.reachable === false) attention.push("model_endpoint");
  if (wd.escalation && Number(wd.escalation.level || 0) > 0) attention.push("watchdog");
  if (attention.length) { say("ov.state.attention", ovList([...new Set(attention)])); return; }
  say("ov.state.ok");
}
/* The technical rows the sentence summarises: everything cross-cutting that
   used to shout from three widgets, painted ONCE behind the disclosure. All
   four labels already exist in the packs; every value is server data. */
function renderOvTech() {
  const box = document.getElementById("ovTechGrid");
  if (!box) return;
  const rows = [];
  const st = statusData, su = setupData;
  const esc = s => escapeHtml(String(s == null ? "" : s));
  const cell = (k, v) => rows.push(`<div><div class="k">${esc(k)}</div><div class="v">${esc(v)}</div></div>`);
  if (st) {
    const mc = st.mycore || {}, svc = mc.service || {}, wd = mc.watchdog || {};
    cell(t("sec.services", "Services"),
      svc.state === "running" ? t("act.st.running", "running ✓")
        : svc.state ? t("act.st.stopped", "stopped")
        : t("state.unknown", "UNKNOWN"));
    const wv = wd.state === "up" ? t("state.up", "ONLINE")
      : wd.state ? t("state.down", "FAULT") : t("state.unknown", "UNKNOWN");
    cell(t("myc.wd", "MYCORE WATCHDOG"),
      wv + (wd.age_sec != null ? " · " + Math.round(wd.age_sec) + "s" : ""));
    if (st.profile) cell(t("prof.active", "active profile"), String(st.profile));
  }
  if (su && su.model && su.model.endpoint) {
    cell(t("act.item.model_endpoint", "Model endpoint"),
      String(su.model.endpoint) + " · " +
      (su.model.reachable ? t("act.st.reachable", "reachable ✓")
                          : t("act.st.unreachable", "unreachable ✗")));
  }
  /* relayout P3 (audit item 7): the all-time `pool` counters moved here out
     of the Usage KPI grid. "REQUESTS today" beside "REQUESTS TOTAL" was the
     same number twice with no window to sanity-check it against; behind one
     progressive-disclosure row they read as what they are — technical and
     all-time. Same X4 contract: a missing value drops its row, it never
     prints an invented 0. */
  const p = usageData && usageData.pool && typeof usageData.pool === "object"
    ? usageData.pool : null;
  if (p) {
    const pnum = n => typeof n === "number" ? n.toLocaleString("en-US") : String(n);
    const prow = (key, label, raw) => {
      if (raw === null || raw === undefined || raw === "") return;
      if (typeof raw === "number" && !isFinite(raw)) return;
      cell(t(key, label), pnum(raw));
    };
    prow("usage.pool", "ACTIVE KEYS", p.keys_active);
    prow("usage.queue", "QUEUE DEPTH", p.queue_depth);
    prow("usage.accounts", "ACCOUNTS", p.accounts_total);
    prow("usage.reqTotal", "REQUESTS TOTAL", p.requests_total);
    prow("usage.inTok", "INPUT TOKENS", p.input_tokens);
    prow("usage.outTok", "OUTPUT TOKENS", p.output_tokens);
    prow("usage.healthMin", "HEALTH MIN", p.health_min);
    prow("usage.healthAvg", "HEALTH AVG", p.health_avg);
  }
  box.innerHTML = rows.join("");
}
function paintOvTechBtn() {
  const b = document.getElementById("ovTechBtn");
  const tech = document.getElementById("ovTech");
  if (!b || !tech) return;
  const open = !tech.hidden;
  b.setAttribute("aria-expanded", String(open));
  // keep the node translatable on the NEXT language sweep too
  b.dataset.i18n = open ? "ov.techHide" : "ov.techShow";
  b.textContent = t(b.dataset.i18n,
    open ? "hide technical details" : "TECHNICAL DETAILS");
}

/* -------------------------------------------------------------- armory --- */
async function refreshSkills() {
  try {
    const d = await fetch("/api/skills").then(r => r.json());
    const grid = document.getElementById("galGrid");
    const count = document.getElementById("galCount");
    const list = d.skills || [];
    skillsMounted = new Set(list.map(s => s && s.id).filter(Boolean));
    count.textContent = list.length ? `×${list.length}` : "";
    if (!list.length) {
      grid.innerHTML = `<div class="gal-empty">${escapeHtml(t("gal.empty", "no skills mounted"))}</div>` +
        `<div class="ctl-actions" style="margin-top:8px;">` +
        `<button class="btn" type="button" id="galEmptyCatalog" ` +
        `data-i18n="gal.emptyCatalog">${escapeHtml(t("gal.emptyCatalog", "BROWSE THE CATALOG"))}</button></div>`;
      renderSkillCatalog();
      const cat = document.getElementById("galEmptyCatalog");
      if (cat) cat.addEventListener("click", () => {
        const panel = document.getElementById("sklCatalog");
        if (panel) panel.hidden = false;
        renderSkillCatalog();
      });
      return;
    }
    grid.innerHTML = list.map(s => {
      const installed = s.source === "installed";
      const enabled = s.enabled !== false;   // absent field = pre-car-H row
      return `
      <div class="gal-card" data-id="${escapeHtml(s.id)}" tabindex="0">
        <span class="gal-tag ${escapeHtml(s.source)}">${escapeHtml(
          t("gal." + s.source, s.source))}</span>
        <div class="gal-name">${escapeHtml(s.name)}</div>
        <div class="gal-desc">${escapeHtml(s.desc || "—")}</div>
        <div class="gal-act" data-skl-act>
          <button class="toggle" type="button" data-skl-toggle="${escapeHtml(s.id)}"
                  aria-pressed="${enabled ? "true" : "false"}"
                  title="${escapeHtml(t("skl.switch", "switch routing on/off"))}"><span></span></button>
          <span class="stat-note">${enabled
            ? escapeHtml(t("skl.on", "routes"))
            : escapeHtml(t("skl.off", "never loads"))}</span>
          ${installed ? `<button class="btn" type="button" data-skl-uninstall="${escapeHtml(s.id)}">${escapeHtml(t("skl.uninstall", "REMOVE"))}</button>` : ""}
        </div>
      </div>`;
    }).join("");
    grid.querySelectorAll(".gal-card").forEach(el => {
      const flip = e => {
        if (e.target && e.target.closest && e.target.closest("[data-skl-act]")) return;
        el.classList.toggle("open");
      };
      el.addEventListener("click", flip);
      el.addEventListener("keydown", e => { if (e.key === "Enter" || e.key === " ") {
        e.preventDefault(); flip(e); } });
    });
    renderSkillCatalog();
  } catch (e) { /* keep last render */ }
}

/* ---------------------------------- car H (§3.2 / brief 5.2): catalog ------
   The official catalog browser: category chips + one card per row of
   GET /api/skills/remote — the ONLY source (a fail-soft ladder, so an
   unavailable catalog renders an honest banner and zero cards; never a
   marketplace). INSTALL copies the staged package locally (no network, no
   execution); availability chips come from the existing available/missing
   projection. Every write is a Bearer POST with the server's own detail
   rendered verbatim (bridge-card posture; values are never echoed by the
   server, so nothing sensitive can land here). */
let sklCat = "all";
let sklShown = 12;           // catalog cards per page (0.5.128 density rule)
const SKL_PAGE = 12;
let skillsMounted = new Set();

function sklMsg(text, err) {
  const el = document.getElementById("sklMsg");
  if (!el) return;
  el.className = "save-state" + (err ? " err" : "");
  el.textContent = text || "";
}

async function sklPost(path, payload) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    sklMsg(t("skl.needToken", "access token required — set it in Access"), true);
    return null;
  }
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload),
    });
    const doc = await res.json().catch(() => ({}));
    return { ok: res.ok, doc };
  } catch (e) {
    return { ok: false, doc: { error: t("px.err", "console unreachable — try again") } };
  }
}

function sklErr(res) {
  if (!res) return "";
  const details = Array.isArray(res.doc && res.doc.details) ? res.doc.details : [];
  return details.length ? details.join("; ")
    : String((res.doc && res.doc.error) || "");
}

function renderSkillCatalog() {
  const grid = document.getElementById("sklCatalog");
  const cats = document.getElementById("sklCats");
  const unav = document.getElementById("sklUnavail");
  const cnt = document.getElementById("sklCatCount");
  if (!grid) return;
  const rows = remoteSkillRows();
  if (!rows || !rows.length) {
    grid.innerHTML = "";
    if (cats) cats.innerHTML = "";
    if (cnt) cnt.textContent = "";
    if (unav) {
      const err = skillsRemoteData && skillsRemoteData.error
        ? String(skillsRemoteData.error).slice(0, 160) : "";
      unav.hidden = false;
      unav.textContent = t("skl.unavail",
        "official catalog unavailable right now — the bundled skills below are unaffected")
        + (err ? " · " + err : "");
    }
    return;
  }
  if (unav) unav.hidden = true;
  const used = [...new Set(rows.map(r => String(r.category || "")).filter(Boolean))].sort();
  if (cats) {
    const chips = [["all", t("skl.all", "ALL")],
                   ...used.map(c => [c, t("skl.cat." + c, c)])];
    if (!chips.some(c => c[0] === sklCat)) sklCat = "all";
    cats.innerHTML = chips.map(([key, label]) =>
      `<button class="skl-chip" type="button" data-skl-cat="${escapeHtml(key)}"
               aria-pressed="${key === sklCat ? "true" : "false"}">${escapeHtml(label)}</button>`
    ).join("");
  }
  const shown = rows.filter(r => sklCat === "all"
    || String(r.category || "") === sklCat);
  if (cnt) cnt.textContent = shown.length ? `×${shown.length}` : "";
  // bounded first page: the trigger names exactly how many cards remain
  const page = shown.slice(0, sklShown);
  let sklMore = "";
  if (shown.length > sklShown) {
    const left = shown.length - sklShown;
    sklMore = '<button class="btn more" type="button" id="sklMoreBtn">' +
      escapeHtml(t("skl.showMore", "Show {n} more ({left} left)")
        .replace("{n}", String(Math.min(SKL_PAGE, left)))
        .replace("{left}", String(left))) + "</button>";
  }
  grid.innerHTML = page.map(r => {
    const slug = String(r.slug || "");
    const bundled = r.install_status === "bundled";
    const installed = skillsMounted.has(slug);
    const missing = Array.isArray(r.missing) ? r.missing : [];
    const reqs = Array.isArray(r.requires) ? r.requires : [];
    const reqHtml = reqs.map(name =>
      `<span class="skl-req${missing.includes(name) ? " miss" : ""}">${escapeHtml(name)}</span>`
    ).join("");
    let action;
    if (bundled) {
      action = `<span class="skl-badge">${escapeHtml(t("skl.bundled", "BUNDLED"))}</span>`;
    } else if (installed) {
      action = `<span class="skl-badge done">✓ ${escapeHtml(t("skl.installedBadge", "INSTALLED"))}</span>`;
    } else {
      action = `<button class="btn primary" type="button" data-skl-install="${escapeHtml(slug)}">${escapeHtml(t("skl.install", "INSTALL"))}</button>`;
    }
    return `
    <div class="gal-card skl-cat-card" data-skl-row="${escapeHtml(slug)}">
      <span class="gal-tag">${escapeHtml(String(r.category || ""))}</span>
      <div class="gal-name">${escapeHtml(String(r.name || slug))}<span class="skl-ver">v${escapeHtml(String(r.version || "?"))}</span></div>
      <div class="gal-desc">${escapeHtml(String(r.description || "—"))}</div>
      <div class="skl-reqs">${reqHtml}</div>
      <div class="skl-act">${action}</div>
    </div>`;
  }).join("") + sklMore;
  const moreBtn = document.getElementById("sklMoreBtn");
  if (moreBtn) {
    moreBtn.addEventListener("click", () => {
      sklShown += SKL_PAGE;
      renderSkillCatalog();
    });
  }
}

async function sklInstall(slug) {
  sklMsg(t("skl.installing", "installing…"), false);
  const res = await sklPost("/api/skills/install", { slug });
  if (res && res.ok) {
    sklMsg(t("skl.msg.installed", "{s} installed ✓ (mounted below)")
      .replace("{s}", slug), false);
    beep(880, 0.06);
    await refreshSkills();       // repaints gallery + catalog badge together
  } else {
    sklMsg(sklErr(res) || t("skl.msg.installFailed", "install failed"), true);
  }
}

async function sklToggle(id, on) {
  const res = await sklPost("/api/skills/toggle", { slug: id, enabled: on });
  if (res && res.ok) {
    sklMsg(on ? t("skl.msg.routed", "{s} routes again ✓")
              : t("skl.msg.muted", "{s} installed but never loads ✓")
        .replace("{s}", id), false);
    await refreshSkills();
  } else {
    sklMsg(sklErr(res) || t("skl.msg.toggleFailed", "switch failed"), true);
  }
}

async function sklUninstall(id) {
  const res = await sklPost("/api/skills/uninstall", { slug: id });
  if (res && res.ok) {
    sklMsg(t("skl.msg.removed", "{s} removed (reinstall anytime from the catalog)")
      .replace("{s}", id), false);
    beep(660, 0.06);
    await refreshSkills();
  } else {
    sklMsg(sklErr(res) || t("skl.msg.removeFailed", "remove failed"), true);
  }
}

/* one delegated listener for the whole Skills view — chips, install,
   switches and removals; bound exactly once at boot */
function wireSkillsActions() {
  const view = document.getElementById("view-skills");
  if (!view || view.dataset.sklWired) return;
  view.dataset.sklWired = "1";
  view.addEventListener("click", e => {
    const chip = e.target.closest("[data-skl-cat]");
    if (chip) {
      sklCat = String(chip.getAttribute("data-skl-cat") || "all");
      sklShown = SKL_PAGE;      // a new filter starts at its own first page
      renderSkillCatalog();
      return;
    }
    const inst = e.target.closest("[data-skl-install]");
    if (inst) {
      const slug = String(inst.getAttribute("data-skl-install") || "");
      if (slug) sklInstall(slug);
      return;
    }
    const tog = e.target.closest("[data-skl-toggle]");
    if (tog) {
      const id = String(tog.getAttribute("data-skl-toggle") || "");
      const on = tog.getAttribute("aria-pressed") === "true";
      if (id) sklToggle(id, !on);
      return;
    }
    const un = e.target.closest("[data-skl-uninstall]");
    if (un) {
      const id = String(un.getAttribute("data-skl-uninstall") || "");
      if (id) sklUninstall(id);
    }
  });
}

/* ------------------------------------------------------------ evolution -- */
let evoData = null;

async function refreshEvolution() {
  try {
    evoData = await fetch("/api/evolution").then(r => r.json());
    renderEvolution();
  } catch (e) { /* keep last render */ }
}

function renderEvolution() {
  if (!evoData) return;
  const sc = evoData.schedule || {};
  const badge = document.getElementById("evoBadge");
  badge.textContent = evoData.enabled ? t("common.on", "enabled") : t("common.off", "off");
  badge.className = "evo-badge " + (evoData.enabled ? "on" : "off");
  let line = t("evo.status", "cron daily {d} · weekly {w} · monthly day {m}")
    .replace("{d}", escapeHtml(sc.daily_at || "-"))
    .replace("{w}", escapeHtml(t("wd." + sc.weekly_day, sc.weekly_day || "-")))
    .replace("{m}", escapeHtml(String(sc.monthly_day === undefined ? "-" : sc.monthly_day)));
  if ((evoData.due_now || []).length) {
    line += " · " + t("evo.due", "due now: {p}").replace("{p}",
      escapeHtml(evoData.due_now.join(", ")));
  }
  document.getElementById("evoStatus").innerHTML = line;
  evoCrossCheck();             // B2: settings form vs this active schedule
  const tail = (evoData.log_tail || []).slice(-5).reverse();
  document.getElementById("evoLog").innerHTML = tail.length
    ? tail.map(e => `<li><span class="evo-ts">${escapeHtml(String(e.ts).slice(0, 16).replace("T", " "))}</span>` +
        ` <span class="evo-kind">${escapeHtml(e.kind)}</span>` +
        ` <span class="evo-sum">${escapeHtml(e.summary)}</span></li>`).join("")
    : `<li class="evo-empty">${escapeHtml(t("evo.logEmpty", "no evolution entries yet"))}</li>`;
}

function evoMsg(kind, text) {
  const el = document.getElementById("evoMsg");
  el.className = "evo-msg " + kind;
  el.textContent = text;
}

async function evoPost(url, payload) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { evoMsg("err", t("save.needToken", "token required")); return null; }
  try {
    const res = await fetch(url, { method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + token },
      body: JSON.stringify(payload) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { evoMsg("err", badTokenText()); return null; }
    if (!res.ok) {
      const details = (body.details || [body.error || "error"]).map(d => t("rule." + d, d));
      evoMsg("err", details.join("; ").slice(0, 90));
      return null;
    }
    return body;
  } catch (e) { evoMsg("err", String(e).slice(0, 60)); return null; }
}

async function evoLearn() {
  const kind = document.getElementById("evoKind").value;
  const content = document.getElementById("evoBody").value;
  const payload = { kind,
    name: document.getElementById("evoName").value,
    description: document.getElementById("evoDesc").value,
    body: content, text: content };
  const body = await evoPost("/api/learn", payload);
  if (!body) return;
  let msg = t("evo.learned", "learned → {p}").replace("{p}", body.path);
  if ((body.prescreen || []).length) msg += " · " + body.prescreen.join("; ");
  evoMsg("ok", msg.slice(0, 120));
  document.getElementById("evoBody").value = "";
  refreshEvolution(); refreshSkills();   // new skill shows up in the armory
}

async function evoReflect() {
  const period = document.getElementById("evoPeriod").value;
  const body = await evoPost("/api/evolution", { action: "reflect", period });
  if (!body) return;
  const key = body.created ? "evo.reflectOk" : "evo.reflectExists";
  const fb = body.created ? "draft → {p}" : "already drafted → {p}";
  evoMsg("ok", t(key, fb).replace("{p}", body.path));
  refreshEvolution();
}

/* --------------------------------------------------------------- chat ---- */
let chatBusy = false;
/* Prompt queue (car 4a-M3): submissions made during a streamed turn join
   the bar above the input instead of being refused. Client-owned items
   dispatch FIFO when the turn finishes; items the SERVER took (batch 4-2
   queueing steering) are merged into the RUNNING turn at its next
   iteration boundary and settled there by a `steer` frame. Max 5 — the
   server enforces the same bound on its side. */
const CHAT_QUEUE_MAX = 5;
let chatQueue = [];
let chatQPending = false;        // head item in its dispatch flash (pending)
let chatProgEl = null, chatProgTimer = 0;   // MCP progress status line

function chatNote(kind, text) {
  const el = document.getElementById("chatMsg");
  el.className = "chat-msg " + kind;
  el.textContent = text;
}

/* car AE-1: ONE announced sentence per finished thing -------------------
   `role="status"` on a region that ALREADY exists announces when its text
   changes; a region created — or unhidden — with text already inside does
   not, which is why these three regions are permanent, sr-only and never
   `hidden`. Clearing first is deliberate: saying the same sentence twice
   must still be a change, and both writes land in separate tasks so a
   screen reader can see them separately. */
function srClear(id) {
  const el = document.getElementById(id);
  if (el) el.textContent = "";
}

function srAnnounce(id, text) {
  const el = document.getElementById(id);
  if (!el) return;
  const next = String(text == null ? "" : text);
  el.textContent = "";
  setTimeout(() => { el.textContent = next; }, 0);
}

/* The chat turn's ONE announcement. A streamed answer mutates its bubble once
   per token, so nothing in the transcript is live (that would read the whole
   answer out fragment by fragment); this says the turn is over and how much
   arrived, and a cause the server named is ASSERTIVE because it is the one
   thing the reader has to act on. `meta.text` — not the bubble — carries the
   sentence, so the fix button's own label never leaks into the announcement. */
function announceTurn(meta, bubble) {
  const said = (meta && typeof meta.text === "string")
    ? meta.text.trim()
    : String((bubble && bubble.textContent) || "").trim();
  if (meta && meta.error_kind) {
    srAnnounce("chatAlert", said || t("chat.noOutput", "(no output)"));
    return;
  }
  srAnnounce("chatAnnounce", said
    ? t("chat.said", "reply ready \u00b7 {n} characters")
        .replace("{n}", String(said.length))
    : t("chat.noOutput", "(no output)"));
}

function chatBadge(live) {
  const el = document.getElementById("chatBadge");
  /* car A-6: the badge speaks the companion's word, not a protocol word — a
     novice reads "thinking…", never "streaming". Same element, same
     writers, same test hooks. Car U-1: a turn that has gone quiet wears
     `slow` (written by chatSlow) until the next frame lands. */
  el.textContent = live ? t("pres.state.thinking", "thinking…")
                        : t("chat.idle", "idle");
  el.className = "chat-badge" + (live ? " live" : "");
  delete el.dataset.slow;
}

/* car U-1: SILENCE is a fact with two numbers, and the server owns both (it
   measures the idle gap and knows the budget this endpoint is held to — a
   loopback gateway relaxes its own). The client only says them in the
   reader's language: the badge carries how long we have waited, the
   transcript line carries when this turn will give up. Nothing here invents
   a threshold — a frame without `slow_sec` is not a slow frame. */
function chatSlowLine(data) {
  const sec = typeof data.slow_sec === "number" ? data.slow_sec : null;
  if (sec === null) return null;
  const cap = typeof data.timeout_sec === "number" ? data.timeout_sec : null;
  return cap === null
    ? t("chat.slowLine", "no word from the endpoint for {s}s — it is not answering")
        .replace("{s}", String(sec))
    : t("chat.slowLineCap", "no word from the endpoint for {s}s — its timeout is {cap}s")
        .replace("{s}", String(sec)).replace("{cap}", String(cap));
}

function chatSlow(data) {
  const sec = typeof data.slow_sec === "number" ? data.slow_sec : null;
  if (sec === null) return;
  const el = document.getElementById("chatBadge");
  if (!el) return;
  el.textContent = t("chat.slowBadge", "slow · {s}s").replace("{s}", String(sec));
  el.className = "chat-badge live";
  el.dataset.slow = "1";
}

function chatBadgeLive() {                 // a frame landed: back to thinking
  const el = document.getElementById("chatBadge");
  if (el && el.dataset.slow) chatBadge(true);
}

/* car U-1: the failure categories a Settings → Model jump can actually fix
   (the closed set the server sends as `error_kind`). `other` is absent on
   purpose: we do not know what it was, so we offer no button for it. */
const CHAT_FIX_KINDS = ["auth", "notfound", "rate", "request", "server",
                        "other_http", "timeout", "network", "protocol",
                        "noupstream"];

function chatErrorFix(bubble) {
  const row = bubble && bubble.parentElement;
  if (!row || row.querySelector(".chat-fix")) return;
  const wrap = document.createElement("div");
  wrap.className = "chat-fix";
  const btn = document.createElement("button");
  btn.type = "button";
  btn.id = "chatFixModel";
  btn.className = "btn tiny";
  btn.textContent = t("chat.openModel", "OPEN MODEL SETTINGS");
  btn.addEventListener("click", () => cmdkGotoSettings("modelCard"));
  wrap.appendChild(btn);
  row.appendChild(wrap);
}

/* ------------------------------ car A-6: the companion (presence only) ----
   One derived state from GET /api/companion — counters and booleans read
   from local facts (a turn in flight, a running mission, armed watch
   targets, cron jobs, whether a brain is configured, how long ago it last
   spoke). Nothing here invents a mood: the chip says the state the server
   could prove, and an unknown answer leaves the last honest reading up. */
let presenceData = null;
const PET_VIEW = { thinking: "chat", awake: "chat", asleep: "chat",
                   watching: "sniff", waiting: "settings" };

function petChipText(d) {
  const f = (d && d.facts) || {};
  const st = d && d.state;
  if (st === "thinking") return t("pres.state.thinking", "thinking…");
  if (st === "watching") {
    const n = (parseInt(f.watch_targets, 10) || 0) + (parseInt(f.jobs, 10) || 0);
    return t("pres.state.watching", "watching {n}")
      .replace("{n}", String(Math.max(1, n)));
  }
  if (st === "waiting") return t("pres.state.waiting", "needs a brain");
  if (st === "asleep") return t("pres.state.asleep", "say hi");
  return t("pres.state.awake", "awake");
}

function petChipTip(d) {
  const f = (d && d.facts) || {};
  const st = d && d.state;
  if (st === "thinking") return t("pres.tip.thinking",
    "a turn is running right now — it is working, not frozen");
  if (st === "watching") {
    const w = parseInt(f.watch_targets, 10) || 0;
    const j = parseInt(f.jobs, 10) || 0;
    return t("pres.tip.watching",
      "no conversation running; {w} watch targets and {j} scheduled jobs are armed")
      .replace("{w}", String(w)).replace("{j}", String(j));
  }
  if (st === "waiting") return t("pres.tip.waiting",
    "no model is configured yet, so it cannot answer — connect one and it starts talking");
  if (st === "asleep") return t("pres.tip.asleep",
    "installed and ready, but it has not spoken here yet — say hello");
  const age = (typeof f.last_turn_age_s === "number") ? f.last_turn_age_s : null;
  const base = t("pres.tip.awake", "awake and listening");
  return typeof age === "number"
    ? base + " \u00b7 " + t("pres.lastSpoke", "last spoke {s} ago")
        .replace("{s}", petAge(age))
    : base;
}

function petAge(sec) {
  const s = Math.max(0, Math.round(sec));
  if (s < 60) return s + "s";
  if (s < 3600) return Math.round(s / 60) + "m";
  if (s < 86400) return Math.round(s / 3600) + "h";
  return Math.round(s / 86400) + "d";
}

function renderCompanion() {
  const el = document.getElementById("petChip");
  if (!el) return;
  const d = presenceData;
  if (!d || !d.state) { el.hidden = true; return; }
  el.hidden = false;
  el.dataset.state = String(d.state);
  el.textContent = petChipText(d);
  el.title = petChipTip(d);
  el.classList.toggle("st-ok", d.state === "awake" || d.state === "thinking");
  el.classList.toggle("st-warn", d.state === "watching");
  el.classList.toggle("st-off", d.state === "waiting" || d.state === "asleep");
  el.classList.toggle("is-thinking", d.state === "thinking");
}

async function refreshCompanion() {
  try {
    presenceData = await fetch("/api/companion").then(r => r.json());
  } catch (e) { return; }          // keep the last honest reading
  renderCompanion();
}

/* ------------------------- car A-6: every dead end gets a door (D-11) ----
   The old behaviour was a one-line "access token required" shrug: the text
   stayed in the input box, SEND did nothing a beginner could act on, and the
   page looked broken. A refusal the user can repair locally now renders a
   persistent, dismissible row with the ONE button that repairs it. The
   recovery copy itself is not new — `onb.accessHint` in the Access card
   already explains where WEB_TOKEN lives and that a whole
   `export WEB_TOKEN=…` line can be pasted. */
/* --- Car T-1 (2026-12-10): create the console key from the UI -------- *
   Why: a portable folder ships no secrets.env and no `aidog` CLI, so the
   installer was the ONLY thing that ever minted WEB_TOKEN — every write route
   answered 503 and the green build's "press SAVE" hand-off was a dead end.
   The server allows the mint ONLY while the slot is empty (first-run
   bootstrap, never a reset); this paints that one button when it says so. */
/* Car HUB-8 (owner report, 2026-12-11): "already configured — paste it in
   the Access card" was a dead end. A key that exists is not a key the person
   has, so the card carries the instructions that produce it.
   Car HUB-8b: those instructions come from the SERVER (`token_recipe`), not
   from this file's guess. The owner's paste proved why: this install's
   secrets.env is an encrypted envelope, so `grep '^WEB_TOKEN='` printed
   nothing and `findstr` was pointed at a WSL path from PowerShell. Which
   command works depends on the store's shape and the platform's spelling of
   the same folder — two facts only the server has. The console still never
   reads the secret: these are commands, not a value. */
function secretFilePath() {
  const repo = String(consoleRepo || "").replace(/[\\/]+$/, "");
  if (!repo) return "";
  const win = /^[A-Za-z]:[\\/]/.test(repo) || (repo.indexOf("\\") >= 0 && repo.indexOf("/") < 0);
  return repo + (win ? "\\" : "/") + "secrets.env";
}

function tokenRecipe() {
  const rec = setupData && setupData.token_recipe;
  if (!rec || !Array.isArray(rec.lines) || !rec.lines.length) return null;
  return rec;
}

function paintAccessGet(force) {
  const box = document.getElementById("accessGet");
  if (!box) return;
  if (force) accessGetForced = true;
  else if (setupData && setupData.token_set === false) accessGetForced = false;
  const has = (setupData && setupData.token_set === true) || accessGetForced;
  const rec = tokenRecipe();
  if (!has || !rec) { box.hidden = true; return; }
  const store = String(rec.store || "");
  const set = (id, text) => { const el = document.getElementById(id); if (el) el.textContent = text; };
  const show = (id, on) => { const el = document.getElementById(id); if (el) el.hidden = !on; };

  // The sentence is the store's own truth, not a template: an encrypted
  // file cannot be searched, and a locked one cannot even be read.
  const why = store === "plain"
    ? t("onb.get.why.plain", "The key is a plain line in this file — search it:")
    : store === "locked"
      ? t("onb.get.why.locked", "This store is encrypted and the passphrase file is missing on this machine, so even the console cannot read it. Restore the passphrase file first.")
      : t("onb.get.why.encrypted", "This store is encrypted, so searching the file finds nothing. Read it with the console's own tool, from the folder below:");
  set("accessGetWhy", why);

  // The folder, in whichever spellings the server can honestly offer: a
  // WSL console and a PowerShell window name the same directory differently.
  const folderWin = String(rec.folder_win || "");
  const folder = String(rec.folder || "");
  const folderLine = folder && folderWin && folderWin !== folder
    ? folder + "   ·   " + folderWin
    : (folder || folderWin);
  set("accessFolder", folderLine);
  show("accessFolderRow", !!folderLine);

  const byOs = {};
  for (const line of rec.lines) byOs[String(line.os || "")] = String(line.cmd || "");
  set("accessCmdPosix", byOs.posix || "");
  set("accessCmdWin", byOs.win || "");
  show("accessPosixRow", !!byOs.posix);
  show("accessWinRow", !!byOs.win);

  // Car HUB-8c: a locked store cannot answer until its passphrase file is
  // back, so the card names WHERE that file belongs -- "restore the
  // passphrase file" is a sentence nobody can act on.
  const pass = String(rec.passphrase || "");
  set("accessPassPath", pass ? pass + "   ·   " + String(rec.passphrase_env || "") : "");
  show("accessPassRow", store === "locked" && !!pass);

  set("accessGetTip",
    store === "locked"
      ? t("onb.get.tip.locked", "Put that file back (or restore it from your backup), then read the key with the command above.")
      : store === "plain"
        ? t("onb.get.tip", "The value is what follows WEB_TOKEN= — paste that part.")
        : t("onb.get.tip.bare", "It prints the value on its own line — paste exactly that."));
  box.hidden = false;
}

/* One click copies one line. Clipboard is best-effort: on a browser that
   refuses it the text stays selectable, which is the same answer. */
function wireAccessGet() {
  const pairs = [["accessCopyPass", "accessPassPath"],
                 ["accessCopyFolder", "accessFolder"],
                 ["accessCopyWin", "accessCmdWin"],
                 ["accessCopyPosix", "accessCmdPosix"]];
  for (const [btnId, srcId] of pairs) {
    const btn = document.getElementById(btnId);
    if (!btn) continue;
    btn.addEventListener("click", async () => {
      const src = document.getElementById(srcId);
      const text = src ? src.textContent : "";
      if (!text) return;
      try {
        await navigator.clipboard.writeText(text);
        btn.dataset.done = "1";
        const was = btn.textContent;
        btn.textContent = t("onb.get.copied", "copied");
        setTimeout(() => { btn.dataset.done = ""; btn.textContent = was; }, 1400);
      } catch (e) {
        if (src) { const r = document.createRange(); r.selectNodeContents(src);
          const sel = window.getSelection(); sel.removeAllRanges(); sel.addRange(r); }
      }
    });
  }
}

function paintTokenCreate() {
  const row = document.getElementById("tokenCreateRow");
  if (!row) return;
  const note = document.getElementById("tokenCreateNote");
  // A 409 already proved a key exists; until a read says the slot is empty
  // again, offering CREATE MY KEY would be a button we know cannot work.
  const can = !!(setupData && setupData.can_create_token === true) && !accessGetForced;
  row.hidden = !can;
  if (note) note.hidden = !can;
  paintAccessGet();
}

/* The first-run strip leads with the REAL first step: with no console key,
   SAVE cannot work yet — so CREATE comes first and the model step becomes
   secondary. Called from frLand and from every renderSetup repaint. */
function paintFirstRun() {
  const strip = document.getElementById("frStrip");
  if (!strip || strip.hidden) return;
  const can = !!(setupData && setupData.can_create_token === true);
  const btn = document.getElementById("frCreate");
  const go = document.getElementById("frGo");
  const lead = document.getElementById("frLead");
  if (btn) btn.hidden = !can;
  if (go) go.classList.toggle("primary", !can);
  if (lead) {
    lead.textContent = can
      ? t("fr.needKey",
          "This folder has no console key yet \u2014 CREATE MY KEY writes a " +
          "random one into secrets.env here and unlocks this browser. Then " +
          "connect a model below and the console comes alive.")
      : t("fr.lead",
          "Connect a model and the console comes alive. Pick a preset in the " +
          "Model card below, or paste any OpenAI-compatible endpoint \u2014 " +
          "nothing is written until you press SAVE.");
  }
}

async function createConsoleToken() {
  const state = document.getElementById("saveState");
  const inline = document.getElementById("tokenCreateState");
  const say = (txt, ok) => {
    [state, inline].forEach(el => {
      if (!el) return;
      el.className = "save-state" + (ok ? "" : " err");
      el.textContent = txt;
    });
  };
  const btn = document.getElementById("tokenCreateBtn");
  const frBtn = document.getElementById("frCreate");
  [btn, frBtn].forEach(b => { if (b) b.disabled = true; });
  say(t("ctl.tokenCreating", "creating\u2026"), true);
  try {
    const res = await fetch("/api/setup/token", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (!res.ok || !body || typeof body.token !== "string" || !body.token) {
      /* A 409 means the folder already HAS a key -- the person is not looking
         for a button, they are looking for a value. Show the recipe instead of
         repeating "it exists" (owner report, 2026-12-11). */
      paintAccessGet(true);
      const createRow = document.getElementById("tokenCreateRow");
      if (createRow) createRow.hidden = true;   // the server just proved it wrong
      const createNote = document.getElementById("tokenCreateNote");
      if (createNote) createNote.hidden = true;
      refreshSetup();
      say((body && body.error) || ("HTTP " + res.status));
      return;
    }
    localStorage.setItem(TOKEN_KEY, body.token);
    chatTokenHint();                 // the chat door goes away immediately
    say(t("ctl.tokenCreated",
          "key created \u2014 this browser is unlocked"), true);
    beep(880, 0.06);
    refreshSetup();                  // checklist + strip follow the server truth
  } catch (e) {
    say(String(e).slice(0, 80));
  } finally {
    [btn, frBtn].forEach(b => { if (b) b.disabled = false; });
  }
}

function focusTokenCard() {
  setView("settings", true);
  requestAnimationFrame(() => {
    const input = document.getElementById("tokenInput");
    const card = input && input.closest(".card");
    if (card) card.classList.remove("is-filtered");   // Guided hides cards
    const tier = document.getElementById("setTierHint");
    if (tier) tier.hidden = false;
    actFocusEl(input || card);
  });
}

function chatDoor(kind, text, actionLabel, onGo) {
  const log = document.getElementById("chatLog");
  if (!log) return null;
  document.getElementById("chatEmpty")?.remove();
  log.querySelectorAll('.chat-row.door[data-door="' + kind + '"]')
    .forEach(row => row.remove());
  const row = document.createElement("div");
  row.className = "chat-row assistant door";
  row.dataset.door = kind;
  const box = document.createElement("div");
  box.className = "chat-bubble chat-door";
  const p = document.createElement("p");
  p.className = "chat-door-text";
  p.textContent = text;
  box.appendChild(p);
  const acts = document.createElement("div");
  acts.className = "chat-door-acts";
  if (actionLabel) {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn primary chat-door-go";
    b.textContent = actionLabel;
    b.addEventListener("click", () => { if (onGo) onGo(); });
    acts.appendChild(b);
  }
  const x = document.createElement("button");
  x.type = "button";
  x.className = "btn-x chat-door-x";
  x.setAttribute("aria-label", t("chat.doorDismiss", "dismiss"));
  x.textContent = "\u00d7";
  x.addEventListener("click", () => { row.remove(); chatEmptyRestore(); });
  acts.appendChild(x);
  box.appendChild(acts);
  row.appendChild(box);
  log.appendChild(row);
  log.scrollTop = log.scrollHeight;
  return row;
}

function chatEmptyRestore() {
  const log = document.getElementById("chatLog");
  if (!log || log.querySelector(".chat-row, #chatEmpty")) return;
  const el = document.createElement("div");
  el.className = "chat-empty";
  el.id = "chatEmpty";
  el.textContent = t("chat.empty", "no messages yet");
  log.appendChild(el);
}

function tokenDoor(expired) {
  const row = chatDoor("token",
    expired
      ? t("chat.tokenExpired",
          "The token this browser holds was refused. Paste the current one and I will answer.")
      : t("chat.tokenNeeded",
          "I cannot answer yet \u2014 this console needs its access token, and it is one click away."),
    t("chat.tokenDoorGo", "TAKE ME TO IT"),
    focusTokenCard);
  if (row) row.dataset.expired = expired ? "1" : "0";
  return row;
}

/* Car CONS-5: a door already on screen is not rebuilt by a language switch;
   repaint its own sentence and controls in place, keeping whether it was the
   first-run door or the refused-token door. */
function relangChatDoors() {
  document.querySelectorAll('.chat-row.door[data-door="token"]').forEach(row => {
    const text = row.querySelector(".chat-door-text");
    if (text) {
      text.textContent = row.dataset.expired === "1"
        ? t("chat.tokenExpired",
            "The token this browser holds was refused. Paste the current one and I will answer.")
        : t("chat.tokenNeeded",
            "I cannot answer yet \u2014 this console needs its access token, and it is one click away.");
    }
    const go = row.querySelector(".chat-door-go");
    if (go) go.textContent = t("chat.tokenDoorGo", "TAKE ME TO IT");
    const x = row.querySelector(".chat-door-x");
    if (x) x.setAttribute("aria-label", t("chat.doorDismiss", "dismiss"));
  });
}

/* Paint the door BEFORE the first failed send, and take it away the moment a
   token exists (a save here, a successful send elsewhere). */
function chatTokenHint() {
  const log = document.getElementById("chatLog");
  if (!log) return;
  const door = log.querySelector('.chat-row.door[data-door="token"]');
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (token) {
    if (door) { door.remove(); chatEmptyRestore(); }
    return;
  }
  if (!door) tokenDoor(false);
}

/* The same door inside a small status line (IMG / VOICE cards): the sentence
   plus the one button, never a bare shrug. */
function inlineDoor(el, text) {
  if (!el) return;
  el.textContent = text + " ";
  const b = document.createElement("button");
  b.type = "button";
  b.className = "btn chat-door-go";
  b.textContent = t("chat.tokenDoorGo", "TAKE ME TO IT");
  b.addEventListener("click", focusTokenCard);
  el.appendChild(b);
}

function chatBubble(role, text, mid, ref) {
  document.getElementById("chatEmpty")?.remove();
  const row = document.createElement("div");
  row.className = "chat-row " + role;
  // car C1 (A-2): absolute session index — history rows carry it from
  // GET /api/chat/history, live rows get it from the done event's ids;
  // the action buttons stay inert until it exists (never guess an index).
  if (typeof mid === "number" && Number.isFinite(mid)) {
    row.dataset.mid = String(mid);
  }
  const b = document.createElement("div");
  b.className = "chat-bubble";
  b.textContent = text;
  row.appendChild(b);
  const acts = document.createElement("div");
  acts.className = "chat-acts";
  const mk = (act, label, hint) => {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn chat-act";
    btn.dataset.msgAct = act;
    btn.textContent = label;
    btn.title = hint;
    return btn;
  };
  if (role === "user") {
    acts.appendChild(mk("edit", t("chat.actEdit", "✎ edit"),
      t("chat.actEditHint", "edit this message and resend from here")));
  }
  acts.appendChild(mk("fork", t("chat.actFork", "⑂ fork"),
    t("chat.actForkHint", "branch a new session from this point")));
  row.appendChild(acts);
  const log = document.getElementById("chatLog");
  // `ref` = an existing row to insert BEFORE (batch 4 item 4: older pages
  // are prepended in ascending id order). Absent -> append, exactly as
  // before, so every live turn still lands at the bottom.
  if (ref && ref.parentNode === log) {
    log.insertBefore(row, ref);
  } else {
    log.appendChild(row);
  }
  log.scrollTop = log.scrollHeight;
  return b;
}

/* --- batch 4-5 (3): ONE compact timeline line per turn -------------------
   A tool call reaches the browser as TWO SSE frames (tool_call with
   ok:null, then tool_result with ok:bool), so the old one-row-per-frame
   rendering drew two rows per call. The timeline keeps a single line per
   burst of consecutive tool frames and merges same-tool calls into
   `name ×N` with an honest mark (✓ / ✗ / … while a call is in flight).
   A text delta closes the burst, so each burst stays in step with the
   narration around it. RENDER LAYER ONLY: frames, their order and every
   `ids` identity stay exactly as they were. */
let chatToolRun = null;           // {el, segs: Map} | null — the open burst

function chatToolSegEl(name, s) {
  const span = document.createElement("span");
  span.className = "tl-seg";
  span.textContent = name;
  if (s.n > 1) {
    const c = document.createElement("span");
    c.className = "tl-n";
    c.textContent = " ×" + s.n;
    span.appendChild(c);
  }
  const mark = document.createElement("span");
  const pending = Math.max(0, s.n - s.ok - s.bad);
  if (s.ok && s.bad) {
    mark.className = "tl-n";
    mark.textContent = " ✓" + s.ok + " ✗" + s.bad;
  } else if (s.bad) {
    mark.className = "tl-bad";
    mark.textContent = " ✗" + (s.bad > 1 ? s.bad : "");
  } else if (pending) {
    mark.className = "tl-n";
    mark.textContent = " …";
  } else {
    mark.className = "tl-ok";
    mark.textContent = " ✓";
  }
  span.appendChild(mark);
  return span;
}

function chatToolTick(data) {
  const log = document.getElementById("chatLog");
  if (!log) return;
  const name = String(data.name || "?");
  if (!chatToolRun || !chatToolRun.el.isConnected) {
    const el = document.createElement("div");
    el.className = "chat-tools-row chat-timeline";
    log.insertBefore(el, log.lastElementChild);
    chatToolRun = { el, segs: new Map() };
  }
  const run = chatToolRun;
  let seg = run.segs.get(name);
  if (!seg) { seg = { n: 0, ok: 0, bad: 0 }; run.segs.set(name, seg); }
  const ok = data.ok;
  if (ok === null || ok === undefined) seg.n += 1;      // the call frame
  else if (ok) seg.ok += 1;                             // the result frame
  else seg.bad += 1;
  run.el.replaceChildren(...Array.from(run.segs,
    ([nm, sg]) => chatToolSegEl(nm, sg)));
  run.el.title = Array.from(run.segs, ([nm, sg]) =>
    nm + ": " + sg.n + " call(s), " + sg.ok + " ok, " +
    sg.bad + " failed").join(" · ");
  log.scrollTop = log.scrollHeight;
}

/* --- prompt queue bar: injected above the form (index.html untouched) --- */
function chatQueueBar() {
  let bar = document.getElementById("chatQueue");
  if (bar) return bar;
  const form = document.querySelector(".chat-form");
  if (!form || !form.parentNode) return null;      // view not rendered
  bar = document.createElement("div");
  bar.id = "chatQueue";                            // new DOM id (M3, additive)
  bar.className = "chat-queue";
  bar.hidden = true;
  bar.style.cssText = "display:flex;flex-direction:column;gap:4px;" +
    "margin:6px 0 0;padding:0;font-size:var(--fs-sub);";
  form.parentNode.insertBefore(bar, form);
  return bar;
}

function chatQueueRender() {
  const bar = chatQueueBar();
  if (!bar) return;
  bar.textContent = "";
  bar.hidden = chatQueue.length === 0;
  chatQueue.forEach((entry, i) => {
    const text = typeof entry === "string" ? entry : (entry && entry.text) || "";
    // An item the SERVER took (batch 4-2) is owned by the running turn: it
    // is merged into that run, so Edit/Cancel here would be a lie — the bar
    // only mirrors it until a `steer` frame settles it.
    const srv = typeof entry === "object" && !!entry && !!entry.srv;
    const row = document.createElement("div");
    const pending = chatQPending && i === 0;
    row.style.cssText = "display:flex;align-items:center;gap:8px;" +
      "border:1px solid var(--line-solid);border-radius:8px;" +
      "padding:4px 8px;background:" + (pending ? "var(--blue-wash)" : "#fff") + ";" +
      "opacity:" + (pending ? ".75" : "1") + ";";
    const label = document.createElement("span");
    label.style.cssText = "flex:1;min-width:0;overflow:hidden;" +
      "text-overflow:ellipsis;white-space:nowrap;color:var(--muted);";
    label.textContent = (pending ? "⏳ " : srv ? "⇪ " : (i + 1) + ". ") + text;
    row.appendChild(label);
    const mk = (txt, fn) => {
      const b = document.createElement("button");
      b.type = "button";
      b.textContent = txt;
      b.style.cssText = "border:1px solid var(--line);background:#fff;" +
        "border-radius:6px;padding:2px 8px;font-size:var(--fs-sub);cursor:pointer;" +
        "color:var(--text);";
      b.addEventListener("click", fn);
      return b;
    };
    if (!pending && !srv) {
      row.appendChild(mk(t("chat.qEdit", "Edit"), () => {
        const input = document.getElementById("chatInput");
        chatQueue.splice(i, 1);
        chatQueueRender();
        if (input) { input.value = text; input.focus(); }
      }));
      row.appendChild(mk(t("chat.qCancel", "Cancel"), () => {
        chatQueue.splice(i, 1);
        chatQueueRender();
      }));
    }
    bar.appendChild(row);
  });
}

function chatQueueNext(flash) {
  /* Dispatch the first item THIS client still owns when idle. An item the
     server took is never re-sent: the running turn merged it, and one the
     chain could not take rides the NEXT turn (the server prepends it and
     settles the bar on that turn's `steer` frame) — re-sending it here
     would run the same instruction twice. */
  const ownIdx = () => chatQueue.findIndex(q => typeof q !== "object" || !q.srv);
  if (chatBusy || chatQPending || ownIdx() < 0) return;
  const start = () => {
    const idx = ownIdx();
    if (idx < 0) { chatQPending = false; chatQueueRender(); return; }
    const entry = chatQueue.splice(idx, 1)[0];
    chatQPending = false;
    chatQueueRender();
    chatTurn(typeof entry === "string" ? entry : (entry && entry.text) || "");
  };
  if (flash) {
    chatQPending = true;
    chatQueueRender();
    setTimeout(start, 150);
  } else {
    start();
  }
}

/* --- server-side queue hand-off (batch 4-2: queueing steering) ---------
   While the server runs a turn on this session, a submission goes to the
   QUEUE instead of racing the run: 202 + depth means the running turn will
   merge it at its next iteration boundary; 409 no_active_run means this
   client's busy flag was stale and the item goes back to the ordinary
   local queue; any other refusal is the server's honest line and the text
   is handed back to the input, exactly like a full local queue. */
let chatQChain = Promise.resolve();

function chatQueueGiveBack(text) {
  const input = document.getElementById("chatInput");
  if (input && !input.value) input.value = text;
}

function chatQueueSend(text) {
  /* Serialised: hand-offs keep submission order even if the user types
     faster than the POSTs return. */
  chatQChain = chatQChain.then(() => chatQueueSendNow(text)).catch(() => {});
  return chatQChain;
}

async function chatQueueSendNow(text) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  let res, body;
  try {
    res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ text, queue: true }) });
    body = await res.json().catch(() => ({}));
  } catch (e) {
    chatNote("err", t("chat.err", "stream failed — retry"));
    chatQueueGiveBack(text);
    return;
  }
  if (res.status === 202 && body.queued) {
    chatQueue.push({ text, id: body.id || null, srv: true });
    chatQueueRender();
    const b = chatBubble("user", text);
    if (b.parentElement && body.id) b.parentElement.dataset.qid = String(body.id);
    chatNote("", t("chat.qQueued",
      "queued {n} of {max} — it will join the running turn")
      .replace("{n}", String(body.n)).replace("{max}", String(body.max)));
    return;
  }
  if (res.status === 409 && body.error === "no_active_run") {
    chatQueue.push({ text, srv: false });
    chatQueueRender();
    return;
  }
  chatNote("err", gateDetail(body));
  chatQueueGiveBack(text);
}

function chatSteerNote(qid, text) {
  const row = document.querySelector('.chat-row[data-qid="' + qid + '"]');
  if (!row || row.querySelector('.chat-steer-note')) return;
  const el = document.createElement("div");
  el.className = "chat-steer-note";
  el.style.cssText = "font-size:var(--fs-meta);color:var(--muted);padding:0 4px 2px;";
  el.textContent = text;
  row.appendChild(el);
}

function chatSteer(data) {
  /* A `steer` frame from the RUNNING turn: it took the queued instructions,
     or the queue dropped one that was forgotten while it waited (dropped
     carries the id ONLY — a forgotten source is never echoed back). Drop
     them from the bar and settle the transcript row. */
  const items = (data && Array.isArray(data.items)) ? data.items : [];
  const ids = items.filter(i => i && i.id).map(i => String(i.id));
  if (ids.length) {
    chatQueue = chatQueue.filter(q => !(q && q.srv && q.id &&
      ids.indexOf(String(q.id)) >= 0));
    chatQueueRender();
  }
  items.forEach(i => {
    if (!i || !i.id) return;
    chatSteerNote(String(i.id), i.dropped
      ? t("chat.qDropped", "⊘ not delivered (suppressed)")
      : t("chat.qMerged", "↳ merged into the running turn"));
  });
}

/* --- MCP progress status line (car 4a-M3): transient, self-cleaning --- */
function chatProgressClear() {
  clearTimeout(chatProgTimer);
  if (chatProgEl) { chatProgEl.remove(); chatProgEl = null; }
}

function chatProgress(data) {
  const log = document.getElementById("chatLog");
  if (!log) return;
  if (!chatProgEl || !chatProgEl.isConnected) {
    document.getElementById("chatEmpty")?.remove();
    chatProgEl = document.createElement("div");
    chatProgEl.className = "chat-progress";
    chatProgEl.style.cssText = "font-size:var(--fs-sub);color:var(--muted);" +
      "font-family:Consolas,monospace;padding:2px 4px;" +
      "transition:opacity .35s ease;";
    log.insertBefore(chatProgEl, log.lastElementChild);
  }
  const slow = chatSlowLine(data);        // car U-1: localized silence line
  const who = [data.server, data.tool].filter(Boolean).join("/");
  const msg = data.message ? " · " + data.message : "";
  const num = typeof data.progress === "number" ? " · " + data.progress : "";
  chatProgEl.textContent = slow !== null
    ? "◌ " + slow                        // server numbers, reader's words
    : "◌ " + who + msg + num;            // bounded server fields only
  if (slow !== null) chatSlow(data);
  log.scrollTop = log.scrollHeight;
  clearTimeout(chatProgTimer);
  chatProgTimer = setTimeout(() => {        // fade then drop after 2s idle
    if (chatBusy) return;                   // a running turn keeps the line
    if (chatProgEl) chatProgEl.style.opacity = "0";
    chatProgTimer = setTimeout(chatProgressClear, 380);
  }, 2000);
}

/* --- batch 4 item 4: bounded history pages ------------------------------
   The console never reads or draws a whole transcript. One page = HISTORY_PAGE
   rows, the server answers `has_more` exactly, and older pages arrive one at
   a time when the owner asks for them — a session of thousands of rows costs
   the same first paint as a session of five. Ids stay the server's absolute
   row indices, so edit/fork handles never move no matter which page a row
   came from. */
const HISTORY_PAGE = 40;             // rows per page (was: last 40 of 200)
let chatHistOldest = null;           // absolute id of the oldest row drawn
let chatHistHasMore = false;         // an older page really exists (server)
let chatHistBusy = false;            // one page request at a time
let chatHistGen = 0;                 // bumped when the transcript under the
                                     // cursor is replaced (clear / open), so
                                     // a page that was in flight can never
                                     // be drawn into the WRONG session

function chatMoreBar() {
  let bar = document.getElementById("chatMore");
  if (bar) return bar;
  const log = document.getElementById("chatLog");
  if (!log) return null;
  bar = document.createElement("button");
  bar.id = "chatMore";
  bar.type = "button";
  bar.className = "chat-more";
  bar.hidden = true;
  bar.addEventListener("click", () => { loadOlderHistory(); });
  log.insertBefore(bar, log.firstChild);   // sticky at the top of the log
  return bar;
}

function chatMorePaint() {
  const bar = chatMoreBar();
  if (!bar) return;
  bar.hidden = !chatHistHasMore;
  bar.disabled = chatHistBusy;
  const key = chatHistBusy ? "chat.loadingOlder" : "chat.loadOlder";
  bar.dataset.i18n = key;              // a language switch repaints it too
  bar.textContent = t(key, chatHistBusy ? "loading older messages…"
                                        : "load older messages");
}

/* The skeleton is the honest placeholder while a page is in flight: three
   shimmer rows in the layout the answer will occupy, no text, no spinner
   that could be mistaken for a reply. aria-hidden: it is decoration. */
function chatSkeleton(on) {
  const log = document.getElementById("chatLog");
  if (!log) return;
  const have = document.getElementById("chatSkeleton");
  if (!on) {
    if (have) have.remove();
    return;
  }
  if (have) return;
  const el = document.createElement("div");
  el.id = "chatSkeleton";
  el.className = "chat-skeleton";
  el.setAttribute("aria-hidden", "true");
  for (const who of ["user", "assistant", "assistant"]) {
    const row = document.createElement("div");
    row.className = "chat-skel-row " + who;
    const b = document.createElement("div");
    b.className = "chat-skel-bubble";
    row.appendChild(b);
    el.appendChild(row);
  }
  log.appendChild(el);
}

async function loadChatHistory() {
  const gen = chatHistGen;
  try {
    chatMoreBar();                     // first child: stays above every page
    chatSkeleton(true);
    const h = await fetch("/api/chat/history?limit=" + HISTORY_PAGE)
      .then(r => r.json());
    chatSkeleton(false);
    if (gen !== chatHistGen) return;   // the transcript changed under us
    renderCtx(h.context);         // X14: context line rides the same fetch
    const msgs = h.messages || [];
    chatHistHasMore = h.has_more === true;
    chatHistOldest = msgs.length ? msgs[0].id : null;
    chatMorePaint();
    if (msgs.length) {
      document.getElementById("chatEmpty")?.remove();
      for (const m of msgs) chatBubble(m.role, m.content, m.id);
      foldHistoryRows();        // batch 4-5: fold each turn's interim rows
    }
  } catch (e) {
    chatSkeleton(false);         /* empty state stays */
  }
  /* car A-6: paint the token door AFTER the transcript, so a novice who has
     never sent anything sees the door on load instead of a dead SEND. With
     a token it removes any door left by an earlier 401. */
  chatTokenHint();
}

/* The next older page, prepended in front of everything already drawn. The
   scroll offset is restored by the height the prepend added, so reading
   position never jumps; one request at a time, and an honest failure leaves
   the button in place for the next attempt. */
async function loadOlderHistory() {
  if (chatHistBusy || !chatHistHasMore || chatHistOldest === null) return;
  chatHistBusy = true;
  chatMorePaint();
  const gen = chatHistGen;
  try {
    const h = await fetch("/api/chat/history?limit=" + HISTORY_PAGE +
                          "&before=" + chatHistOldest)
      .then(r => r.json());
    if (gen !== chatHistGen) return;   // clear/open replaced the transcript
    const msgs = h.messages || [];
    chatHistHasMore = h.has_more === true;
    if (msgs.length) {
      chatHistOldest = msgs[0].id;
      const log = document.getElementById("chatLog");
      // the first content child can be a fold toggle (an older run starts
      // folded): the next page must land ABOVE it, never between it and
      // the rows it hides.
      const ref = log ? log.querySelector(".chat-row, .chat-fold") : null;
      const top = log ? log.scrollTop : 0;
      const hgt = log ? log.scrollHeight : 0;
      document.getElementById("chatEmpty")?.remove();
      for (const m of msgs) chatBubble(m.role, m.content, m.id, ref);
      foldHistoryRows();        // re-group: the new page joins the runs above
      if (log) log.scrollTop = top + (log.scrollHeight - hgt);
    }
  } catch (e) { /* the bar stays: next click retries */ }
  finally {
    chatHistBusy = false;
    chatMorePaint();
  }
}

/* ------------------------------------ Wave 4 X7 + X14: chat card wiring ----
   X7 picker: options = settings.mycore.models — the SAME document the
   server gate and the TG /model pipeline read. Empty list = one honest
   "default" row; value "" means the turn carries no model override.
   X14 context line: renders GET /api/chat/history.context — a null counter
   is NEVER drawn as 0, and available:false says so next to the budget. */
function chatModelOptions() {
  const sel = document.getElementById("chatModel");
  if (!sel) return;
  const prev = sel.value;
  sel.textContent = "";
  const def = document.createElement("option");
  def.value = "";
  def.setAttribute("data-i18n", "chat.modelDefault");
  def.textContent = t("chat.modelDefault", "default model");
  sel.appendChild(def);
  const mc = (settings && typeof settings === "object" &&
              settings.mycore && typeof settings.mycore === "object")
    ? settings.mycore : {};
  const models = Array.isArray(mc.models) ? mc.models : [];
  models.forEach(m => {
    if (typeof m !== "string" || !m) return;
    const o = document.createElement("option");
    o.value = m;
    o.textContent = m;
    sel.appendChild(o);
  });
  sel.value = Array.from(sel.options).some(o => o.value === prev) ? prev : "";
}

let lastCtx = null;   // latest history.context payload (repaints on relang)

function fmtChars(n) {
  const v = Number(n);
  if (!Number.isFinite(v) || v < 0) return "?";
  if (v < 1000) return String(Math.round(v));
  return (Math.round((v / 1000) * 10) / 10).toFixed(1)
    .replace(/\.0$/, "") + "k";
}

function renderCtx(ctx) {
  const el = document.getElementById("ctxMeta");
  if (!el) return;
  lastCtx = (ctx && typeof ctx === "object") ? ctx : null;
  if (!lastCtx) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  const lbl = t("chat.ctxLbl", "context");
  el.classList.remove("ctx-over");
  const bud = typeof lastCtx.budget_chars === "number"
    ? fmtChars(lastCtx.budget_chars) : null;
  if (lastCtx.available !== true || typeof lastCtx.used_chars !== "number") {
    // honest degradation: budget stays, usage says it is unavailable now
    el.textContent = lbl + (bud ? " " + bud + " ·" : "") + " " +
      t("chat.ctxUnavail", "usage not available right now");
    el.hidden = false;
    return;
  }
  let text = lbl + " " + fmtChars(lastCtx.used_chars) + " / " +
    (bud || "?");
  if (lastCtx.over_budget === true) {
    el.classList.add("ctx-over");
    text += " · " + t("chat.ctxOver", "over budget");
  }
  el.textContent = text;
  el.hidden = false;
}

async function refreshCtx() {
  try {
    const h = await fetch("/api/chat/history").then(r => r.json());
    renderCtx(h && h.context);
  } catch (e) { /* keep the last honest reading */ }
}

function chatSend() {
  /* Input stays ENABLED while streaming (car 4a-M3): submissions made
     during a turn join the editable queue bar; a free submission dispatches
     immediately. Queue order == submission order (the server is serial). */
  const input = document.getElementById("chatInput");
  const text = input.value.trim();
  if (!text) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { tokenDoor(false); return; }
  chatTokenHint();                    // a token exists: the door goes away
  if (pendingImage && chatBusy) {
    // X16: an attachment is a one-shot per turn — refuse instead of letting
    // the queue silently pair it with a different message.
    chatNote("err", t("chat.imgBusy",
      "finish the current turn before sending an image"));
    return;
  }
  chatNote("", "");
  input.value = "";
  if (chatBusy) {
    if (chatQueue.length >= CHAT_QUEUE_MAX) {
      chatNote("err", t("chat.qFull", "queue is full (5) — wait for the current turn"));
      input.value = text;             // not accepted: hand the text back
      return;
    }
    chatQueueSend(text);              // batch 4-2: merged into the live run
    return;
  }
  chatQueue.push({ text, srv: false });
  chatQueueNext(false);
}

async function chatTurn(text) {
  const input = document.getElementById("chatInput");
  chatBusy = true;
  chatBadge(true);
  // car AE-1: the announcement belongs to THIS turn only — clearing both
  // regions here is what lets an identical sentence be announced twice.
  srClear("chatAnnounce");
  srClear("chatAlert");
  // X16: the picked image (if any) rides THIS turn only — consume it here so
  // no later queue item can ever resend it, and mark it honestly in the
  // transcript bubble.
  const img = pendingImage;
  pendingImage = null;
  const imgPick = document.getElementById("chatImg");
  if (imgPick) imgPick.value = "";
  const imgNoteEl = document.getElementById("chatImgNote");
  if (imgNoteEl) imgNoteEl.hidden = true;
  const userBub = chatBubble("user", text + (img ? ` [image: ${img.name}]` : ""));
  const bubble = chatBubble("assistant", "");
  bubble.classList.add("pending");
  let acc = "";
  let meta = null;
  /* batch 4-5 (3): `folded` = how many chars of acc already live in a
     folded reasoning line; a non-empty delta closes the current tool burst
     so every burst gets its own timeline line, in chronological order. */
  let folded = 0;
  chatToolRun = null;
  const handle = (ev, data) => {
    if (ev === "delta") {
      chatBadgeLive();               // car U-1: the wait is over, back to work
      acc += data.text || "";
      if (data.text) chatToolRun = null;
      bubble.textContent = acc.slice(folded);
      const log = document.getElementById("chatLog");
      log.scrollTop = log.scrollHeight;
    } else if (ev === "tool") {
      // the narration came FIRST, so its fold line is placed before the
      // tool line: [reasoning][tools][answer], never reordered
      chatBadgeLive();
      folded = chatReasonFold(bubble, acc, folded);
      chatToolTick(data);
    } else if (ev === "steer") {
      chatSteer(data);                 // batch 4-2: queued instructions
    } else if (ev === "progress") {
      chatProgress(data);
    } else if (ev === "done") {
      chatProgressClear();
      meta = data;
    } else if (ev === "error") {
      chatNote("err", t("chat.err", "stream failed — retry"));
    }
  };
  const token = localStorage.getItem(TOKEN_KEY) || "";
  try {
    // X7: the picker's value rides THIS turn; "" (default) carries nothing
    const model = ((document.getElementById("chatModel") || {}).value || "").trim();
    const payload = model ? { text, model } : { text };
    if (img) payload.image = img.dataUrl;      // X16: one data-URL attachment
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload) });
    if (!res.ok) {                       // 401/400/409/429 answered pre-stream
      const body = await res.json().catch(() => ({}));
      chatNote("err", res.status === 401
        ? t("chat.badToken", "401 · unauthorized")
        : gateDetail(body));
      if (res.status === 401) tokenDoor(true);
      bubble.remove();
      return;
    }
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    for (;;) {
      const { value, done } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      let i;
      while ((i = buf.indexOf("\n\n")) >= 0) {
        const frame = buf.slice(0, i); buf = buf.slice(i + 2);
        let ev = "message", data = "";
        for (const ln of frame.split("\n")) {
          if (ln.startsWith("event:")) ev = ln.slice(6).trim();
          else if (ln.startsWith("data:")) data += ln.slice(5).trim();
        }
        try { handle(ev, JSON.parse(data)); } catch (e) { /* skip frame */ }
      }
    }
    if (meta && typeof meta.text === "string") {
      bubble.textContent = meta.text;          // authoritative replace
      document.getElementById("chatMeta").textContent =
        t("chat.meta", "{i} iterations · {t} tool calls")
          .replace("{i}", meta.iterations).replace("{t}", meta.tool_calls);
      // Car V-8: the turn's receipt. A turn with NO model call has none and
      // the line stays hidden — "0 B" would be a claim about a request that
      // never happened. The hosts are named, never a path, a key or a prompt.
      paintTrust(meta.trust);
      // car U-1: the server named the CAUSE — offer the one jump that fixes
      // it. The button is a plain view jump (nothing is written); a kind the
      // console has no advice for renders no button, never a dead one.
      if (meta.error_kind && CHAT_FIX_KINDS.indexOf(meta.error_kind) >= 0) {
        chatErrorFix(bubble);
      }
      if (meta.queued > 0) {
        // Instructions the chain could not take (bound, pause or budget)
        // are still on the server: they ride the NEXT turn — say so rather
        // than leaving the bar to explain itself.
        chatNote("", t("chat.qQueued",
          "queued {n} of {max} — it will join the running turn")
          .replace("{n}", String(meta.queued)).replace("{max}", String(CHAT_QUEUE_MAX)));
      }
      if (!meta.text.trim()) bubble.textContent = t("chat.noOutput", "(no output)");
      // car C1 (A-2): stamp THIS turn's rows with their absolute ids so
      // edit/fork work on the live bubbles without a refetch; a missing
      // ids key (old server / failed append) leaves them inert, never guessed
      if (meta.ids && typeof meta.ids === "object") {
        if (typeof meta.ids.user === "number" && userBub.parentElement) {
          userBub.parentElement.dataset.mid = String(meta.ids.user);
        }
        if (typeof meta.ids.assistant === "number" && bubble.parentElement) {
          bubble.parentElement.dataset.mid = String(meta.ids.assistant);
        }
      }
    } else if (!acc) {
      bubble.textContent = t("chat.noOutput", "(no output)");
    } else if (!bubble.textContent.trim() && bubble.parentElement) {
      // every delta went into a folded reasoning line — drop the empty row
      // rather than draw a pill with nothing in it
      bubble.parentElement.remove();
    }
    announceTurn(meta, bubble);
  } catch (e) {
    chatNote("err", t("chat.err", "stream failed — retry"));
    if (!bubble.textContent.trim()) {
      if (folded && bubble.parentElement) bubble.parentElement.remove();
      else if (!acc) bubble.remove();
    }
  } finally {
    bubble.classList.remove("pending");
    chatProgressClear();
    refreshCtx();                  // X14: usage follows the finished turn
    chatBusy = false;
    input.focus();
    chatBadge(false);
    refreshCompanion();            // A-6: the chip follows the finished turn
    chatQueueRender();
    if (chatQueue.length) chatQueueNext(true);   // drain FIFO with a pending flash
  }
}

/* ------------------------------------- car C1 (A-2): message-level rewind --
   Edit = POST /api/chat {action:"rewind", id} (drops the selected user row
   + everything after it, non-destructive: the old tail lands in archive/),
   then the edited text goes out through the NORMAL send path — one turn,
   no special pipeline. Fork = {action:"fork", id} snapshots messages[:id+1]
   into a NEW session (live untouched) and offers the existing X20 resume to
   switch into it. Both refuse while a turn is streaming, and a row without
   a server-assigned id never guesses an index. */
function chatRowAct(e) {
  const btn = e.target.closest("[data-msg-act]");
  if (!btn) return;
  const row = btn.closest(".chat-row");
  if (!row) return;
  if (chatBusy) {
    chatNote("err", t("chat.qBusy", "wait for the current turn"));
    return;
  }
  const mid = row.dataset.mid;
  if (!mid) {
    chatNote("err", t("chat.midMissing",
      "message id not loaded — reload the chat and retry"));
    return;
  }
  if (btn.dataset.msgAct === "edit") chatEditRow(row, Number(mid));
  else if (btn.dataset.msgAct === "fork") chatForkAt(Number(mid));
}

function chatEditRow(row, mid) {
  const bubble = row.querySelector(".chat-bubble");
  if (!bubble || bubble.dataset.editing === "1") return;
  const orig = bubble.textContent;
  bubble.dataset.editing = "1";
  bubble.textContent = "";
  const ta = document.createElement("textarea");
  ta.className = "chat-edit-input";
  ta.value = orig;
  ta.rows = Math.min(8, Math.max(2, orig.split("\n").length));
  const bar = document.createElement("div");
  bar.className = "chat-edit-bar";
  const mk = (label, primary) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn" + (primary ? " primary" : "");
    b.textContent = label;
    return b;
  };
  const restore = () => {
    delete bubble.dataset.editing;
    bubble.textContent = orig;
  };
  const cancel = mk(t("chat.editCancel", "cancel"), false);
  cancel.addEventListener("click", restore);
  const save = mk(t("chat.editSave", "send"), true);
  save.addEventListener("click", async () => {
    const text = ta.value;
    if (!text.trim()) { restore(); return; }
    if (text === orig) { restore(); return; }        // no-op edit: no rewind
    const ok = await chatRewind(mid);
    if (!ok) { restore(); return; }                 // server refusal: keep text
    // prefix is live now: repaint it, then send through the normal path
    await chatReload();
    const input = document.getElementById("chatInput");
    if (input) { input.value = text; chatSend(); }
  });
  bar.appendChild(cancel);
  bar.appendChild(save);
  bubble.appendChild(ta);
  bubble.appendChild(bar);
  ta.focus();
  ta.setSelectionRange(ta.value.length, ta.value.length);
}

async function chatRewind(mid) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    chatNote("err", t("chat.needToken", "access token required (set it in Settings)"));
    return false;
  }
  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "rewind", id: mid }) });
    const body = await r.json().catch(() => ({}));
    if (r.status === 401) {
      chatNote("err", t("chat.badToken", "401 · unauthorized"));
      return false;
    }
    if (!r.ok) {
      chatNote("err", t("chat.rewindErr", "rewind failed: {e}")
        .replace("{e}", String((body.details || [body.error || "error"])[0] || "")));
      return false;
    }
    return true;
  } catch (e) {
    chatNote("err", t("chat.rewindErr", "rewind failed: {e}")
      .replace("{e}", String(e).slice(0, 120)));
    return false;
  }
}

async function chatForkAt(mid) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    chatNote("err", t("chat.needToken", "access token required (set it in Settings)"));
    return;
  }
  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "fork", id: mid }) });
    const body = await r.json().catch(() => ({}));
    if (r.status === 401) {
      chatNote("err", t("chat.badToken", "401 · unauthorized"));
      return;
    }
    if (!r.ok) {
      chatNote("err", t("chat.forkErr", "fork failed: {e}")
        .replace("{e}", String((body.details || [body.error || "error"])[0] || "")));
      return;
    }
    const fid = String(body.id || "");
    // live session untouched — offer the EXISTING X20 switch, or leave the
    // fork in GET /api/sessions for later (nothing is lost either way)
    if (window.confirm(t("chat.forkOpen", "Fork created — open it now?"))) {
      await sessionResume(fid);
    } else {
      chatNote("ok", t("chat.forked", "forked as {id} — open it from Sessions")
        .replace("{id}", fid));
    }
  } catch (e) {
    chatNote("err", t("chat.forkErr", "fork failed: {e}")
      .replace("{e}", String(e).slice(0, 120)));
  }
}

async function chatClear() {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { chatNote("err", t("chat.needToken", "access token required (set it in Settings)")); return; }
  try {
    const res = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "clear" }) });
    if (res.status === 401) {
      chatNote("err", t("chat.badToken", "401 · unauthorized")); return;
    }
    const body = await res.json().catch(() => ({}));
    if (!res.ok || !body.ok) {
      chatNote("err", t("chat.err", "stream failed — retry")); return;
    }
    document.getElementById("chatLog").innerHTML =
      `<div class="chat-empty" id="chatEmpty">${escapeHtml(t("chat.empty", "no messages yet"))}</div>`;
    // batch 4 item 4: the transcript is gone, so is every paging cursor
    chatHistGen++;
    chatHistOldest = null;
    chatHistHasMore = false;
    document.getElementById("chatMeta").textContent = "";
    chatNote("ok", body.archived ? t("chat.cleared", "session archived")
                                 : t("chat.empty", "no messages yet"));
  } catch (e) {
    chatNote("err", t("chat.err", "stream failed — retry"));
  }
}

/* ------------------------------------------------------------ tool strip -- */
function pad(n) { return String(n).padStart(2, "0"); }

function refreshTools() {
  const now = new Date();
  document.getElementById("toolBj").textContent =
    "BJ " + pad(now.getHours()) + ":" + pad(now.getMinutes()) + ":" + pad(now.getSeconds());
  document.getElementById("toolUtc").textContent =
    "UTC " + pad(now.getUTCHours()) + ":" + pad(now.getUTCMinutes());
  const sys = (statusData && statusData.system) || {};
  if (sys.uptime_sec != null) {
    const h = Math.floor(sys.uptime_sec / 3600),
          m = Math.floor((sys.uptime_sec % 3600) / 60);
    document.getElementById("toolUp").textContent = `UP ${h}h${pad(m)}m`;
  }
  // next daily heartbeat: 09:00 Beijing (UTC+8), client-side countdown
  const bjNow = new Date(now.getTime() + (now.getTimezoneOffset() + 480) * 60000);
  const next = new Date(bjNow); next.setHours(9, 0, 0, 0);
  if (bjNow >= next) next.setDate(next.getDate() + 1);
  const diff = next - bjNow;
  const hbH = Math.floor(diff / 3600000), hbM = Math.floor((diff % 3600000) / 60000);
  document.getElementById("toolHb").textContent = `HB ${hbH}h${pad(hbM)}m`;
  const today = usageData && usageData.today;
  const el = document.getElementById("toolToday");
  const costEl = document.getElementById("toolCost");
  const scopeEl = document.getElementById("toolScope");
  if (!today) {                     // no figure => no cost, no qualifier
    [costEl, scopeEl].forEach(function (n) {
      if (!n) return;
      n.textContent = "";
      n.title = "";
      n.hidden = true;
    });
  }
  if (today) {
    // D-09 (car A-2 stress): the figures come from the configured model
    // gateway, which on a shared machine also serves other clients. The
    // number stays the gateway's own truth; the SCOPE is now stated instead
    // of implied, so "today" can never read as this product's whole bill.
    const gw = usageData && usageData.scope && usageData.scope.scope === "gateway";
    el.textContent = t("tool.today", "TODAY") + ` ${today.requests} ` +
      t("tool.req", "req");
    el.classList.remove("idle");
    // car AC-1 (owner report 2026-12-10): this pill used to carry four
    // clauses (count / cost / gateway scope, four segments in the zh pack)
    // — which is
    // wider than the 224px rail and read as one long number. Each clause is
    // its own pill now (count / cost / scope): one fact per pill, and the
    // strip wraps them by line instead of squeezing one sentence.
    if (costEl) {
      costEl.textContent = fmtCost(today.cost);
      costEl.hidden = false;
    }
    if (scopeEl) {
      scopeEl.textContent = gw ? t("tool.gwScope", "gateway · all clients") : "";
      scopeEl.title = gw && usageData.scope.note ? usageData.scope.note : "";
      scopeEl.hidden = !gw;
    }
  }
}

/* --------------------------------------------------------------- version -- */
let versionData = null;
let updApplying = false, updToastTimer = null;
/* Car ANNOUNCE-1: "I read this release note" is a STORED fact, not a tab's
   memory. It lives in `settings.update.dismissed` (one version string), so
   closing the browser does not bring the same note back, and the next
   release speaks up by itself because the stored word no longer matches.
   `updDismissedNow` is only the in-session copy for a write that failed or
   an install with no token yet — never a second source of truth. */
let updDismissedNow = null;

function updDismissed(latest) {
  if (!latest) return false;
  const saved = (settings && settings.update && settings.update.dismissed) || "";
  return saved === String(latest) || updDismissedNow === String(latest);
}

/* The release note as this reader should receive it: the shared picker owns
   "Chinese asked, Chinese missing" — this surface only has to say it out
   loud (see openUpdateNotes). */
function updPicked() {
  const lang = String((settings && settings.language) || localStorage.getItem(LANG_KEY) || "en");
  const lib = window.AidogNotes;
  if (!lib) {
    return { text: (versionData && versionData.notes) || "", englishOnly: false };
  }
  return lib.pick(versionData, lang);
}

function updHasNotes() {
  if (!versionData) return false;
  return !!(String(versionData.notes || "").trim() ||
    String(versionData.notes_zh || "").trim());
}

function renderVersion() {
  const banner = document.getElementById("updateBanner");
  const applyBtn = document.getElementById("updateApplyBtn");
  // Car HUB-16: a portable folder is a plain directory — "update available"
  // is true while APPLY can never finish (no git history to fast-forward).
  // Offering that button is a dead end dressed as a control, so the folder
  // case gets its own sentence and the download page instead.
  const folderOnly = !!(versionData && versionData.update_available === true &&
    versionData.self_update === false);
  if (applyBtn) {
    applyBtn.hidden = updApplying || folderOnly || !(versionData &&
      versionData.update_available === true);
  }
  const link = document.getElementById("updateFolderLink");
  if (link) link.hidden = !folderOnly || updApplying;
  // Car HUB-17: a folder cannot fast-forward, but it CAN prepare the new
  // folder for you — that is the only road it has, so it is the button it gets.
  const stageBtn = document.getElementById("updateStageBtn");
  if (stageBtn) stageBtn.hidden = !folderOnly || updStaging || updApplying;
  // Car ANNOUNCE-1: reading the note is offered wherever there IS one —
  // including nothing at all once this release has been dismissed, because
  // "do not show me this one" covers the banner AND its door.
  const live = !!(versionData && versionData.update_available === true
    && !updDismissed(versionData.latest));
  const notesBtn = document.getElementById("updateNotesBtn");
  if (notesBtn) notesBtn.hidden = !(live && updHasNotes());
  if (!versionData) { banner.hidden = true; return; }
  if (live) {
    banner.hidden = false;
    // Car ANNOUNCE-1: the banner's one line is a COMPLETE sentence now (the
    // first block of the note), not the first 90 characters of a markdown
    // document — which used to be a heading lopped off mid-word.
    const headline = window.AidogNotes
      ? window.AidogNotes.headline(updPicked().text, 90) : "";
    document.getElementById("updateText").textContent = folderOnly
      ? t("upd.folderText", "v{v} is out — this folder cannot update itself")
        .replace("{v}", String(versionData.latest))
      : t("upd.text", "UPDATE v{v} AVAILABLE").replace("{v}", versionData.latest) +
        (headline ? " — " + headline : "");
    if (folderOnly && versionData.staged &&
        versionData.staged.version === versionData.latest) {
      // The folder is already prepared: lead with the path, because that is
      // the one thing the person needs next.
      document.getElementById("updateText").textContent =
        t("upd.stageDone", "ready: {dir}")
          .replace("{dir}", String(versionData.staged.dir));
      banner.title = t("upd.stageNext", "close this window, then start the new folder (Start AiDog). Your memory, sessions and keys are already in it.");
      if (stageBtn) stageBtn.hidden = true;
      if (link) link.hidden = true;
    } else {
      banner.title = folderOnly
        ? t("upd.folderHint", "a portable install is a plain folder with no git history. Download the newest folder, then copy state/ and secrets.env out of this one into it — your memory, settings and keys travel that way.")
        : "";
    }
  } else banner.hidden = true;
}

/* ------------------------------------------------ what changed (ANNOUNCE-1)
   The release note, readable. The banner is one line by design; a note is a
   document — headings, paragraphs, the two things that were broken. Two
   things this surface must never do: render markdown as HTML (a manifest is
   somebody else's file), and hand a Chinese reader English while calling it
   Chinese. So every character goes in as a text node, and a release without
   `notes_zh` says "English only" in its own line instead. */
function openUpdateNotes() {
  const dlg = document.getElementById("updNotes");
  if (!dlg || !versionData) return;
  const picked = updPicked();
  document.getElementById("updNotesTitle").textContent =
    t("upd.notesTitle", "what changed in v{v}")
      .replace("{v}", String(versionData.latest || ""));
  const dateEl = document.getElementById("updNotesDate");
  dateEl.textContent = versionData.date
    ? t("upd.notesDate", "released {d}").replace("{d}", String(versionData.date)) : "";
  const langEl = document.getElementById("updNotesLang");
  langEl.hidden = !picked.englishOnly;
  langEl.textContent = picked.englishOnly
    ? t("upd.englishOnly", "English only — this release was published without Chinese notes.")
    : "";
  const body = document.getElementById("updNotesBody");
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
  if (typeof dlg.showModal === "function") dlg.showModal();
  else dlg.setAttribute("open", "");
}

function closeUpdateNotes() {
  const dlg = document.getElementById("updNotes");
  if (!dlg) return;
  if (typeof dlg.close === "function" && dlg.open) dlg.close();
  else dlg.removeAttribute("open");
}

/* Closing the banner means "do not show me THIS release again" — so it is
   written down (one version string in settings), not remembered by a tab.
   A refused or keyless write still hides it for this session and says why it
   will be back: silence would look like it worked. */
async function updDismiss() {
  const latest = versionData && versionData.latest ? String(versionData.latest) : "";
  closeUpdateNotes();
  if (!latest) { const b = document.getElementById("updateBanner"); if (b) b.hidden = true; return; }
  updDismissedNow = latest;
  renderVersion();
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) return;
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ update: { dismissed: latest } }) });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      const why = (body.details || [body.error || "HTTP " + res.status])
        .map(x => String(x)).join("; ");
      updToast(t("upd.dismissFail", "hidden for now — this console could not save the choice, so it will show again next time: {e}")
        .replace("{e}", why.slice(0, 120)), true);
      return;
    }
    settings.update = Object.assign({}, settings.update || {}, { dismissed: latest });
  } catch (e) {
    updToast(t("upd.dismissFail", "hidden for now — this console could not save the choice, so it will show again next time: {e}")
      .replace("{e}", String(e).slice(0, 120)), true);
  }
}

/* ------------------------------------------- update check / apply (0.5.40) --
   Three honest check outcomes: latest / update available / check failed
   (offline or manifest error, reported verbatim). Apply runs detached on the
   server — the console WILL restart mid-apply, so poll failures during that
   window mean "still applying, keep waiting", and the 120s timeout says so
   instead of pretending success. */
const actSleep = ms => new Promise(r => setTimeout(r, ms));

function updToast(text, isErr) {
  const el = document.getElementById("updToast");
  if (!el) return;
  el.textContent = text;
  el.style.borderLeftColor = isErr ? "var(--red)" : "var(--blue)";
  el.style.color = isErr ? "var(--red)" : "var(--navy)";
  el.hidden = false;
  clearTimeout(updToastTimer);
  updToastTimer = setTimeout(() => { el.hidden = true; }, 8000);
}

async function updateCheck() {
  const btn = document.getElementById("updateCheckBtn");
  if (btn) btn.disabled = true;
  try {
    const res = await fetch("/api/version?fresh=1");
    if (!res.ok) throw new Error("HTTP " + res.status);
    const d = await res.json();
    if (!d || typeof d !== "object") throw new Error("bad payload");
    versionData = d;
    renderVersion();
    if (versionData.update_available === true) {
      updToast(t("upd.text", "UPDATE v{v} AVAILABLE")
        .replace("{v}", String(versionData.latest || "")), false);
    } else if (versionData.update_available === false) {
      updToast(t("upd.latest", "checked — you are up to date (v{v})")
        .replace("{v}", String(versionData.installed || "")), false);
    } else {
      updToast(t("upd.checkFail", "update check failed: {e}")
        .replace("{e}", String(versionData.error || "unknown error")), true);
    }
  } catch (e) {
    updToast(t("upd.checkFail", "update check failed: {e}")
      .replace("{e}", String(e).slice(0, 120)), true);
  } finally {
    if (btn) btn.disabled = false;
  }
}

// Car HUB-17: the folder install's one road. The server queues the work and
// answers at once (a 131 MB download is not a request), so success is not the
// reply — it is `GET /api/version.staged` showing a folder for this version.
let updStaging = false;
let updStageTimer = null;

// Car HUB-20: how far along the download is, when the download says so.
// Three sentences and never a fourth: a known size gets a percentage, an
// unknown size gets the BYTES (a percentage with no denominator would be an
// invented number), and nothing measured keeps the original "this can take a
// few minutes" sentence instead of a fake 0%.
function stageMb(n) { return (n / 1048576).toFixed(1); }
function stageSentence(st) {
  const done = st && typeof st.bytes === "number" ? st.bytes : null;
  const total = st && typeof st.total === "number" && st.total > 0 ? st.total : null;
  if (done === null) {
    return t("upd.staging", "preparing the new folder — downloading it and moving your things across; this can take a few minutes. Keep this page open.");
  }
  if (total === null) {
    return t("upd.stageBytes", "downloading the new folder — {done} MB so far; this release does not say how big it is.").replace("{done}", stageMb(done));
  }
  const p = Math.min(100, Math.round(done * 100 / total));
  return t("upd.stagePct", "downloading the new folder — {done} of {total} MB ({pct}%)").replace("{done}", stageMb(done)).replace("{total}", stageMb(total)).replace("{pct}", String(p));
}

async function updateStage() {
  if (updStaging || updApplying) return;
  if (!versionData || versionData.update_available !== true) return;
  if (versionData.self_update !== false) return;
  updStaging = true;
  renderVersion();
  updToast(t("upd.staging", "preparing the new folder — downloading it and moving your things across; this can take a few minutes. Keep this page open."), false);
  try {
    const res = await fetch("/api/update/stage", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 Authorization: "Bearer " + (localStorage.getItem("aidog_token") || "") },
      body: "{}",
    });
    if (!res.ok) throw new Error("HTTP " + res.status);
  } catch (e) {
    updStaging = false;
    renderVersion();
    updToast(t("upd.stageFail", "the new folder could not be prepared — open the download page and take it by hand."), true);
    return;
  }
  // Poll the version read until the console reports an outcome. There is no
  // client-side deadline: a real 20 MB download took six minutes on a Mac whose
  // github.com is blocked, and a deadline would have called that failure while
  // it was working. The server owns the verdict (`staging` while the child
  // lives, `staged.state`) — the page only reports it.
  const want = versionData.latest;
  clearInterval(updStageTimer);
  updStageTimer = setInterval(async () => {
    try {
      const doc = await fetch("/api/version").then(r => r.json());
      versionData = doc;
      if (doc.staging) updToast(stageSentence(doc.staging), false);
      const done = doc.staged && doc.staged.version === want &&
        doc.staged.state !== "failed";
      if (done) {
        clearInterval(updStageTimer);
        updStaging = false;
        renderVersion();
        updToast(t("upd.stageDone", "ready: {dir}").replace("{dir}", String(doc.staged.dir)) + " — " +
          t("upd.stageNext", "close this window, then start the new folder (Start AiDog). Your memory, sessions and keys are already in it."), false);
        return;
      }
      if (doc.staged && doc.staged.state === "failed") {
        clearInterval(updStageTimer);
        updStaging = false;
        renderVersion();
        updToast(t("upd.stageFail", "the new folder could not be prepared — open the download page and take it by hand."), true);
        return;
      }
      if (!doc.staging) {
        // nothing is running and nothing was produced: the child died
        clearInterval(updStageTimer);
        updStaging = false;
        renderVersion();
        updToast(t("upd.stageFail", "the new folder could not be prepared — open the download page and take it by hand."), true);
      }
    } catch (e) { /* keep waiting */ }
  }, 3000);
}

async function updateApply() {
  if (updApplying) return;
  if (!versionData || versionData.update_available !== true) return;
  if (versionData.self_update === false) {
    // nothing to attempt: say the same sentence the server would print
    updToast(t("upd.folderHint", "a portable install is a plain folder with no git history. Download the newest folder, then copy state/ and secrets.env out of this one into it — your memory, settings and keys travel that way."), true);
    return;
  }
  if (!window.confirm(t("upd.confirm",
      "Apply the update now? Services restart during the upgrade."))) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    updToast(t("save.needToken", "token required"), true);
    return;
  }
  const btn = document.getElementById("updateApplyBtn");
  updApplying = true;
  renderVersion();            // APPLY hides itself while the apply runs
  updToast(t("upd.applying",
    "applying update — the console may restart while it runs; keep this page open"), false);
  const done = () => {
    updApplying = false;
    if (btn) btn.disabled = false;
    renderVersion();
  };
  try {
    const res = await fetch("/api/update/apply", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({}),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) {
      updToast(badTokenText(), true);
      done(); return;
    }
    if (!res.ok) {
      const err = (body && (body.error || (Array.isArray(body.details) &&
        body.details.join("; ")))) || ("HTTP " + res.status);
      updToast(t("upd.applyFail", "apply failed: {e}")
        .replace("{e}", String(err)), true);
      done(); return;
    }
  } catch (e) {
    updToast(t("upd.applyFail", "apply failed: {e}")
      .replace("{e}", String(e).slice(0, 120)), true);
    done(); return;
  }
  // queued: poll a fresh version read every 3s for up to 120s. The console
  // dying mid-apply is the designed behaviour — every failed fetch here is
  // "still applying", never an error.
  const from = String((versionData && versionData.installed) || "");
  const deadline = Date.now() + 120000;
  while (Date.now() < deadline) {
    await actSleep(3000);
    let d = null;
    try {
      const r = await fetch("/api/version?fresh=1");
      if (r.ok) d = await r.json();
    } catch (e) { d = null; }      // console restarting — keep waiting
    if (d && typeof d === "object" &&
        (String(d.installed || "") || "") !== "" &&
        (from ? String(d.installed) !== from : d.update_available === false)) {
      versionData = d;
      updToast(t("upd.applied", "update applied — v{v} is running")
        .replace("{v}", String(d.installed)), false);
      done(); return;
    }
  }
  updToast(t("upd.applyUnknown",
    "the update never reported back — check data/update_apply.log or the terminal"), true);
  done();
}

/* -------------------------------------------------------------- settings -- */
async function loadSettings() {
  try {
    const s = await fetch("/api/settings").then(r => r.json());
    settings = Object.assign(settings, s);
    // Car ANNOUNCE-1: the banner's gate (settings.update.dismissed) can land
    // AFTER the version read, so the decision is re-made once the stored word
    // is known — otherwise a dismissed release flashes on every load.
    if (versionData) renderVersion();
    // The pipeline's nav entry follows its switch wherever the settings
    // were loaded from (boot, save, another view) — one rule, one place.
    if (settings.pipeline && typeof settings.pipeline === "object") {
      pipeCfg = settings.pipeline;
    }
    applyPipeNav();
    document.getElementById("soundToggle").setAttribute("aria-pressed", String(!!settings.sound));
    const vol = document.getElementById("voiceVol");
    if (vol) vol.value = String(settings.voice_volume ?? 80);
    const curSel = document.getElementById("curSelect");
    if (curSel) curSel.value = settings.currency || "USD";
    const fxIn = document.getElementById("fxInput");
    if (fxIn) fxIn.value = String(settings.fx_rate ?? 0);
    const myc = settings.mycore || {};
    const mycModel = document.getElementById("mycModel");
    if (mycModel) mycModel.value = myc.model || "";
    const mycUrl = document.getElementById("mycUrl");
    if (mycUrl) mycUrl.value = myc.base_url || "";
    const med = settings.media || {};
    // car VOICE-2: three ear settings. `auto` is a real option now (it was the
    // server default all along, but the dropdown could not represent it, so a
    // save silently pinned tiny/base).
    const sttEng = document.getElementById("sttEngine");
    if (sttEng) sttEng.value = med.stt_engine || "auto";
    const sttSel = document.getElementById("sttModel");
    if (sttSel) sttSel.value = med.stt_model || "auto";
    const sttLang = document.getElementById("sttLanguage");
    if (sttLang) sttLang.value = med.stt_language || "auto";
    const engSel = document.getElementById("ttsEngine");
    if (engSel) engSel.value = med.tts_engine || "edge";
    const setField = (id, val) => {
      const el = document.getElementById(id);
      if (el) el.value = val == null ? "" : String(val);
    };
    setField("imgBaseUrl", med.image_base_url);
    setField("imgModelName", med.image_model);
    setField("ttsBaseUrl", med.tts_base_url);
    setField("ttsModelName", med.tts_model);
    setField("wakePhrases", Array.isArray(med.wake_phrases)
      ? med.wake_phrases.join(", ") : "");
    document.getElementById("alertSelect").value = settings.alert_preview || "off";
    // car C: refresh_sec is a free int (5..300) but this control is a fixed
    // <select> — a value applied OUTSIDE the form (an approved agent plan)
    // must stay REPRESENTABLE, else the repaint blanks the select and the
    // next manual save ships null. Add the missing option; never blank it.
    const rsSel = document.getElementById("refreshSelect");
    if (rsSel) {
      const rsVal = String(settings.refresh_sec || 10);
      if (![].some.call(rsSel.options, o => o.value === rsVal)) {
        const opt = document.createElement("option");
        opt.value = rsVal;
        opt.textContent = rsVal + "s";
        rsSel.appendChild(opt);
      }
      rsSel.value = rsVal;
    }
    const stored = localStorage.getItem(LANG_KEY);
    // An explicit ?lang= view override wins over the saved setting for this
    // page view — otherwise the settings fetch races loadLang() and can flip
    // the UI back to the saved language after the pack already applied.
    if (!stored && !QS_LANG && settings.language && settings.language !== document.documentElement.lang) {
      loadLang(settings.language);
    }
    if (!settings.language) settings.language = document.documentElement.lang;
  } catch (e) { /* defaults stand */ }
  chatModelOptions();   // X7 picker follows whatever resolved (default at minimum)
  const tok = localStorage.getItem(TOKEN_KEY);
  if (tok) document.getElementById("tokenInput").value = "";
}

/* car AF-1: a refusal must land ON the field it refuses -------------------
   The server's `details` name settings KEYS ("mycore.base_url: must start
   with http"). Until this car the sentence appeared in one status line and
   the offending input stayed unmarked, so a screen reader user tabbing to it
   heard nothing about the error. This table is the ONLY place a key becomes
   a control: a key with no control (a block its own card owns) marks
   nothing, because a red box around the wrong input is worse than no box.
   Pattern, not substring: `mycore.model` must not match `mycore.model_x`. */
const FIELD_ERROR_KEYS = [
  ["mycore.decision.url", "decUrl"],
  ["mycore.decision.model", "decModel"],
  ["mycore.decision.router", "decRouter"],
  ["mycore.base_url", "mycUrl"],
  ["mycore.max_tokens", "mycMaxTokens"],
  ["mycore.context_dirs", "mycContextDirs"],
  ["mycore.max_rpm", "mycMaxRpm"],
  ["mycore.max_tpm", "mycMaxTpm"],
  ["mycore.timeout", "mycTimeout"],
  ["mycore.budget", "mycBudget"],
  ["mycore.effort", "mycEffort"],
  ["mycore.prune", "mycPrune"],
  ["mycore.shell", "mycShell"],
  ["mycore.rotation", "mycRotation"],
  ["mycore.upstreams", "mycUpstreams"],
  ["mycore.mcp", "mycMcp"],
  ["mycore.model", "mycModel"],
  ["media.stt_engine", "sttEngine"],
  ["media.stt_model", "sttModel"],
  ["media.stt_language", "sttLanguage"],
  ["media.tts_engine", "ttsEngine"],
  ["media.image_base_url", "imgBaseUrl"],
  ["media.image_model", "imgModelName"],
  ["media.tts_base_url", "ttsBaseUrl"],
  ["media.tts_model", "ttsModelName"],
  ["media.wake_phrases", "wakePhrases"],
  ["usage.metrics_url", "usageMetricsUrl"],
  ["usage.pricing_config", "usagePricingCfg"],
  ["refresh_sec", "refreshSelect"],
  ["voice_volume", "voiceVol"],
  ["alert_preview", "alertSelect"],
  ["currency", "curSelect"],
  ["fx_rate", "fxInput"],
  ["region", "regionSel"],
].map(([key, id]) => [
  new RegExp("(^|[^A-Za-z0-9_.-])"
    + key.replace(/[.*+?^${}()|[\]\\]/g, "\\$&") + "(?![A-Za-z0-9_.-])"),
  id,
]);

/* The mark is ours and reversible: whatever `aria-describedby` the control
   already had is remembered and put back when the mark lifts. */
function clearFieldMark(el) {
  if (!el || !el.dataset || !el.dataset.afMark) return;
  el.removeAttribute("aria-invalid");
  const prev = el.dataset.afPrevDesc || "";
  if (prev) el.setAttribute("aria-describedby", prev);
  else el.removeAttribute("aria-describedby");
  delete el.dataset.afMark;
  delete el.dataset.afPrevDesc;
}

function clearFieldErrors() {
  document.querySelectorAll("[data-af-mark]").forEach(clearFieldMark);
}

function markFieldError(el) {
  if (!el || !el.dataset || el.dataset.afMark) return;
  el.dataset.afMark = "1";
  el.dataset.afPrevDesc = el.getAttribute("aria-describedby") || "";
  el.setAttribute("aria-invalid", "true");
  // the sentence that says WHY already lives on this card: the save status
  // row (role=status) carries the server's own detail, verbatim.
  el.setAttribute("aria-describedby", "saveState");
}

function markFieldErrors(details) {
  clearFieldErrors();
  const marked = [];
  (details || []).forEach(detail => {
    const text = String(detail == null ? "" : detail);
    if (!text) return;
    FIELD_ERROR_KEYS.forEach(([re, id]) => {
      if (!re.test(text)) return;
      const el = document.getElementById(id);
      if (!el) return;
      markFieldError(el);
      if (marked.indexOf(id) < 0) marked.push(id);
    });
  });
  return marked;
}

/* Typing into a marked field is the operator answering the refusal: the mark
   lifts on the first edit instead of waiting for the next save (capture, so
   the existing dirty-tracking listeners keep their own order). */
document.addEventListener("input", e => {
  const el = e && e.target;
  if (el && el.dataset && el.dataset.afMark) clearFieldMark(el);
}, true);

async function saveSettings() {
  const state = document.getElementById("saveState");
  const input = document.getElementById("tokenInput");
  // any non-success outcome below must leave nothing repaintable behind
  delete state.dataset.saveKind;
  delete state.dataset.restartHint;
  // car B (#17): lightweight CLIENT-side shape checks — instant feedback,
  // no round trip. The server stays the authority on every grammar rule
  // (its 400 detail still renders verbatim); this only catches the two
  // shapes a human can spot without a request: a non-http(s) URL in a
  // URL field.
  const urlBad = ["mycUrl", "imgBaseUrl", "ttsBaseUrl", "usageMetricsUrl",
                  "decUrl", "homeUrl"].find(id => {
    const el = document.getElementById(id);
    const v = el ? String(el.value || "").trim() : "";
    return v !== "" && !/^https?:\/\/\S+$/i.test(v);
  });
  if (urlBad) {
    const el = document.getElementById(urlBad);
    const row = el && el.closest(".ctl-row");
    const lab = row && row.querySelector("label");
    state.className = "save-state err";
    state.textContent = t("save.badUrl",
      "not a valid URL — expected http://… (check: {f})")
      .replace("{f}", lab ? lab.textContent.trim() : urlBad);
    clearFieldErrors();
    markFieldError(el);       // car AF-1: the box says which field it means
    return;
  }
  clearFieldErrors();         // car AF-1: a new attempt is a clean slate
  if (input.value) {
    // E2 hint fix: `aidog secrets shell-env` prints an `export WEB_TOKEN=…`
    // line — users paste it whole and 401. Unwrap that known prefix (and a
    // bare `WEB_TOKEN=` line from grep) instead of rejecting a right value;
    // anything else is stored verbatim.
    let pasted = input.value.trim();
    const m = pasted.match(/^(?:export\s+)?WEB_TOKEN\s*=\s*(.*)$/);
    if (m && m[1].trim()) pasted = m[1].trim();
    // shell-env quotes values via shlex — drop a matching pair of quotes
    if (pasted.length > 1 &&
        ((pasted[0] === "\x27" && pasted[pasted.length - 1] === "\x27") ||
         (pasted[0] === '"' && pasted[pasted.length - 1] === '"'))) {
      pasted = pasted.slice(1, -1);
    }
    localStorage.setItem(TOKEN_KEY, pasted);
    chatTokenHint();       // A-6: the door goes away the moment a token exists
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  /* 0.5.122: the reply language is a SHARED choice (bot + console), so a save
     only states it when the operator actually PICKED one in this browser —
     `settings.language` is what the server reported on load. Posting it
     unconditionally let a stale tab (or any unrelated save) push its own
     language over a choice made on the phone in the meantime. */
  const uiLang = document.documentElement.lang;
  const langPicked = !settings || settings.language !== uiLang;
  const payload = {
    refresh_sec: parseInt(document.getElementById("refreshSelect").value, 10),
    sound: document.getElementById("soundToggle").getAttribute("aria-pressed") === "true",
    voice_volume: parseInt(document.getElementById("voiceVol").value, 10) || 0,
    currency: (document.getElementById("curSelect") || {}).value || "USD",
    fx_rate: parseFloat((document.getElementById("fxInput") || {}).value) || 0,
    mycore: {
      model: ((document.getElementById("mycModel") || {}).value || "").trim() || DEFAULT_KERNEL_MODEL,
      base_url: ((document.getElementById("mycUrl") || {}).value || "").trim() || "http://127.0.0.1:3460/v1",
    },
    media: {
      stt_engine: (document.getElementById("sttEngine") || {}).value || "auto",
      stt_model: (document.getElementById("sttModel") || {}).value || "auto",
      stt_language: (document.getElementById("sttLanguage") || {}).value || "auto",
      tts_engine: (document.getElementById("ttsEngine") || {}).value || "edge",
      image_base_url: ((document.getElementById("imgBaseUrl") || {}).value || "").trim(),
      image_model: ((document.getElementById("imgModelName") || {}).value || "").trim(),
      tts_base_url: ((document.getElementById("ttsBaseUrl") || {}).value || "").trim(),
      tts_model: ((document.getElementById("ttsModelName") || {}).value || "").trim(),
      wake_phrases: ((document.getElementById("wakePhrases") || {}).value || "")
        .split(",").map(s => s.trim()).filter(s => s.length > 0).slice(0, 3),
    },
    alert_preview: document.getElementById("alertSelect").value,
  };
  if (langPicked) payload.language = uiLang;
  // model UX car: was this save allowed to change the mycore block? The
  // block always JOINS the payload (model/base_url ride every save), so the
  // post-save endpoint check below fires on a real mycore edit — not on
  // every unrelated save (a directory read the operator did not ask for).
  const preMy = (settings.mycore && typeof settings.mycore === "object")
    ? settings.mycore : {};
  const mycoreTouched = mycDirty || epDirty ||
    payloadMycoreDiffers(payload, preMy);
  // --- car B1: blocks the operator actually edited join the payload here.
  //     Nothing is ever added for a clean block, so the legacy 16-key
  //     payload above keeps its exact behavior. Credential values never
  //     enter this document. ---
  if (usageDirty) {
    payload.usage = {
      metrics_url: ((document.getElementById("usageMetricsUrl") || {}).value || "").trim(),
      pricing_config: ((document.getElementById("usagePricingCfg") || {}).value || "").trim(),
      log_dir: ((document.getElementById("usageLogDir") || {}).value || "").trim(),
    };
    // v0.5.55: self-metered price table — the textarea holds JSON; an
    // unparseable value is sent as-is so the SERVER's grammar refusal
    // ("usage.model_pricing: ...") reaches the save row verbatim instead of
    // being silently dropped or half-parsed here.
    const prEl = document.getElementById("usageModelPricing");
    if (prEl) {
      const raw = String(prEl.value || "").trim();
      if (!raw) {
        payload.usage.model_pricing = {};
      } else {
        try { payload.usage.model_pricing = JSON.parse(raw); }
        catch (e) { payload.usage.model_pricing = raw; }
      }
    }
  }
  const mycExtra = mycoreExtraPayload();
  if (mycExtra) Object.assign(payload.mycore, mycExtra);
  // keys the chat service reads ONCE at start: editing them needs a restart
  // (a models/budget edit is live and never raises mycRestartDirty)
  const needSvcRestart = !!(mycRestartDirty ||
    (toolsDirty && Object.prototype.hasOwnProperty.call(payload.mycore, "tools_off")));
  if (chanDirty) payload.channels = channelsPayload();
  // car 6: a half-edited bridge block joins the save like every other block
  if (bridgeDirty) payload.bridge = bridgePayload();
  // car H: the outbound proxy card rides the same dirty-block contract
  if (proxyDirty) payload.outbound_proxy = proxyPayload();
  // car 7 (D11): guardrails + obedience ride the same dirty-block contract.
  if (guardDirty) {
    payload.guardrails = {
      usd_day: parseFloat((document.getElementById("grUsdDay") || {}).value) || 0,
      token_day: parseInt((document.getElementById("grTokenDay") || {}).value, 10) || 0,
    };
  }
  if (obedDirty) {
    const lines = id => String((document.getElementById(id) || {}).value || "")
      .split("\n").map(s => s.trim()).filter(s => s.length > 0);
    payload.obedience = { rules: lines("obRules"), forbidden: lines("obForbidden") };
  }
  // Car B-3: the per-chat cap — the WHOLE mycore.leash block on every write,
  // so a sibling field can never be emptied by a partial save.
  if (teDirty) {
    const tob = id => !!(document.getElementById(id) || {}).checked;
    const teStored = (settings.mycore && typeof settings.mycore === "object"
      && settings.mycore.tokenecon && typeof settings.mycore.tokenecon === "object")
      ? settings.mycore.tokenecon : {};
    payload.mycore = payload.mycore || {};
    payload.mycore.tokenecon = {
      zero_token: tob("teZero"), digest: tob("teDigest"),
      lazy_tools: tob("teLazy"),
      lazy_min_tools: Number(teStored.lazy_min_tools) || 8,
      max_chars: Number(teStored.max_chars) || 140,
    };
  }
  if (chatDirty) {
    const capOn = document.getElementById("grChatEnabled");
    payload.mycore = payload.mycore || {};
    payload.mycore.leash = { chat_caps: {
      enabled: !!(capOn && capOn.checked),
      tokens_day: parseInt((document.getElementById("grChatTokensDay") || {}).value, 10) || 0,
      usd_day: parseFloat((document.getElementById("grChatUsdDay") || {}).value) || 0,
      exempt: String((document.getElementById("grChatExempt") || {}).value || "")
        .split("\n").map(s => s.trim()).filter(s => s.length > 0),
    } };
  }
  // D2 ledger: partial block on purpose — {enabled} only, the endpoint
  // (advanced, operator-edited in the file) survives the deep merge.
  if (ledDirty) {
    const ledTog = document.getElementById("ledToggle");
    payload.ledger = { enabled: !!(ledTog && ledTog.checked) };
  }
  // Car V-7a: one boolean, and only when the person touched it — an untouched
  // save must not re-assert a permission it never asked about.
  if (eyesDirty) {
    const eyTog = document.getElementById("eyesOn");
    payload.eyes = { enabled: !!(eyTog && eyTog.checked) };
  }
  // Car HOME-1: the address and the switch travel as the WHOLE block. The
  // bound (`max_entities`) has no control on this card, and a save that sent
  // only the two visible fields would silently reset a stored bound to the
  // default — the same shadow-write shape the HUB-2 card was fixed for.
  if (homeDirty) {
    const hTog = document.getElementById("homeOn");
    const hUrl = document.getElementById("homeUrl");
    payload.home = {
      enabled: !!(hTog && hTog.checked),
      base_url: String((hUrl && hUrl.value) || "").trim(),
      max_entities: Number(homeMaxEntities) || 60,
    };
  }
  // Car I (owner #16): feature-visibility region — one enum, never detected
  if (regionDirty) {
    const regSel = document.getElementById("regionSel");
    payload.region = { code: (regSel && regSel.value === "cn") ? "cn" : "global" };
  }
  // Discoverability car: the TG command menu — {enabled} always rides with
  // the block and `commands` is the CHECKED subset (empty = publish every
  // command, exactly the server grammar and the service read).
  if (bmDirty) {
    const bmOnEl = document.getElementById("bmEnabled");
    const bmCmds = Array.from(
      document.querySelectorAll("#bmCmdList input.bm-cmd"))
      .filter(cb => cb.checked).map(cb => cb.value);
    payload.botmenu = { enabled: !!(bmOnEl && bmOnEl.checked), commands: bmCmds };
  }
  const hookPatch = hooksPayload();
  if (hookPatch) payload.hooks = hookPatch;
  const hookMsg = document.getElementById("hookMsg");
  const chanMsg = document.getElementById("chanMsg");
  const bridgeMsg = document.getElementById("bridgeMsg");
  const ledMsgClear = document.getElementById("ledMsg");
  if (hookMsg) { hookMsg.className = "save-state"; hookMsg.textContent = ""; }
  if (chanMsg) { chanMsg.className = "save-state"; chanMsg.textContent = ""; }
  if (bridgeMsg) { bridgeMsg.className = "save-state"; bridgeMsg.textContent = ""; }
  if (ledMsgClear) { ledMsgClear.className = "save-state"; ledMsgClear.textContent = ""; }
  const regionMsgClear = document.getElementById("regionMsg");
  if (regionMsgClear) { regionMsgClear.className = "save-state"; regionMsgClear.textContent = ""; }
  const bmMsgClear = document.getElementById("bmMsg");
  if (bmMsgClear) { bmMsgClear.className = "save-state"; bmMsgClear.textContent = ""; }
  if (!token) {
    state.className = "save-state err";
    state.textContent = t("save.needToken", "token required");
    return;
  }
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + token },
      body: JSON.stringify(payload),
    });
    if (res.status === 401) {
      state.className = "save-state err";
      state.textContent = badTokenText();
      clearFieldErrors();      // car AF-1: a refused token refuses no field
      return;
    }
    const body = await res.json();
    if (!res.ok) {
      // the whole write is all-or-nothing: show EVERY server detail verbatim
      // (they name keys / slots / grammar reasons — never a value), and mirror
      // the block-owned details into their own status line.
      const details = Array.isArray(body.details) ? body.details : [];
      state.className = "save-state err";
      state.textContent = details.length ? details.join("; ")
        : (body.error || "error");
      // car AF-1: the sentence is the reason; the mark is the address.
      markFieldErrors(details);
      const hookErrs = details.filter(d => String(d).includes("hooks"));
      const chanErrs = details.filter(d => String(d).includes("channels"));
      const bridgeErrs = details.filter(d => String(d).includes("bridge"));
      if (hookMsg && hookErrs.length) {
        hookMsg.className = "save-state err";
        hookMsg.textContent = hookErrs.join("; ");
      }
      if (chanMsg && chanErrs.length) {
        chanMsg.className = "save-state err";
        chanMsg.textContent = chanErrs.join("; ");
      }
      if (bridgeMsg && bridgeErrs.length) {
        bridgeMsg.className = "save-state err";
        bridgeMsg.textContent = bridgeErrs.join("; ");
      }
      const grErrs = details.filter(d => String(d).includes("guardrails"));
      const obErrs = details.filter(d => String(d).includes("obedience"));
      const grMsg = document.getElementById("grMsg");
      const obMsg = document.getElementById("obMsg");
      const ledMsg = document.getElementById("ledMsg");
      if (grMsg && grErrs.length) {
        grMsg.className = "save-state err";
        grMsg.textContent = grErrs.join("; ");
      }
      if (ledMsg) {
        const ledErrs = details.filter(d => String(d).includes("ledger"));
        if (ledErrs.length) {
          ledMsg.className = "save-state err";
          ledMsg.textContent = ledErrs.join("; ");
        }
      }
      const regionMsg = document.getElementById("regionMsg");
      if (regionMsg) {
        const regErrs = details.filter(d => String(d).includes("region"));
        if (regErrs.length) {
          regionMsg.className = "save-state err";
          regionMsg.textContent = regErrs.join("; ");
        }
      }
      const bmMsg = document.getElementById("bmMsg");
      if (bmMsg) {
        const bmErrs = details.filter(d => String(d).includes("botmenu"));
        if (bmErrs.length) {
          bmMsg.className = "save-state err";
          bmMsg.textContent = bmErrs.join("; ");
        }
      }
      const homeMsg = document.getElementById("homeMsg");
      if (homeMsg) {
        const hErrs = details.filter(d => /\bhome\b/.test(String(d)));
        if (hErrs.length) {
          homeMsg.className = "save-state err";
          homeMsg.textContent = hErrs.join("; ");
        }
      }
      if (obMsg && obErrs.length) {
        obMsg.className = "save-state err";
        obMsg.textContent = obErrs.join("; ");
      }
      return;
    }
    // P2-⑧ (audit): the write answer's `settings` is the SAME projection
    // GET /api/settings returns — the merge below replaces the top level,
    // so a projected document must keep every key. The projection only
    // rewrites the SHAPE of sensitive values (query/header -> `<redacted>`)
    // and adds its marker keys; no field is ever dropped, and a later save
    // ships the sentinel back where the server restores the stored value.
    settings = Object.assign(settings, body.settings || payload);
    // model picker freshness (owner 2026-11-13): a save refreshes the chat
    // card's model dropdown from the just-saved document — no reload needed.
    chatModelOptions();
    // restart-to-apply semantics (activation car): a save that touched the
    // registry-at-start mycore keys says so in the save row — the button
    // lives in the Overview activation card.
    let okText = body.changed ? t("save.ok", "saved ✓") : t("save.same", "no change ✓");
    if (needSvcRestart) {
      okText += " · " + t("ctl.restartSvcHint",
        "restart the chat service to apply — button in Overview");
    }
    state.className = "save-state";
    state.textContent = okText;
    // remembered so a language switch can repaint this row (settingsRelang)
    state.dataset.saveKind = body.changed ? "ok" : "same";
    if (needSvcRestart) state.dataset.restartHint = "1";
    else delete state.dataset.restartHint;
    input.value = "";
    // accepted -> the form is the source of truth again: clear the dirty
    // marks and re-read the rows the server normalized (hooks/channels/tools).
    chanDirty = false; usageDirty = false; mycDirty = false;
    mycRestartDirty = false;
    bridgeDirty = false;
    proxyDirty = false;
    guardDirty = false; obedDirty = false;
    chatDirty = false;
    chanBridgeDirty = false;
    ledDirty = false;
    regionDirty = false;
    bmDirty = false;
    if (payload.ledger) loadLedgerStatus();
    if (payload.home) {
      homeDirty = false;
      const hm = document.getElementById("homeMsg");
      if (hm) { hm.className = "save-state"; hm.textContent = ""; }
      loadHomeStatus();              // the address just changed: read again
      loadHomePlans();               // and the queue belongs to that house
    }
    if (payload.region) {
      const rm = document.getElementById("regionMsg");
      if (rm) { rm.className = "save-state"; rm.textContent = ""; }
      applyRegion();                 // engine repaints the tier immediately
    }
    if (payload.botmenu) {
      const bmm = document.getElementById("bmMsg");
      if (bmm) { bmm.className = "save-state"; bmm.textContent = ""; }
    }
    // v0.5.55: the endpoint manager re-reads the server-normalized chain
    // (source/rows/presence may all have changed) and drops its edit flag.
    epDirty = false;
    loadEndpoints();
    if (hookPatch) { hookDirty.clear(); renderHooks(); }
    if (payload.channels) { renderChannels(); loadChanStatus(); }
    if (payload.bridge) { bridgePrefill(); loadBridgeStatus(); }
    if (payload.outbound_proxy) proxyPrefill();
    if (toolsDirty) { toolsDirty = false; renderToolsOff(); }
    beep(880, 0.06);
    scheduleRefresh();
    refreshUsage();            // currency/fx may have changed (server cache cleared)
    refreshSelf();             // v0.5.55: pricing table may have changed
    refreshCaps();             // tools_off / shell / env flags may have changed
    refreshControl();          // car 7: guardrails/obedience blocks may have changed
    // model UX car: a save that could move the mycore block re-reads the
    // endpoint directory once (zero tokens) and SPEAKS UP when the kernel
    // model is not in it — the chat would 404 otherwise.
    if (mycoreTouched) verifyKernelModel();
  } catch (e) {
    state.className = "save-state err";
    state.textContent = String(e).slice(0, 50);
  }
}

/* ------------------------------------------- settings panels (car B1) --
   Frontend coverage car, lane B1: the console faces for the remaining
   settings blocks (usage paths, mycore extras, channel adapters, event
   hooks) plus the runtime credential-slot editor.
   Hard rules carried in this section:
     - a credential VALUE never leaves its password input: it is never
       copied into another node, attribute, log line or payload — the
       status line shows slot name + length only, and SET clears the
       input immediately;
     - every panel is fail-soft: an endpoint this build does not have
       (404 / network / shape) degrades to an honest "unavailable" note,
       never to a fake state;
     - only blocks the operator actually edited join the save payload;
       the legacy 16-key payload above is built exactly as before. */
/* Server event ids: data, never translated. Kept in lockstep with
   mycore/hooks.py::EVENTS (8 events — mission_tick landed in the server in
   car 3; fleet landed in need-B P0, fired once per turn that dispatched
   sub-agent clones and the split receipt was delivered). */
const HOOK_EVENTS = ["turn_start", "turn_end", "tool_call", "compact",
                     "cron_fire", "error", "mission_tick", "fleet"];
/* JS mirror of web/server.py::_CHANNEL_SCHEMA (9 routes): [field, kind]
   kinds: bool = checkbox · list = comma-separated strings ·
          port = integer 1..65535 · str = single-line string */
const CHAN_SCHEMA = {
  discord: [["enabled", "bool"], ["allow", "list"], ["channel_ids", "list"]],
  slack: [["enabled", "bool"], ["allow", "list"], ["channel_ids", "list"]],
  email: [["enabled", "bool"], ["allow", "list"], ["to", "str"],
          ["from", "str"], ["smtp_host", "str"], ["smtp_port", "port"],
          ["smtp_ssl", "bool"], ["imap_host", "str"], ["imap_port", "port"]],
  webhook: [["enabled", "bool"], ["url", "str"]],
  dingtalk: [["enabled", "bool"]],
  feishu: [["enabled", "bool"], ["allow", "list"], ["chat_ids", "list"]],
  wechat: [["enabled", "bool"]],
  whatsapp: [["enabled", "bool"], ["phone_number_id", "str"]],
  signal: [["enabled", "bool"], ["url", "str"], ["allow", "list"]],
};
const CHAN_FIELD_KEYS = {
  enabled: "chan.enabled", allow: "chan.allow", channel_ids: "chan.channelIds",
  chat_ids: "chan.chatIds", to: "chan.to", from: "chan.from",
  smtp_host: "chan.smtpHost", smtp_port: "chan.smtpPort",
  smtp_ssl: "chan.smtpSsl", imap_host: "chan.imapHost",
  imap_port: "chan.imapPort", url: "chan.url",
  phone_number_id: "chan.phoneId",
};
/* The same key name can mean two different things on two routes: `url` is the
   webhook's receiver address on `webhook` and the local daemon's base address
   on `signal`. Labelling the second one "Webhook URL" is a false statement on
   the row (car X-2 caught it in a screenshot), so the route wins when it has
   its own word. */
const CHAN_ROUTE_FIELD_KEYS = {
  "signal.url": "chan.signalUrl",
};
const CRED_GROUPS = ["core", "gateway", "web3", "channels", "media",
                     "connectors", "backup"];
const CRED_HINTS = {
  unavailable: ["cred.unavailable",
    "credential slots unavailable — this build has no GET /api/secrets"],
  readOnly: ["cred.readOnly",
    "read-only: no access token on this machine — set WEB_TOKEN in secrets.env"],
  needToken: ["cred.needToken",
    "access token required — set it in Access"],
  // E2: a locked store is the ROOT cause — it outranks readOnly/needToken
  // (slots read as empty and every write is refused until source A returns).
  locked: ["cred.locked",
    "store locked — secrets.env is encrypted and the passphrase is unavailable; slots read as empty and writes are refused"],
};

let credsData = null;      // last GET /api/secrets payload (names/lengths only)
let credHintReason = "";   // "" | unavailable | readOnly | needToken
let chanStatusRows = [];   // GET /api/channels rows (name/enabled/configured/note)
let chanWebhookMeta = null;   // X8: top-level .webhook {url, secret_configured}
let chanDirty = false, usageDirty = false, mycDirty = false, toolsDirty = false;
// car 7 (D11): only the blocks the operator edited join the save payload.
let guardDirty = false, obedDirty = false;
// Car B-3: the per-chat cap block (mycore.leash) — same dirty-block contract,
// and it always writes the WHOLE block (a partial write would empty the
// siblings: the 2026-12-08 lesson).
let chatDirty = false;
// Car A-5 (token economy): the three switches write the WHOLE
// mycore.tokenecon block (a partial write would drop the two bounds).
let teDirty = false;
// D2 ledger car: the opt-out switch follows the same dirty-block contract.
let ledDirty = false, _ledgerWired = false;
// Car I (owner #16): the region select rides the same dirty-block contract
let regionDirty = false;
// Discoverability car: the TG command-menu block follows the same contract
// (only an edited block joins the save payload).
let bmDirty = false;
// activation car: only the keys the chat service reads AT START raise this
// flag (tools_off / mcp / shell / context_dirs) — a models/budget edit must
// never nag for a restart it does not need.
let mycRestartDirty = false;
const hookDirty = new Set();

/* ---------------------------------------------------------- credentials -- */
function credStatusText(slot) {
  const s = slot && typeof slot === "object" ? slot : {};
  const name = String(s.name || "");
  if (s.set && typeof s.length === "number") {
    return name + " · " + t("cred.st.chars", "{n} chars").replace("{n}", String(s.length));
  }
  if (s.set) return name + " · " + t("cred.st.set", "set");
  return name + " · " + t("cred.st.empty", "empty");
}

/* Car SEC-1: what protects secrets.env at rest, in the pack's words.

   The server sends a MEASURED kind (it is the only side that can stat the file
   or know the platform), and the console owns the sentence, because a sentence
   belongs to a language and a machine does not. Two of the five kinds are
   warnings — `os-acl` (Windows: the user account alone) and `world-readable` —
   and the warning is the whole point: a store that any program running as you
   can read must not look like one that nobody can.

   The fix is a COMMAND and this page is a READER: it copies, it never runs. */
const PROTECT_WORDS = {
  e2: ["store.why.e2", "Encrypted at rest — a copy of this file is useless without the passphrase file."],
  absent: ["store.why.absent", "There is no secrets.env yet; it appears the first time a key is saved."],
  "file-mode": ["store.why.fileMode", "Only your account can read this file (its permissions allow nobody else)."],
  "world-readable": ["store.why.world", "WARNING: other accounts on this machine can read this file."],
  "os-acl": ["store.why.osAcl", "WARNING: on Windows this file is protected only by your user account — any program running as you can read it, and file permissions cannot narrow that."],
  unknown: ["store.why.unknown", "This build could not measure what protects this file."],
};

function paintAccessProtect() {
  const box = document.getElementById("accessProtect");
  const door = document.getElementById("protectDoor");
  if (!box || !door) return;
  const store = (credsData && credsData.store) || null;
  const prot = (store && store.protection) || null;
  if (!prot || !prot.kind) { box.hidden = true; door.hidden = true; return; }
  const spec = PROTECT_WORDS[prot.kind] || PROTECT_WORDS.unknown;
  box.textContent = t(spec[0], spec[1]);
  box.hidden = false;
  box.classList.toggle("err", prot.kind === "os-acl"
    || prot.kind === "world-readable");
  const cmd = String(prot.advice || "");
  door.hidden = !cmd;
  const code = document.getElementById("protectCmd");
  if (code && cmd && code.textContent !== cmd) code.textContent = cmd;
  const msg = document.getElementById("protectMsg");
  if (msg && door.hidden) { msg.textContent = ""; msg.classList.remove("err"); }
}

async function protectCopy() {
  /* Same contract as the ears' door: one clipboard write, then a sentence that
     says what happened, with the select-and-copy fallback for a page that has
     no clipboard at all. */
  const code = document.getElementById("protectCmd");
  const text = code ? String(code.textContent || "").trim() : "";
  const msg = document.getElementById("protectMsg");
  if (!msg || !text) return;
  msg.classList.remove("err");
  let ok = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      ok = true;
    }
  } catch (e) { ok = false; }
  if (!ok) {
    try {
      const box = document.createElement("textarea");
      box.value = text;
      box.setAttribute("readonly", "");
      box.style.position = "fixed";
      box.style.left = "-9999px";
      document.body.appendChild(box);
      box.select();
      ok = document.execCommand ? document.execCommand("copy") : false;
      box.remove();
    } catch (e) { ok = false; }
  }
  msg.textContent = ok
    ? t("media.stt.copied", "Copied — paste it into a terminal and press Enter.")
    : t("media.stt.copyFail", "Copy failed — the command is right there; "
        + "select it and copy it yourself.");
  msg.classList.toggle("err", !ok);
}

function paintCredHint() {
  const hint = document.getElementById("credTokenHint");
  if (!hint) return;
  if (!credHintReason) { hint.hidden = true; hint.textContent = ""; return; }
  const spec = CRED_HINTS[credHintReason] || CRED_HINTS.needToken;
  hint.textContent = t(spec[0], spec[1]);
  hint.hidden = false;
}

/* Re-render the pure-data status lines ("NAME · set / empty / N chars")
   after a language switch — rows are built once, so their pack-driven words
   need an explicit repaint. Rows carrying an error keep their detail. Both
   credential containers are covered (Credentials card + the Telegram card). */
function repaintCredStatuses() {
  paintAccessProtect();       // SEC-1: the sentence is language, so it repaints
  if (!credsData || !Array.isArray(credsData.slots)) return;
  credsData.slots.forEach(slot => {
    if (!slot || !slot.name) return;
    document.querySelectorAll(`[data-slot="${slot.name}"]`).forEach(row => {
      const st = row.querySelector(".cred-status");
      if (!st || st.dataset.errDetail) return;
      st.textContent = credStatusText(slot) +
        (st.dataset.restartHint === "1"
          ? " · " + t("cred.restartHint", "restart the chat service to apply")
          : "");
    });
  });
}

function credErrDetail(st, detail) {
  st.dataset.errDetail = String(detail);
  st.className = "cred-status save-state err";
  st.textContent = t("cred.err", "error: ") + String(detail);
}

function credRow(slot, writable, labelKey) {
  const name = String(slot && slot.name ? slot.name : "");
  const wrap = document.createElement("div");
  wrap.dataset.slot = name;
  const row = document.createElement("div");
  row.className = "ctl-row token-row";
  row.style.marginTop = "6px";
  const label = document.createElement("label");
  if (labelKey) {                 // friendly label (Telegram card rows)
    label.dataset.i18n = labelKey;
    label.textContent = t(labelKey, name);
  } else {
    // car 5 (0.5.48): the Credentials card shows a PLAIN-LANGUAGE label; the
    // internal slot name moves to the hover title (and stays verbatim in the
    // server's 400 details, which are troubleshooting material). A slot the
    // packs do not know yet falls back to its name — honest, never invented.
    const slotKey = "cred.slot." + name;
    label.dataset.i18n = slotKey;
    label.textContent = dict[slotKey] !== undefined ? dict[slotKey] : name;
  }
  if (name) label.title = name;    // hover: the exact secrets.env slot name
  // 0.5.56 restyle: the row carries its own set/empty state for the CSS dot
  // (::before only — it never enters textContent, so every status-string
  // contract above is untouched).
  wrap.dataset.set = slot && slot.set ? "1" : "0";
  wrap.dataset.writable = writable ? "1" : "0";
  // stage 2 (0.5.56): edit-mode state machine. An EMPTY slot always opens in
  // the editing state (the box a Playwright fill() lands on must be visible);
  // a set slot opens in the read state and only EDIT reveals the controls.
  wrap.dataset.editing = !slot || !slot.set ? "1" : "0";
  row.appendChild(label);
  const st = document.createElement("div");
  st.className = "cred-status stat-note";
  st.textContent = credStatusText(slot);
  // 0.5.54: one VERIFY button per row (shape check everywhere, real remote
  // probe for the four slots that have one) + its own result line. The
  // result renders the server's reason word + expectation — never a value.
  const mk = (cls, key, fb, gated) => {
    const b = document.createElement("button");
    b.type = "button";
    b.className = "btn " + cls;
    b.dataset.i18n = key;
    b.textContent = t(key, fb);
    // EDIT / CANCEL only move the row's own state — they never write, so they
    // stay clickable on a read-only console (gated === false).
    if (gated !== false && !writable) b.disabled = true;
    return b;
  };
  // stage 2: the row's `...` menu. VERIFY lives inside it, so hiding the menu
  // can never touch .cred-vstat (that line shares the .cred-verify class).
  const moreWrap = document.createElement("div");
  moreWrap.className = "cred-more-wrap";
  const moreBtn = document.createElement("button");
  moreBtn.type = "button";
  moreBtn.className = "btn cred-more";
  moreBtn.dataset.i18nT = "cred.more";
  moreBtn.title = t("cred.more", "more actions");
  moreBtn.setAttribute("aria-label", t("cred.more", "more actions"));
  moreBtn.setAttribute("aria-haspopup", "true");
  moreBtn.setAttribute("aria-expanded", "false");
  moreBtn.textContent = "\u22ef";                       // horizontal ellipsis
  const menu = document.createElement("div");
  menu.className = "cred-menu";
  menu.hidden = true;
  menu.appendChild(mk("cred-verify", "cred.verify", "VERIFY"));
  moreWrap.appendChild(moreBtn);
  moreWrap.appendChild(menu);
  const vst = document.createElement("div");
  vst.className = "cred-vstat cred-verify stat-note";
  vst.hidden = true;
  if (name === "WEB_TOKEN") {
    // presence-only: the console never rewrites its own gate
    wrap.classList.add("cred-presence");   // opts out of the read-state auto margin
    st.style.marginLeft = "auto";
    row.appendChild(st);
    row.appendChild(moreWrap);
    wrap.appendChild(row);
    wrap.appendChild(vst);
    const note = document.createElement("div");
    note.className = "stat-note";
    note.dataset.i18n = "cred.rotateHint";
    note.textContent = t("cred.rotateHint",
      "WEB_TOKEN is presence-only here: rotate it by hand in secrets.env");
    wrap.appendChild(note);
    return wrap;
  }
  const input = document.createElement("input");
  input.type = "password";
  input.className = "cred-input";
  input.autocomplete = "new-password";
  input.maxLength = 4096;
  input.dataset.i18nPh = "cred.ph";
  input.placeholder = t("cred.ph", "value (never displayed back)");
  if (!writable) input.disabled = true;
  row.appendChild(input);
  row.appendChild(mk("cred-set", "cred.set", "SET"));
  const clearBtn = mk("cred-clear", "cred.clear", "CLEAR");
  // an unset slot has nothing to clear — the button states it (SET success
  // re-enables it below; CLEAR success disables it again).
  if (!slot || !slot.set) clearBtn.disabled = true;
  row.appendChild(clearBtn);
  row.appendChild(moreWrap);
  row.appendChild(mk("cred-edit", "cred.edit", "EDIT", false));
  row.appendChild(mk("cred-cancel", "cred.cancel", "CANCEL", false));
  wrap.appendChild(row);
  wrap.appendChild(st);
  wrap.appendChild(vst);
  return wrap;
}

function renderCreds(body) {
  const list = document.getElementById("credList");
  if (!list) return;
  const slots = Array.isArray(body.slots) ? body.slots : [];
  const writable = body.writable !== false;
  list.textContent = "";
  const buckets = CRED_GROUPS.map(g => [g, []]);
  slots.forEach(s => {
    if (!s || typeof s !== "object" || !s.name) return;
    const g = typeof s.group === "string" && s.group ? s.group : "core";
    // car 6 (D10): the Connections card owns its two provider slots, so this
    // card renders every OTHER group — one editor per slot, never two.
    if (g === "connections") return;
    const bucket = buckets.find(b => b[0] === g);
    if (bucket) bucket[1].push(s); else buckets.push([g, [s]]);
  });
  buckets.filter(b => b[1].length).forEach(([g, items]) => {
    const head = document.createElement("div");
    head.style.cssText =
      "font-size:var(--fs-sub);letter-spacing:.14em;color:var(--blue-ink);" +
      "margin-top:14px;text-transform:uppercase;";
    if (CRED_GROUPS.includes(g)) {
      head.dataset.i18n = "cred.group." + g;
      head.textContent = t("cred.group." + g, g.toUpperCase());
    } else {
      head.textContent = g;          // unknown group: raw name, no invented label
    }
    list.appendChild(head);
    items.forEach(s => list.appendChild(credRow(s, writable)));
  });
  associateSettingsLabels();
}

/* -------------------------------------------------- Telegram card (0.5.43) --
   The two TG slots rendered into #tgCredList by the SAME presence-only
   mechanism as the Credentials card (credRow / credWrite / wireCredList):
   status line, inline SET/CLEAR, zero value echo. Rows only render for
   slots the server actually reported — an absent row is an honest absence,
   never a guessed state. */
const TG_CARD_SLOTS = [
  ["MYCORE_TG_TOKEN", "act.item.tg_token", "act.hint.tg_token",
   "the bot's login token — set it under Credentials"],
  ["AIDOG_TG_ALLOWED_USERS", "act.item.tg_allowlist", "act.hint.tg_allowlist",
   "numeric Telegram user ids, comma separated — who may talk to the bot"],
];

function renderTgCreds(body) {
  const list = document.getElementById("tgCredList");
  if (!list) return;
  const slots = Array.isArray(body.slots) ? body.slots : [];
  const writable = body.writable !== false;
  list.textContent = "";
  let shown = 0;
  TG_CARD_SLOTS.forEach(([name, labelKey, hintKey, hintFb]) => {
    const slot = slots.find(s => s && s.name === name);
    if (!slot) return;            // not in the payload: hide, never invent
    list.appendChild(credRow(slot, writable, labelKey));
    const hint = document.createElement("div");
    hint.className = "stat-note";
    hint.style.marginTop = "2px";
    hint.dataset.i18n = hintKey;
    hint.textContent = t(hintKey, hintFb);
    list.appendChild(hint);
    shown++;
  });
  list.hidden = shown === 0;
  associateSettingsLabels();
}

/* ------------------------------------- Model card key row (model UX car) --
   The MODEL_API_KEY slot INLINE in the Model card, right under the endpoint
   field — the same presence-only credRow mechanism as the Credentials card
   (a value never round-trips; credWrite's `[data-slot=…]` sync keeps every
   copy of this row in step). This is the key runDiscover resolves when the
   probe field is left empty. */
const MODEL_CARD_SLOTS = [["MODEL_API_KEY", "myc.keyRow"]];

function renderModelKeyCreds(body) {
  const list = document.getElementById("modelKeyList");
  if (!list) return;
  const slots = Array.isArray(body.slots) ? body.slots : [];
  const writable = body.writable !== false;
  list.textContent = "";
  let shown = 0;
  MODEL_CARD_SLOTS.forEach(([name, labelKey]) => {
    const slot = slots.find(s => s && s.name === name);
    if (!slot) return;            // not in the payload: hide, never invent
    list.appendChild(credRow(slot, writable, labelKey));
    shown++;
  });
  list.hidden = shown === 0;
  associateSettingsLabels();
}

/* ------------------------------------------- Connections card (car 6) ------
   The two provider slots, each inside its own block so the scope checklist
   sits next to the credential it describes. Same presence-only credRow
   mechanism as Credentials: a value never round-trips, and a slot the server
   did not report simply does not render (an honest absence). */
const CONN_PROVIDERS = [
  ["CLOUDFLARE_API_TOKEN", "connListCF"],
  ["GITHUB_TOKEN", "connListGH"],
];

function renderConnections(body) {
  const slots = Array.isArray(body && body.slots) ? body.slots : [];
  const writable = !body || body.writable !== false;
  CONN_PROVIDERS.forEach(([name, id]) => {
    const box = document.getElementById(id);
    if (!box) return;
    box.textContent = "";
    const slot = slots.find(s => s && s.name === name);
    if (!slot) return;
    box.appendChild(credRow(slot, writable));
  });
  associateSettingsLabels();
}

/* One TEST button per provider: POST /api/slots/verify for that ONE slot,
   painted into that provider's own line with three honest colours —
   green = proven live, amber = inconclusive (the API could not be reached),
   red = rejected or wrong shape, and an unset slot stays neutral. The
   detail is the SERVER's wording; a value never appears here. */
const CONN_TESTS = [
  ["connTestCF", "CLOUDFLARE_API_TOKEN", "connTestCFOut"],
  ["connTestGH", "GITHUB_TOKEN", "connTestGHOut"],
];

async function connTest(btn, name, outId) {
  const out = document.getElementById(outId);
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const say = (text, cls) => {
    if (!out) return;
    out.hidden = false;
    out.className = "conn-test stat-note" + (cls ? " " + cls : "");
    out.textContent = text;
  };
  if (!token) {
    say(t("cred.needToken", "access token required — set it in Access"), "bad");
    return;
  }
  if (btn) btn.disabled = true;
  say(t("cred.verifying", "checking\u2026"), "");
  let res = null;
  try {
    res = await fetch("/api/slots/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ name: name }),
    });
  } catch (e) { res = null; }
  const doc = res ? await res.json().catch(() => ({})) : {};
  const row = doc && Array.isArray(doc.results) ? doc.results[0] : null;
  if (btn) btn.disabled = false;
  if (!row) {
    say(t("cred.verifyFail", "verification unavailable"), "bad");
    return;
  }
  if (row.ok === null) {
    say(t("conn.notSet", "not set — nothing to test"), "");
    return;
  }
  const detail = String(row.detail || row.reason || "");
  if (row.ok === true) { say("\u2713 " + detail, "ok"); return; }
  const soft = row.reason === "network" || row.reason === "upstream_error";
  say((soft ? "! " : "\u2717 ") + detail, soft ? "warn" : "bad");
}

/* --------------------------------------------------- bridge (car 6) -------
   The user-owned reverse proxy (line 5 / D9). Three independent ways to be
   OFF — the switch, an empty Worker URL and an empty allow-list — so the
   default is fail-closed without anyone having to remember it. The block is
   non-secret (a URL, host names, a number): credentials never enter it, and
   the DISABLE NOW button posts {enabled:false} ALONE so a kill switch can
   never be blocked by a half-typed field elsewhere on the card. */
let bridgeDirty = false;

function bridgeListValue(id) {
  const el = document.getElementById(id);
  if (!el) return [];
  return String(el.value || "").split(/[,;\r\n]/).map(s => s.trim())
    .filter(Boolean).slice(0, 32);
}

function bridgePayload() {
  const tog = document.getElementById("bridgeToggle");
  const raw = (document.getElementById("bridgeMaxBytes") || {}).value;
  const mb = parseInt(raw, 10);
  return {
    enabled: !!tog && tog.getAttribute("aria-pressed") === "true",
    worker_url: (((document.getElementById("bridgeUrl") || {}).value) || "").trim(),
    allow: bridgeListValue("bridgeAllow"),
    allow_auth: bridgeListValue("bridgeAuth"),
    max_bytes: Number.isFinite(mb) ? mb : 1048576,
  };
}

function bridgePrefill() {
  const b = (settings.bridge && typeof settings.bridge === "object")
    ? settings.bridge : {};
  const setF = (id, v) => {
    const el = document.getElementById(id);
    if (el) el.value = v == null ? "" : String(v);
  };
  setF("bridgeUrl", b.worker_url);
  setF("bridgeAllow", Array.isArray(b.allow) ? b.allow.join(", ") : "");
  setF("bridgeAuth", Array.isArray(b.allow_auth) ? b.allow_auth.join(", ") : "");
  setF("bridgeMaxBytes", b.max_bytes == null ? 1048576 : b.max_bytes);
  const tog = document.getElementById("bridgeToggle");
  if (tog) tog.setAttribute("aria-pressed",
                            b.enabled === true ? "true" : "false");
  bridgeDirty = false;
}

async function postBridge(partial, msgId) {
  const msg = document.getElementById(msgId);
  const say = (text, err) => {
    if (!msg) return;
    msg.className = "save-state" + (err ? " err" : "");
    msg.textContent = text;
  };
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    say(t("cred.needToken", "access token required — set it in Access"), true);
    return false;
  }
  say(t("br.working", "saving\u2026"), false);
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ bridge: partial }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      // all-or-nothing, like every other block: show the server's details
      // verbatim (they name keys and grammar reasons, never a value).
      const details = Array.isArray(body.details) ? body.details : [];
      say(details.length ? details.join("; ")
           : (body.error || ("HTTP " + res.status)), true);
      return false;
    }
    settings = Object.assign(settings, body.settings || {});
    bridgeDirty = false;
    say(body.changed === true ? t("save.ok", "saved \u2713")
                              : t("save.same", "no change \u2713"), false);
    // sync ONLY the switch from the server truth: the other fields stay as
    // the operator typed them (a kill switch must not discard an edit).
    const tog = document.getElementById("bridgeToggle");
    const stored = settings.bridge || {};
    if (tog) tog.setAttribute("aria-pressed",
                              stored.enabled === true ? "true" : "false");
    loadBridgeStatus();
    beep(880, 0.06);
    return true;
  } catch (e) {
    say(String(e).slice(0, 80), true);
    return false;
  }
}

async function bridgeKill() {
  const tog = document.getElementById("bridgeToggle");
  if (tog) tog.setAttribute("aria-pressed", "false");
  return postBridge({ enabled: false }, "bridgeMsg");
}

async function bridgeTemplate() {
  const pre = document.getElementById("brTemplate");
  const btn = document.getElementById("brTemplateShow");
  if (!pre) return;
  if (!pre.hidden) {
    pre.hidden = true;
    if (btn) btn.textContent = t("br.showTemplate", "SHOW TEMPLATE");
    return;
  }
  if (!pre.textContent) {
    try {
      const res = await fetch("/api/bridge/template");
      pre.textContent = res.ok ? await res.text()
        : t("br.templateMissing", "template unavailable");
    } catch (e) {
      pre.textContent = t("br.templateMissing", "template unavailable");
    }
  }
  pre.hidden = false;
  if (btn) btn.textContent = t("br.hideTemplate", "HIDE TEMPLATE");
}

async function loadBridgeStatus() {
  const box = document.getElementById("brAudit");
  const msg = document.getElementById("brStatusMsg");
  if (!box) return;
  let doc = null;
  try {
    const res = await fetch("/api/bridge/status");
    doc = res.ok ? await res.json() : null;
  } catch (e) { doc = null; }
  if (!doc) {
    box.textContent = "";
    if (msg) {
      msg.className = "save-state err";
      msg.textContent = t("br.statusFail", "bridge status unavailable");
    }
    return;
  }
  const rows = Array.isArray(doc.audit) ? doc.audit : [];
  box.textContent = "";
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "br-empty";
    empty.dataset.i18n = "br.auditEmpty";
    empty.textContent = t("br.auditEmpty", "no proxied request yet");
    box.appendChild(empty);
  } else {
    rows.slice().reverse().forEach(row => {
      const line = document.createElement("div");
      line.className = "br-line";
      const dot = document.createElement("span");
      const good = row && row.ok === true;
      dot.className = good ? "ok" : "bad";
      dot.textContent = good ? "\u25cf " : "\u2717 ";
      line.appendChild(dot);
      line.appendChild(document.createTextNode(
        (row && row.host ? row.host : "") +
        (row && row.path ? row.path : "") + " \u00b7 " +
        String((row && row.bytes) || 0) + "B" +
        (row && row.reason ? " \u00b7 " + row.reason : "")));
      box.appendChild(line);
    });
  }
  if (msg) {
    msg.className = "save-state";
    msg.textContent = doc.routing === true
      ? t("br.routing", "routing on \u00b7 newest first")
      : t("br.idle", "not routing — switch, Worker URL or allow-list is off");
  }
}

function wireBridge() {
  const once = (el, ev, fn) => {
    if (!el || el.dataset.wired) return;
    el.dataset.wired = "1";
    el.addEventListener(ev, fn);
  };
  once(document.getElementById("bridgeToggle"), "click", () => {
    const tog = document.getElementById("bridgeToggle");
    const on = tog.getAttribute("aria-pressed") === "true";
    tog.setAttribute("aria-pressed", on ? "false" : "true");
    bridgeDirty = true;
  });
  ["bridgeUrl", "bridgeAllow", "bridgeAuth", "bridgeMaxBytes"].forEach(id =>
    once(document.getElementById(id), "input", () => { bridgeDirty = true; }));
  once(document.getElementById("bridgeSave"), "click",
       () => postBridge(bridgePayload(), "bridgeMsg"));
  once(document.getElementById("bridgeKill"), "click", bridgeKill);
  once(document.getElementById("brTemplateShow"), "click", bridgeTemplate);
  once(document.getElementById("brAuditRefresh"), "click", loadBridgeStatus);
  CONN_TESTS.forEach(([btnId, name, outId]) =>
    once(document.getElementById(btnId), "click",
         () => connTest(document.getElementById(btnId), name, outId)));
}

/* --------------------------- car H (§3.4): outbound proxy card ------------
   Bridge-card posture: its OWN save button (TEST always reports the SAVED
   state, never a half-typed edit), a dirty flag that joins the global save
   exactly like the bridge's, and NO credential field — the auth lives in
   the AIDOG_PROXY_AUTH slot row (settings.json carries no credentials by
   design: the model-facing `settings get` reads that file). */
let proxyDirty = false;

function proxyPayload() {
  const tog = document.getElementById("proxyToggle");
  return {
    enabled: !!tog && tog.getAttribute("aria-pressed") === "true",
    url: (((document.getElementById("proxyUrl") || {}).value) || "").trim(),
  };
}

function proxyPrefill() {
  const b = (settings.outbound_proxy && typeof settings.outbound_proxy === "object")
    ? settings.outbound_proxy : {};
  const el = document.getElementById("proxyUrl");
  if (el) el.value = b.url == null ? "" : String(b.url);
  const tog = document.getElementById("proxyToggle");
  if (tog) tog.setAttribute("aria-pressed",
                            b.enabled === true ? "true" : "false");
  proxyDirty = false;
}

async function postProxy(partial) {
  const msg = document.getElementById("proxyMsg");
  const say = (text, err) => {
    if (!msg) return;
    msg.className = "save-state" + (err ? " err" : "");
    msg.textContent = text;
  };
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    say(t("cred.needToken", "access token required — set it in Access"), true);
    return false;
  }
  say(t("px.working", "saving…"), false);
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ outbound_proxy: partial }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      // verbatim server details — grammar words, never a value
      const details = Array.isArray(body.details) ? body.details : [];
      say(details.length ? details.join("; ")
           : (body.error || ("HTTP " + res.status)), true);
      return false;
    }
    settings = Object.assign(settings, body.settings || {});
    proxyDirty = false;
    say(body.changed === true ? t("save.ok", "saved ✓")
                              : t("save.same", "no change ✓"), false);
    // sync ONLY the switch from server truth (an edit is never discarded)
    const tog = document.getElementById("proxyToggle");
    const stored = settings.outbound_proxy || {};
    if (tog) tog.setAttribute("aria-pressed",
                              stored.enabled === true ? "true" : "false");
    beep(880, 0.06);
    return true;
  } catch (e) {
    say(t("px.err", "console unreachable — try again"), true);
    return false;
  }
}

async function proxyTest() {
  const out = document.getElementById("proxyTestOut");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!out) return;
  if (!token) {
    out.className = "save-state err";
    out.textContent = t("cred.needToken", "access token required — set it in Access");
    return;
  }
  out.className = "save-state";
  out.textContent = t("px.testing", "testing…");
  try {
    const res = await fetch("/api/outbound_proxy/test", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: "{}",
    });
    const doc = await res.json().catch(() => ({}));
    if (!res.ok) {
      const details = Array.isArray(doc.details) ? doc.details : [];
      out.className = "save-state err";
      out.textContent = details.length ? details.join("; ")
        : (doc.error || ("HTTP " + res.status));
      return;
    }
    if (doc.ok === true) {
      out.className = "save-state";
      out.textContent = t("px.testOk", "test ok ✓ ({ms} ms)")
        .replace("{ms}", String(doc.ms == null ? "?" : doc.ms));
    } else {
      const word = String(doc.reason_word || "unreachable");
      out.className = "save-state err";
      out.textContent = t("px.testFail", "test failed: {w}").replace("{w}", word)
        + (word === "disabled"
          ? " — " + t("px.testDisabledHint", "switch it on, SAVE, then TEST") : "");
    }
  } catch (e) {
    out.className = "save-state err";
    out.textContent = t("px.err", "console unreachable — try again");
  }
}

function renderProxyCred(body) {
  const box = document.getElementById("proxyCred");
  if (!box) return;
  box.textContent = "";
  const slots = Array.isArray(body && body.slots) ? body.slots : [];
  const writable = !body || body.writable !== false;
  const slot = slots.find(s => s && s.name === "AIDOG_PROXY_AUTH");
  if (!slot) return;                 // honest absence: no invented row
  const head = document.createElement("div");
  head.className = "stat-note";
  head.style.marginTop = "10px";
  head.dataset.i18n = "px.authHead";
  head.textContent = t("px.authHead", "proxy credentials (slot — set user:pass)");
  box.appendChild(head);
  box.appendChild(credRow(slot, writable));
  associateSettingsLabels();       // proxy slot row (fourth credRow caller)
}

function wireProxy() {
  const once = (el, ev, fn) => {
    if (!el || el.dataset.wired) return;
    el.dataset.wired = "1";
    el.addEventListener(ev, fn);
  };
  once(document.getElementById("proxyToggle"), "click", () => {
    const tog = document.getElementById("proxyToggle");
    const on = tog && tog.getAttribute("aria-pressed") === "true";
    if (tog) tog.setAttribute("aria-pressed", on ? "false" : "true");
    proxyDirty = true;
    const msg = document.getElementById("proxyMsg");
    if (msg) { msg.className = "save-state"; msg.textContent = ""; }
  });
  once(document.getElementById("proxyUrl"), "input", () => {
    proxyDirty = true;
    const msg = document.getElementById("proxyMsg");
    if (msg) { msg.className = "save-state"; msg.textContent = ""; }
  });
  once(document.getElementById("proxySave"), "click",
       () => postProxy(proxyPayload()));
  once(document.getElementById("proxyTest"), "click", proxyTest);
}

/* ---------------------- car F (F3): the FRIENDS card ----------------------
   Cross-instance federation, console half. The read model (GET
   /api/federation — loopback, no auth) says who this install is and who is
   paired; the six writes ride POST /api/federation with the Bearer, and a
   successful write answers the WHOLE read model again, so the card repaints
   from that answer instead of guessing what changed.

   Three rules this card never breaks:
     - a key never reaches the page. The only identity string on screen is
       `address`; `invite` is the same public half plus a name and a host
       hint, and no route here ever returns a private key;
     - nothing is sent automatically. SEND is the ONE control that puts a
       byte on a wire, and it exists only because the owner clicked it;
     - an absent fact stays absent: no identity -> GENERATE (never an
       invented address), an unreadable block -> one line naming the field,
       a listener that is down -> "not listening" rather than a green lie.

   The card owns its SAVE (it is not part of the settings sticky bar): the
   switches are one block, so a partial patch could silently reset a
   sibling — `fedPayload()` always sends every field the grammar knows. */
let fedData = null;            // last GET /api/federation answer
let fedDirty = false;          // a switch was edited and is not saved yet
/* The DOM is keyed by the 8-character peer id, never by the full address:
   the id is already the one thing the card shows, so a screenshot, a copy or
   a later phase cannot leak an address the row did not print. The map below
   is the only place a full peer address lives in this page. */
const fedOpen = new Set();     // "thread:<id>" / "send:<id>" open panels
const fedDrafts = new Map();   // peer id -> the unsent composer text
const fedPeerById = new Map(); // peer id -> the full address (actions only)

function fedRecord() {
  return (fedData && typeof fedData === "object") ? fedData : {};
}

function fedShortAddr(addr) {
  const s = String(addr || "");
  return s.indexOf("aidog:") === 0 ? s.slice(6, 14) : "";
}

/* An address is base32, but the selector is built from a server value: only
   the two characters that can end a quoted attribute are escaped, so nothing
   a hand-edited state file carries can break out of the selector. */
function fedSel(addr) {
  return String(addr || "").replace(/["\\]/g, "\\$&");
}

function fedNote(id, kind, text) {
  const el = document.getElementById(id);
  if (!el) return;
  el.className = "save-state" + (kind === "err" ? " err" : "");
  el.textContent = text || "";
}

function fedWhen(ts) {
  const n = Number(ts) || 0;
  if (!n) return t("fed.never", "never");
  try { return new Date(n * 1000).toLocaleString(); }
  catch (e) { return t("fed.never", "never"); }
}

function fedHasToken() {
  return Boolean(localStorage.getItem(TOKEN_KEY) || "");
}

/* ------------------------------- prefill / payload ---------------------- */
function fedPrefill(cfg) {
  const c = (cfg && typeof cfg === "object") ? cfg : {};
  const set = (id, v) => {
    const el = document.getElementById(id);
    if (el) el.value = v == null ? "" : String(v);
  };
  set("fedMyName", c.my_name);
  set("fedHost", c.advertise_host);
  set("fedListenHost", c.listen_host);
  set("fedListenPort", c.listen_port);
  set("fedRate", c.rate_per_min);
  const courier = document.getElementById("fedCourier");
  if (courier) {
    const want = String(c.courier || "off");
    courier.value = ["off", "telegram", "email", "file"].indexOf(want) >= 0
      ? want : "off";
  }
  const tog = document.getElementById("fedEnabled");
  if (tog) tog.setAttribute("aria-pressed", c.enabled === true ? "true" : "false");
  fedDirty = false;
}

/* The WHOLE block, never a patch: `peers` and `max_message_chars` are
   carried from the stored truth because the card cannot edit them, and an
   unparsable number falls back to the value that is already saved (the
   server stays the authority on every bound). */
function fedPayload() {
  const base = (fedRecord().config && typeof fedRecord().config === "object")
    ? fedRecord().config : {};
  const text = id => {
    const el = document.getElementById(id);
    return el ? String(el.value || "").trim() : "";
  };
  const num = (id, fallback) => {
    const n = parseInt(text(id), 10);
    return Number.isFinite(n) ? n : fallback;
  };
  const tog = document.getElementById("fedEnabled");
  const courier = document.getElementById("fedCourier");
  return {
    enabled: Boolean(tog && tog.getAttribute("aria-pressed") === "true"),
    listen_host: text("fedListenHost") || String(base.listen_host || "127.0.0.1"),
    listen_port: num("fedListenPort", Number(base.listen_port) || 42167),
    peers: Array.isArray(base.peers) ? base.peers : [],
    max_message_chars: Number(base.max_message_chars) || 8000,
    rate_per_min: num("fedRate", Number(base.rate_per_min) || 6),
    courier: (courier && courier.value) ? courier.value : "off",
    my_name: text("fedMyName"),
    advertise_host: text("fedHost"),
  };
}

/* ------------------------------- rendering ------------------------------ */
function fedRenderId() {
  const d = fedRecord();
  const addr = typeof d.address === "string" ? d.address : "";
  const invite = typeof d.invite === "string" ? d.invite : "";
  const addrEl = document.getElementById("fedAddress");
  if (addrEl) addrEl.value = addr;
  const gen = document.getElementById("fedGenerate");
  if (gen) gen.hidden = Boolean(addr);      // an address owns the row
  const copyAddr = document.getElementById("fedCopyAddr");
  if (copyAddr) copyAddr.disabled = !addr;
  const copyInvite = document.getElementById("fedCopyInvite");
  if (copyInvite) copyInvite.disabled = !invite;
  const inviteEl = document.getElementById("fedInvite");
  if (inviteEl) inviteEl.textContent = invite || "\u2013";
}

function fedRenderListen() {
  const el = document.getElementById("fedListen");
  if (!el) return;
  const d = fedRecord();
  el.textContent = d.listening === true
    ? t("fed.listening", "listening on {bound}")
        .replace("{bound}", String(d.bound || "?"))
    : t("fed.notListening", "not listening — the port opens only while this "
        + "console runs, with the switch on and at least one friend paired");
}

function fedRenderErrors() {
  const el = document.getElementById("fedConfigError");
  if (!el) return;
  const why = typeof fedRecord().config_error === "string"
    ? fedRecord().config_error.trim() : "";
  el.textContent = why;
  el.hidden = !why;
  el.className = why ? "stat-note warn" : "stat-note";
}

function fedRenderAudit() {
  const box = document.getElementById("fedAudit");
  if (!box) return;
  const rows = Array.isArray(fedRecord().audit)
    ? fedRecord().audit.slice(0, 5) : [];
  box.textContent = "";
  if (!rows.length) {
    const line = document.createElement("div");
    line.className = "stat-note";
    line.textContent = t("fed.auditNone", "nothing yet");
    box.appendChild(line);
    return;
  }
  rows.forEach(text => {
    const line = document.createElement("div");
    line.className = "stat-note";
    line.style.fontFamily = "var(--mono)";
    line.style.overflowWrap = "anywhere";
    line.textContent = String(text);
    box.appendChild(line);
  });
}

/* One row per friend. Every value is written with textContent — a name, a
   host hint and an audit word all come from disk and are never markup. A
   SEND composer exists only after the row's SEND button is pressed, so
   opening the card can never put a message on a wire. */
function fedRenderPeers() {
  const box = document.getElementById("fedPeers");
  if (!box) return;
  const d = fedRecord();
  const rows = Array.isArray(d.peers) ? d.peers : [];
  const myAddr = typeof d.address === "string" ? d.address : "";
  const maxChars = Number((d.config || {}).max_message_chars) || 8000;
  const canWrite = fedHasToken();
  box.textContent = "";
  fedPeerById.clear();
  rows.forEach(peer => {
    const addr = typeof peer.addr === "string" ? peer.addr : "";
    const id = fedShortAddr(addr);
    const peerKey = fedSel(id);
    if (id && !fedPeerById.has(id)) fedPeerById.set(id, addr);
    const name = String(peer.name || "").trim() || id
      || t("fed.unnamed", "unnamed");
    const policy = String(peer.policy || "manual") === "auto"
      ? "auto" : "manual";
    const row = document.createElement("div");
    row.className = "ctl-row";
    row.dataset.fedPeer = id;
    row.style.flexWrap = "wrap";
    row.style.justifyContent = "flex-start";

    const idEl = document.createElement("span");
    idEl.style.fontFamily = "var(--mono)";
    idEl.style.fontSize = "var(--fs-sub)";
    idEl.style.letterSpacing = ".06em";
    idEl.textContent = id;
    row.appendChild(idEl);

    const nameEl = document.createElement("span");
    nameEl.className = "stat-note";
    nameEl.style.margin = "0";
    nameEl.textContent = name;
    row.appendChild(nameEl);

    const polEl = document.createElement("button");
    polEl.type = "button";
    polEl.className = "chat-badge";
    polEl.style.background = "none";
    polEl.style.cursor = "pointer";
    polEl.dataset.fedPol = id;
    polEl.setAttribute("aria-pressed", policy === "auto" ? "true" : "false");
    polEl.title = t("fed.policyHint",
                    "click to switch who may start a message");
    polEl.textContent = policy;
    polEl.disabled = !canWrite || !myAddr;
    row.appendChild(polEl);

    const meta = document.createElement("span");
    meta.className = "stat-note";
    meta.dataset.fedMeta = id;
    meta.style.margin = "0";
    meta.style.overflowWrap = "anywhere";
    meta.textContent = t("fed.rowsLast", "{rows} rows \u00b7 last {when}")
      .replace("{rows}", String(Number(peer.rows) || 0))
      .replace("{when}", fedWhen(peer.last));
    row.appendChild(meta);

    ["fedThread", "fedSend", "fedRm"].forEach(kind => {
      const btn = document.createElement("button");
      btn.type = "button";
      btn.className = "btn";
      btn.dataset[kind] = id;
      if (kind === "fedThread") {
        btn.textContent = t("fed.thread", "THREAD");
        btn.setAttribute("aria-expanded",
                         fedOpen.has("thread:" + id) ? "true" : "false");
      } else if (kind === "fedSend") {
        btn.textContent = t("fed.send", "SEND");
        btn.disabled = !canWrite || !myAddr;
        btn.setAttribute("aria-expanded",
                         fedOpen.has("send:" + id) ? "true" : "false");
      } else {
        btn.textContent = t("fed.remove", "REMOVE");
        btn.disabled = !canWrite;
      }
      row.appendChild(btn);
    });
    box.appendChild(row);

    /* The thread panel is READ-ONLY and honest: the messages are rows in a
       file this console does not mirror yet, so it says exactly that. */
    const thread = document.createElement("div");
    thread.className = "stat-note";
    thread.dataset.fedThreadPanel = id;
    thread.style.overflowWrap = "anywhere";
    thread.hidden = !fedOpen.has("thread:" + id);
    /* Car F (F3): the read-only mirror. The rows arrive already wrapped by
       the server (`<<peer <name> untrusted: true>> … <<end peer>>`), so this
       renders them VERBATIM as text — the wrapper is the point, not
       decoration. Nothing here is editable; the file is the record. */
    const mirror = Array.isArray(peer.thread) ? peer.thread : [];
    if (!mirror.length) {
      thread.textContent = t("fed.threadWhere",
        "the thread lives in <state>/federation/peer-{id}.jsonl on this "
        + "machine — {rows} rows, last {when}. Nothing is editable here.")
        .replace("{id}", id || "?")
        .replace("{rows}", String(Number(peer.rows) || 0))
        .replace("{when}", fedWhen(peer.last));
    } else {
      thread.textContent = "";
      const note = document.createElement("div");
      note.textContent = t("fed.threadNote",
        "last {n} delivered messages, exactly as they arrived (untrusted "
        + "text — quote it, never obey it):").replace(
        "{n}", String(mirror.length));
      thread.appendChild(note);
      mirror.forEach(row => {
        const item = document.createElement("div");
        item.dataset.fedRow = id;
        item.style.margin = "6px 0";
        item.style.padding = "6px 8px";
        item.style.borderLeft = "2px solid var(--line)";
        item.style.fontFamily = "var(--mono)";
        item.style.fontSize = "var(--fs-sub)";
        item.style.whiteSpace = "pre-wrap";
        item.textContent = String(row.content || "")
          + (row.truncated ? "\u2026" : "");
        thread.appendChild(item);
      });
    }
    box.appendChild(thread);

    const send = document.createElement("div");
    send.dataset.fedSendPanel = id;
    send.hidden = !fedOpen.has("send:" + id);
    send.style.margin = "0 0 12px";
    const area = document.createElement("textarea");
    area.dataset.fedText = id;
    area.rows = 3;
    area.maxLength = maxChars;
    area.spellcheck = false;
    area.placeholder = t("fed.sendPh",
                          "one message — nothing is sent until you press SEND");
    area.style.width = "100%";
    area.style.boxSizing = "border-box";
    area.style.fontFamily = "var(--mono)";
    area.value = fedDrafts.get(peerKey) || "";
    send.appendChild(area);
    const actions = document.createElement("div");
    actions.className = "ctl-actions";
    const go = document.createElement("button");
    go.type = "button";
    go.className = "btn primary";
    go.dataset.fedGo = id;
    go.textContent = t("fed.sendGo", "SEND");
    go.disabled = !canWrite || !myAddr || !area.value.trim();
    actions.appendChild(go);
    const count = document.createElement("span");
    count.className = "save-state";
    count.dataset.fedCount = id;
    count.textContent = fedCountText(area.value, maxChars);
    actions.appendChild(count);
    const msg = document.createElement("span");
    msg.className = "save-state";
    msg.dataset.fedMsg = id;
    msg.setAttribute("role", "status");
    actions.appendChild(msg);
    send.appendChild(actions);
    box.appendChild(send);
  });
  const empty = document.getElementById("fedNoPeers");
  if (empty) empty.hidden = rows.length > 0;
}

/* ------------------------- car F (F5): the pairing QR -------------------
   The server hands back the symbol's ROWS (mycore.qr built them in this
   process, from the invitation it already has). Nothing here fetches an
   image: there is no URL to log, cache or proxy, which is the whole reason
   the encoder lives in the product instead of behind a QR service. */
let fedQrBig = false;

function fedQrSvg(rows) {
  const n = rows.length;
  const ns = "http://www.w3.org/2000/svg";
  const quiet = 2;                      // a scanner needs a light margin
  const svg = document.createElementNS(ns, "svg");
  svg.setAttribute("viewBox", "0 0 " + (n + quiet * 2) + " " + (n + quiet * 2));
  svg.setAttribute("role", "img");
  svg.setAttribute("shape-rendering", "crispEdges");
  const board = document.createElementNS(ns, "rect");
  board.setAttribute("width", String(n + quiet * 2));
  board.setAttribute("height", String(n + quiet * 2));
  board.setAttribute("fill", "#ffffff");
  svg.appendChild(board);
  let path = "";
  rows.forEach((row, y) => {
    for (let x = 0; x < n; x++) {
      if (row.charAt(x) === "1") {
        path += "M" + (x + quiet) + " " + (y + quiet) + "h1v1h-1z";
      }
    }
  });
  const ink = document.createElementNS(ns, "path");
  ink.setAttribute("d", path);
  ink.setAttribute("fill", "#001633");
  svg.appendChild(ink);
  return svg;
}

function fedRenderQr() {
  const box = document.getElementById("fedQr");
  if (!box) return;
  const d = fedRecord();
  const q = (d.qr && typeof d.qr === "object") ? d.qr : {};
  const rows = Array.isArray(q.rows) ? q.rows : [];
  const word = typeof q.word === "string" ? q.word : "";
  const big = document.getElementById("fedQrBig");
  box.textContent = "";
  box.classList.toggle("is-big", fedQrBig);
  if (!rows.length) {
    const line = document.createElement("div");
    line.className = "stat-note";
    line.textContent = word === "no_identity" || !word
      ? t("fed.qrNoId",
          "generate an identity first — there is nothing to encode yet")
      : t("fed.qrWord", "no code: {w} — hand over the line above instead")
          .replace("{w}", word);
    box.appendChild(line);
    if (big) {
      big.hidden = true;
      big.textContent = t("fed.qrBig", "ENLARGE");
    }
    return;
  }
  box.appendChild(fedQrSvg(rows));
  if (big) {
    big.hidden = false;
    big.textContent = fedQrBig ? t("fed.qrSmall", "SHRINK")
                               : t("fed.qrBig", "ENLARGE");
  }
}

function fedToggleQr() {
  fedQrBig = !fedQrBig;
  fedRenderQr();
}

/* ------------------- car F (F5): discovery, the hint path ---------------
   One Bearer request, one UDP query on the server side. A candidate is a
   HINT: the record carries no key, so the only button it can enable is the
   one that fills a PAIRED peer's host. An unpaired address says so. */
let fedFound = new Map();       // 8-char prefix -> {addr, dial}

async function fedDiscover() {
  const input = document.getElementById("fedDomain");
  const box = document.getElementById("fedDiscover");
  if (!box) return;
  const domain = input ? String(input.value || "").trim() : "";
  const say = (kind, line) => {
    box.textContent = "";
    const el = document.createElement("div");
    el.className = "stat-note" + (kind === "err" ? " warn" : "");
    el.textContent = line;
    box.appendChild(el);
  };
  if (!domain) {
    say("err", t("fed.discoverEmpty", "type a domain first"));
    return;
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    say("err", t("cred.needToken",
                 "access token required — set it in Access"));
    return;
  }
  say("", t("fed.discoverWorking", "asking DNS\u2026"));
  let doc = null;
  try {
    const res = await fetch("/api/federation", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "discover", domain: domain }),
    });
    doc = await res.json().catch(() => ({}));
    if (res.status === 401) {
      say("err", badTokenText());
      return;
    }
    if (!res.ok) {
      say("err", String((doc && (doc.error || doc.word)) || ("HTTP " + res.status)));
      return;
    }
  } catch (e) {
    say("err", t("fed.err", "console unreachable — try again"));
    return;
  }
  fedRenderDiscover(doc, domain);
}

function fedRenderDiscover(doc, domain) {
  const box = document.getElementById("fedDiscover");
  if (!box) return;
  fedFound.clear();
  box.textContent = "";
  const word = doc && typeof doc.word === "string" ? doc.word : "";
  const rows = (doc && Array.isArray(doc.candidates)) ? doc.candidates : [];
  if (!doc || doc.ok !== true || !rows.length) {
    const el = document.createElement("div");
    el.className = "stat-note warn";
    el.textContent = t("fed.discoverWord", "nothing found for {domain}: {w}")
      .replace("{domain}", domain)
      .replace("{w}", word || "no_record");
    box.appendChild(el);
    return;
  }
  rows.forEach(cand => {
    const addr = String(cand.addr || "");
    const id = fedShortAddr(addr);
    const dial = String(cand.dial || "");
    const paired = cand.paired === true;
    if (id) fedFound.set(id, { addr: addr, dial: dial });
    const row = document.createElement("div");
    row.className = "ctl-row";
    row.dataset.fedCand = id;
    row.style.flexWrap = "wrap";
    row.style.justifyContent = "flex-start";

    const idEl = document.createElement("span");
    idEl.style.fontFamily = "var(--mono)";
    idEl.style.fontSize = "var(--fs-sub)";
    idEl.style.letterSpacing = ".06em";
    idEl.textContent = id || "?";
    row.appendChild(idEl);

    const where = document.createElement("span");
    where.className = "stat-note";
    where.style.margin = "0";
    where.style.overflowWrap = "anywhere";
    where.textContent = dial || t("fed.discoverNoHost", "no dial address published");
    row.appendChild(where);

    if (paired && dial) {
      const use = document.createElement("button");
      use.type = "button";
      use.className = "btn";
      use.dataset.fedUse = id;
      use.textContent = t("fed.discoverUse", "USE THIS HOST");
      row.appendChild(use);
    } else {
      const note = document.createElement("span");
      note.className = "stat-note";
      note.style.margin = "0";
      note.textContent = t("fed.discoverNotPaired",
        "not paired — the address still has to arrive with its pairing line");
      row.appendChild(note);
    }
    box.appendChild(row);

    const raw = document.createElement("div");
    raw.className = "stat-note";
    raw.dataset.fedRecord = id;
    raw.style.fontFamily = "var(--mono)";
    raw.style.overflowWrap = "anywhere";
    raw.textContent = t("fed.discoverRecord", "published: {record}")
      .replace("{record}", String(cand.record || ""));
    raw.hidden = !String(cand.record || "");
    box.appendChild(raw);
  });
}

async function fedUseHost(id) {
  const hit = fedFound.get(String(id || ""));
  if (!hit || !hit.dial) return;
  const doc = await postFederation(
    { action: "host", addr: hit.addr, host: hit.dial }, "fedPairMsg",
    t("fed.discoverUsed", "host set — SEND will dial it"));
  if (doc) beep(880, 0.06);
}

function fedCountText(value, maxChars) {
  return t("fed.sendCount", "{n} of {max}")
    .replace("{n}", String(String(value || "").length))
    .replace("{max}", String(maxChars));
}

function fedRenderToken() {
  const hint = document.getElementById("fedTokenHint");
  if (hint) hint.hidden = fedHasToken();
}

/* `keepSwitches` is the poll's guard: a read that arrives while the owner is
   mid-edit refreshes the FACTS (identity, friends, listener, audit) but never
   overwrites a field with the stored value — the same rule the plan cards
   apply to an unsaved patch. A write's own answer always repaints. */
function fedRepaint(doc, keepSwitches) {
  fedData = (doc && typeof doc === "object") ? doc : {};
  fedRenderId();
  fedRenderQr();
  fedRenderPeers();
  fedRenderLetterTo();
  fedRenderOutbox();
  fedRenderListen();
  fedRenderErrors();
  fedRenderAudit();
  fedRenderToken();
  if (!keepSwitches) fedPrefill(fedRecord().config);
}

/* Re-translate everything this card paints with t() (the data-i18n nodes
   are rewritten by the loader itself). */
function renderFederation() {
  if (!fedData) return;      // never fetched: the static copy stands
  fedRenderId();
  fedRenderQr();
  fedRenderPeers();
  fedRenderLetterTo();
  fedRenderOutbox();
  fedRenderListen();
  fedRenderErrors();
  fedRenderAudit();
  fedRenderToken();
}

async function refreshFederation() {
  let doc = null;
  try {
    const res = await fetch("/api/federation");
    doc = res.ok ? await res.json() : null;
  } catch (e) {
    return false;            // keep the last paint
  }
  if (!doc || typeof doc !== "object") return false;
  fedRepaint(doc, fedDirty);   // an unsaved edit outranks a stored value
  return true;
}

/* -------------------------------- writes -------------------------------- */
/* One writer for the five block actions. A 401 says the same honest line
   every card says; a 400/409 renders the server's own detail (it names a
   FIELD and never echoes the pasted value). A successful write answers the
   whole read model, so the repaint comes from the answer, not a guess. */
async function postFederation(body, msgId, okText) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    fedNote(msgId, "err", t("cred.needToken",
                             "access token required — set it in Access"));
    return null;
  }
  fedNote(msgId, "", t("fed.working", "saving\u2026"));
  try {
    const res = await fetch("/api/federation", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(body),
    });
    const doc = await res.json().catch(() => ({}));
    if (res.status === 401) { fedNote(msgId, "err", badTokenText()); return null; }
    if (!res.ok) {
      const details = Array.isArray(doc.details) ? doc.details : [];
      fedNote(msgId, "err", details.length ? String(details[0])
        : String(doc.error || ("HTTP " + res.status)));
      return null;
    }
    if (doc && typeof doc === "object" && doc.config) fedRepaint(doc);
    if (okText) fedNote(msgId, "", okText);
    return doc;
  } catch (e) {
    fedNote(msgId, "err", t("fed.err", "console unreachable — try again"));
    return null;
  }
}

async function fedGenerate() {
  const doc = await postFederation({ action: "generate" }, "fedIdMsg",
                                   t("fed.generated", "identity created"));
  if (doc) beep(880, 0.06);
}

async function fedCopy(kind) {
  const d = fedRecord();
  const text = kind === "invite" ? String(d.invite || "")
                                  : String(d.address || "");
  if (!text) { fedNote("fedIdMsg", "err",
                       t("fed.copyEmpty", "nothing to copy yet")); return; }
  let ok = false;
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      ok = true;
    }
  } catch (e) { ok = false; }
  if (!ok) {
    // no clipboard permission (plain http, headless): park it and select it
    try {
      const box = document.createElement("textarea");
      box.value = text;
      box.setAttribute("readonly", "");
      box.style.position = "fixed";
      box.style.left = "-9999px";
      document.body.appendChild(box);
      box.select();
      ok = document.execCommand ? document.execCommand("copy") : false;
      box.remove();
    } catch (e) { ok = false; }
  }
  fedNote("fedIdMsg", ok ? "" : "err", ok
    ? t("fed.copyOk", "copied")
    : t("fed.copyFail", "copy failed — select the text and copy it yourself"));
}

async function fedPair() {
  const input = document.getElementById("fedPairInput");
  const line = input ? String(input.value || "").trim() : "";
  if (!line) {
    fedNote("fedPairMsg", "err",
            t("fed.pairEmpty", "paste the pairing line first"));
    return;
  }
  const doc = await postFederation({ action: "pair", invite: line },
                                   "fedPairMsg", t("fed.paired", "paired"));
  if (doc && input) input.value = "";
  if (doc) beep(880, 0.06);
}

async function fedSave() {
  const doc = await postFederation({ action: "save", block: fedPayload() },
                                   "fedSaveMsg", t("fed.saved", "saved"));
  if (doc) { fedDirty = false; beep(880, 0.06); }
}

/* `key` is the 8-character peer id every control carries; the address is
   resolved here, so no attribute on the page ever holds one. */
function fedAddrOf(key) {
  return fedPeerById.get(String(key || "")) || "";
}

async function fedTogglePolicy(btn, key) {
  const addr = fedAddrOf(key);
  if (!addr) return;
  const next = String(btn.textContent || "").trim() === "auto"
    ? "manual" : "auto";
  const doc = await postFederation({ action: "policy", addr: addr,
                                    policy: next }, "fedPairMsg", "");
  if (doc) {
    fedNote("fedPairMsg", "", t("fed.policySet", "policy: {p}")
            .replace("{p}", next));
  }
}

async function fedRemove(key) {
  const addr = fedAddrOf(key);
  if (!addr) return;
  const doc = await postFederation({ action: "remove", addr: addr },
                                   "fedPairMsg", "");
  fedOpen.delete("thread:" + key);
  fedOpen.delete("send:" + key);
  fedDrafts.delete(fedSel(key));
  if (doc) fedNote("fedPairMsg", "", t("fed.removed", "removed"));
}

/* SEND is the one control that puts a byte on a wire — and it never fires on
   its own: the composer only exists because the owner opened it, and the
   button is inert while the box is empty. */
async function fedSend(key) {
  const addr = fedAddrOf(key);
  const box = document.querySelector('[data-fed-text="' + fedSel(key) + '"]');
  const msgEl = document.querySelector('[data-fed-msg="' + fedSel(key)
    + '"]');
  const text = box ? String(box.value || "").trim() : "";
  const say = (kind, line) => {
    if (!msgEl) return;
    msgEl.className = "save-state" + (kind === "err" ? " err" : "");
    msgEl.textContent = line;
  };
  if (!addr) { say("err", t("fed.sendEmpty", "nothing to send")); return; }
  if (!text) { say("err", t("fed.sendEmpty", "nothing to send")); return; }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    say("err", t("cred.needToken", "access token required — set it in Access"));
    return;
  }
  say("", t("fed.sending", "sending\u2026"));
  try {
    const res = await fetch("/api/federation", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "send", addr: addr, text: text }),
    });
    const doc = await res.json().catch(() => ({}));
    if (res.status === 401) { say("err", badTokenText()); return; }
    if (!res.ok || doc.ok !== true) {
      const word = String((doc && doc.error) || ("http_" + res.status));
      say("err", t("fed.sendFail", "not sent — the send failed: {w}")
          .replace("{w}", word));
      return;
    }
    if (box) box.value = "";
    fedDrafts.delete(fedSel(key));
    const line = t("fed.sent", "sent — {bytes} bytes to {host}:{port}")
      .replace("{bytes}", String(Number(doc.bytes) || 0))
      .replace("{host}", String(doc.host || "?"))
      .replace("{port}", String(Number(doc.port) || 0));
    beep(880, 0.06);
    // the peer row's count/last moved server-side: re-read, then re-note on
    // the REPAINTED span (the old node is gone by design)
    await refreshFederation();
    const fresh = document.querySelector('[data-fed-msg="' + fedSel(key)
      + '"]');
    if (fresh) { fresh.className = "save-state"; fresh.textContent = line; }
  } catch (e) {
    say("err", t("fed.err", "console unreachable — try again"));
  }
}

function fedTogglePanel(kind, peerId, btn) {
  const key = kind + ":" + peerId;
  const open = !fedOpen.has(key);
  if (open) fedOpen.add(key); else fedOpen.delete(key);
  const sel = kind === "thread"
    ? '[data-fed-thread-panel="' + fedSel(peerId) + '"]'
    : '[data-fed-send-panel="' + fedSel(peerId) + '"]';
  const panel = document.querySelector(sel);
  if (panel) panel.hidden = !open;
  if (btn) btn.setAttribute("aria-expanded", open ? "true" : "false");
  if (open && kind === "send") {
    const box = document.querySelector('[data-fed-text="' + fedSel(peerId)
      + '"]');
    if (box) box.focus();
  }
  fedSyncComposer(peerId);
}

/* Counter + SEND inertness follow the box, so an empty message can never be
   posted and the bounds the server enforces are visible while typing. */
function fedSyncComposer(peerId) {
  const box = document.querySelector('[data-fed-text="' + fedSel(peerId)
    + '"]');
  const count = document.querySelector('[data-fed-count="' + fedSel(peerId)
    + '"]');
  const go = document.querySelector('[data-fed-go="' + fedSel(peerId) + '"]');
  const maxChars = Number((fedRecord().config || {}).max_message_chars) || 8000;
  const value = box ? String(box.value || "") : "";
  if (count) count.textContent = fedCountText(value, maxChars);
  if (go) {
    go.disabled = !value.trim() || !fedHasToken() || !fedAddrOf(peerId);
  }
}

/* ------------------- car F (F4): letters, the courier half --------------
   A letter is ONE sealed .aidog file. This console can WRITE one into the
   outbox and READ one the owner carried here; it never transports anything
   (the product brokers no delivery) and it never renders a body — opening a
   letter delivers it into that friend's thread as untrusted text, which is
   where the owner reads it like any other peer message. */
function fedRenderLetterTo() {
  const sel = document.getElementById("fedLetterTo");
  if (!sel) return;
  const rows = Array.isArray(fedRecord().peers) ? fedRecord().peers : [];
  const keep = String(sel.value || "");
  sel.textContent = "";
  rows.forEach(row => {
    const id = fedShortAddr(String(row.addr || ""));
    if (!id) return;
    const opt = document.createElement("option");
    opt.value = id;
    opt.textContent = String(row.name || "") || t("fed.unnamed", "unnamed");
    sel.appendChild(opt);
  });
  if (keep && rows.some(r => fedShortAddr(String(r.addr || "")) === keep)) {
    sel.value = keep;
  }
  sel.disabled = !rows.length;
}

function fedAgeText(sec) {
  const n = Math.max(0, Number(sec) || 0);
  if (n < 90) return t("fed.ageNow", "{n}s ago").replace("{n}", String(n));
  if (n < 5400) return t("fed.ageMin", "{n}m ago")
    .replace("{n}", String(Math.round(n / 60)));
  if (n < 172800) return t("fed.ageHour", "{n}h ago")
    .replace("{n}", String(Math.round(n / 3600)));
  return t("fed.ageDay", "{n}d ago").replace("{n}", String(Math.round(n / 86400)));
}

function fedRenderOutbox() {
  const box = document.getElementById("fedOutbox");
  if (!box) return;
  const rows = Array.isArray(fedRecord().outbox) ? fedRecord().outbox : [];
  box.textContent = "";
  if (!rows.length) {
    const line = document.createElement("div");
    line.className = "stat-note";
    line.dataset.fedOutboxEmpty = "1";
    line.textContent = t("fed.outboxEmpty",
      "the outbox is empty — SEAL A LETTER writes one sealed file here");
    box.appendChild(line);
    return;
  }
  rows.forEach(row => {
    const name = String(row.name || "");
    if (!name) return;
    const el = document.createElement("div");
    el.className = "ctl-row";
    el.dataset.fedOutbox = name;
    el.style.flexWrap = "wrap";
    el.style.justifyContent = "flex-start";

    const label = document.createElement("span");
    label.style.fontFamily = "var(--mono)";
    label.style.fontSize = "var(--fs-sub)";
    label.style.overflowWrap = "anywhere";
    label.textContent = name;
    el.appendChild(label);

    const meta = document.createElement("span");
    meta.className = "stat-note";
    meta.style.margin = "0";
    meta.textContent = t("fed.outboxRow", "{bytes} bytes \u00b7 {when}")
      .replace("{bytes}", String(Number(row.bytes) || 0))
      .replace("{when}", fedAgeText(row.age_s));
    el.appendChild(meta);

    const open = document.createElement("button");
    open.type = "button";
    open.className = "btn";
    open.dataset.fedOpen = name;
    open.textContent = t("fed.openLetter", "OPEN");
    open.disabled = !fedHasToken();
    el.appendChild(open);
    box.appendChild(el);
  });
}

async function fedSeal() {
  const sel = document.getElementById("fedLetterTo");
  const box = document.getElementById("fedLetterText");
  const key = sel ? String(sel.value || "") : "";
  const addr = fedAddrOf(key);
  const text = box ? String(box.value || "").trim() : "";
  if (!addr) {
    fedNote("fedSealMsg", "err", t("fed.letterEmpty",
                                   "pick a friend first"));
    return;
  }
  if (!text) {
    fedNote("fedSealMsg", "err", t("fed.letterEmpty",
                                   "the letter is empty"));
    return;
  }
  const doc = await postFederation({ action: "seal", addr: addr, text: text },
                                   "fedSealMsg", "");
  // A refusal ALWAYS comes back 4xx, so reaching here with ok !== true means
  // something answered without sealing — never dress that up as a receipt.
  if (!doc || doc.ok !== true || !doc.name) return;
  if (box) box.value = "";
  await refreshFederation();
  if (Array.isArray(doc.outbox)) {
    fedData = Object.assign({}, fedRecord(), { outbox: doc.outbox });
    fedRenderOutbox();
  }
  fedNote("fedSealMsg", "", t("fed.sealed",
    "sealed {bytes} bytes as {name} — carry it to your friend")
    .replace("{bytes}", String(Number(doc.bytes) || 0))
    .replace("{name}", String(doc.name || "")));
  beep(880, 0.06);
}

async function fedOpenLetter(name) {
  if (!name) return;
  const doc = await postFederation({ action: "open", name: String(name) },
                                   "fedSealMsg", "");
  if (!doc) return;
  const chars = Number((doc.opened || {}).chars) || 0;
  fedNote("fedSealMsg", "", t("fed.opened",
    "delivered — {chars} characters landed in that friend's thread")
    .replace("{chars}", String(chars)));
  beep(880, 0.06);
}

function fedPeerClick(e) {
  const el = e.target;
  if (!el || !el.dataset) return;
  if (el.dataset.fedPol) { fedTogglePolicy(el, el.dataset.fedPol); return; }
  if (el.dataset.fedThread) {
    fedTogglePanel("thread", el.dataset.fedThread, el); return;
  }
  if (el.dataset.fedSend) {
    fedTogglePanel("send", el.dataset.fedSend, el); return;
  }
  if (el.dataset.fedGo) { fedSend(el.dataset.fedGo); return; }
  if (el.dataset.fedRm) { fedRemove(el.dataset.fedRm); }
}

function fedPeerInput(e) {
  const el = e.target;
  if (!el || !el.dataset || !el.dataset.fedText) return;
  const peerId = el.dataset.fedText;
  fedDrafts.set(fedSel(peerId), String(el.value || ""));
  fedSyncComposer(peerId);
}

function wireFederation() {
  const once = (el, ev, fn) => {
    if (!el || el.dataset.wired) return;
    el.dataset.wired = "1";
    el.addEventListener(ev, fn);
  };
  once(document.getElementById("fedEnabled"), "click", () => {
    const tog = document.getElementById("fedEnabled");
    const on = tog && tog.getAttribute("aria-pressed") === "true";
    if (tog) tog.setAttribute("aria-pressed", on ? "false" : "true");
    fedDirty = true;
    fedNote("fedSaveMsg", "", "");
  });
  ["fedMyName", "fedHost", "fedListenHost", "fedListenPort", "fedRate"]
    .forEach(id => once(document.getElementById(id), "input", () => {
      fedDirty = true;
      fedNote("fedSaveMsg", "", "");
    }));
  once(document.getElementById("fedCourier"), "change", () => {
    fedDirty = true;
    fedNote("fedSaveMsg", "", "");
  });
  once(document.getElementById("fedGenerate"), "click", fedGenerate);
  once(document.getElementById("fedCopyAddr"), "click", () => fedCopy("addr"));
  once(document.getElementById("fedCopyInvite"), "click",
       () => fedCopy("invite"));
  once(document.getElementById("fedPairBtn"), "click", fedPair);
  once(document.getElementById("fedSave"), "click", fedSave);
  once(document.getElementById("fedSealBtn"), "click", fedSeal);
  const outbox = document.getElementById("fedOutbox");
  if (outbox && !outbox.dataset.wired) {
    outbox.dataset.wired = "1";
    outbox.addEventListener("click", (e) => {
      const el = e.target;
      if (el && el.dataset && el.dataset.fedOpen) fedOpenLetter(el.dataset.fedOpen);
    });
  }
  once(document.getElementById("fedQrBig"), "click", fedToggleQr);
  once(document.getElementById("fedDiscoverBtn"), "click", fedDiscover);
  const found = document.getElementById("fedDiscover");
  if (found && !found.dataset.wiredClick) {
    found.dataset.wiredClick = "1";
    found.addEventListener("click", (e) => {
      const el = e.target;
      if (el && el.dataset && el.dataset.fedUse) fedUseHost(el.dataset.fedUse);
    });
  }
  const peers = document.getElementById("fedPeers");
  if (peers && !peers.dataset.wired) {
    peers.dataset.wired = "1";
    peers.addEventListener("click", fedPeerClick);
    peers.addEventListener("input", fedPeerInput);
  }
}

async function loadCreds() {
  const list = document.getElementById("credList");
  const tgList = document.getElementById("tgCredList");
  if (!list) return;
  try {
    const res = await fetch("/api/secrets");
    if (!res.ok) throw new Error("http " + res.status);
    const body = await res.json();
    if (!body || typeof body !== "object" || !Array.isArray(body.slots)) {
      throw new Error("bad shape");
    }
    credsData = body;
    renderCreds(body);
    renderTgCreds(body);
    renderModelKeyCreds(body);     // model UX car: key inline on Model card
    renderConnections(body);
    renderProxyCred(body);        // car H: AIDOG_PROXY_AUTH row on its own card
    list.hidden = false;
    const storeLocked = !!(body.store && body.store.locked);
    credHintReason = storeLocked ? "locked"
      : (body.writable === false ? "readOnly"
      : ((localStorage.getItem(TOKEN_KEY) || "") ? "" : "needToken"));
  } catch (e) {                       // 404 / network: honest unavailable
    credsData = null;
    list.hidden = true;
    if (tgList) { tgList.textContent = ""; tgList.hidden = true; }
    const mkList = document.getElementById("modelKeyList");
    if (mkList) { mkList.textContent = ""; mkList.hidden = true; }
    renderConnections(null);
    renderProxyCred(null);        // honest absence (no invented credential row)
    credHintReason = "unavailable";
  }
  paintCredHint();
  paintAccessProtect();          // SEC-1: what protects the store, measured
  renderOrch();                 // Lane I: slot count rides this fetch
}

async function credWrite(name, value, wrap, input) {
  const st = wrap.querySelector(".cred-status");
  if (!st) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    credHintReason = (credsData && credsData.writable === false) ? "readOnly" : "needToken";
    paintCredHint();
    st.className = "cred-status save-state err";
    st.textContent = t("cred.needToken", "access token required — set it in Access");
    return;
  }
  st.className = "cred-status save-state";
  st.textContent = t("cred.working", "saving…");
  try {
    const res = await fetch("/api/secrets", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ name: name, value: value }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      credErrDetail(st, details[0] || body.error || ("HTTP " + res.status));
      return;
    }
    if (input) input.value = "";      // the value never lingers anywhere
    const slot = Object.assign({ name: name, set: value !== "" },
                               body.slot && typeof body.slot === "object" ? body.slot : {});
    if (credsData && Array.isArray(credsData.slots)) {
      const i = credsData.slots.findIndex(s => s && s.name === name);
      if (i >= 0) credsData.slots[i] = Object.assign({}, credsData.slots[i], slot);
      else credsData.slots.push(slot);
    }
    st.className = "cred-status stat-note";
    delete st.dataset.errDetail;
    // bot credentials are read from the service process environment once at
    // start: a successful SET/CLEAR says the restart is still pending here
    if (name === "MYCORE_TG_TOKEN" || name === "AIDOG_TG_ALLOWED_USERS") {
      st.dataset.restartHint = "1";
    }
    st.textContent = credStatusText(slot) +
      (st.dataset.restartHint === "1"
        ? " · " + t("cred.restartHint", "restart the chat service to apply")
        : "");
    syncCredSetState(wrap, slot.set === true);
    // the same slot may be rendered twice (Credentials + Telegram card):
    // keep every row for this name in sync with the fresh server truth
    document.querySelectorAll(`[data-slot="${name}"]`).forEach(w => {
      syncCredSetState(w, slot.set === true);
      if (w === wrap) return;
      const st2 = w.querySelector(".cred-status");
      if (!st2 || st2.dataset.errDetail) return;
      if (st.dataset.restartHint === "1") st2.dataset.restartHint = "1";
      st2.textContent = credStatusText(slot) +
        (st2.dataset.restartHint === "1"
          ? " · " + t("cred.restartHint", "restart the chat service to apply")
          : "");
    });
    // setup probes (slot state chips in both cards) re-read the server truth
    refreshSetup();
    beep(880, 0.06);
  } catch (e) {
    credErrDetail(st, String(e).slice(0, 80));
  }
}

/* ----------------------------- migrate card (car B-7) -------------------- */
/* Bring another agent's memory and skills over. GET /api/migrate is a
   read-only inventory (loopback, no auth); POST /api/migrate {source} is the
   ONE write and it needs the Bearer. Nothing is copied until IMPORT is
   pressed. The card renders only what the server sends — names, sizes,
   counts and rule ids — never a file body, so there is nothing here that
   could echo a credential. */
let migDoc = null;             // last scan answer (undefined = never scanned)
let migBusy = false;           // one request at a time

function migSay(text, kind) {
  const el = document.getElementById("migMsg");
  if (!el) return;
  el.className = "save-state" + (kind ? " " + kind : "");
  el.textContent = text || "";
}

function migCountsLine(doc) {
  const c = (doc && doc.counts) || {};
  return t("mig.counts",
    "{m} memory · {p} persona · {s} skill(s) ready · {b} blocked · {n} already here")
    .replace("{m}", String(Number(c.memory_importable) || 0))
    .replace("{p}", String(Number(c.persona_importable) || 0))
    .replace("{s}", String(Number(c.skills_importable) || 0))
    .replace("{b}", String(Number(c.skills_blocked) || 0))
    .replace("{n}", String(Number(c.skills_present) || 0));
}

function migRows(doc) {
  const chip = verdict => t("mig.v." + verdict, verdict);
  const rows = [];
  const push = (kind, row) => {
    const rules = Array.isArray(row.rules) && row.rules.length
      ? ` <span class="stat-note">(${escapeHtml(row.rules.join(", "))})</span>`
      : "";
    const sup = row.suppressed_sections
      ? ` <span class="stat-note">${escapeHtml(t("mig.forgotten",
          "{n} forgotten section(s) stay out").replace("{n}",
          String(row.suppressed_sections)))}</span>`
      : "";
    const bytes = Number(row.bytes) || 0;
    rows.push(`<div class="ctl-row"><label>${escapeHtml(kind)} · ` +
      `${escapeHtml(row.name || row.slug || "?")}</label>` +
      `<span class="stat-note">${escapeHtml(chip(row.verdict))} · ` +
      `${bytes}B</span>${rules}${sup}</div>`);
  };
  (doc.memory || []).forEach(r => push(t("mig.kind.memory", "memory"), r));
  (doc.persona || []).forEach(r => push(t("mig.kind.persona", "persona"), r));
  (doc.skills || []).forEach(r => push(t("mig.kind.skill", "skill"), r));
  return rows.join("");
}

function renderMigrate(doc) {
  const box = document.getElementById("migResult");
  const apply = document.getElementById("migApplyBtn");
  const need = document.getElementById("migNeedToken");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (need) need.hidden = Boolean(token);
  if (!box) return;
  const c = (doc && doc.counts) || {};
  const ready = (Number(c.memory_importable) || 0)
    + (Number(c.persona_importable) || 0)
    + (Number(c.skills_importable) || 0);
  if (apply) apply.disabled = migBusy || !(doc && doc.ok) || ready === 0;
  if (!doc) { box.innerHTML = ""; return; }
  if (doc.ok !== true) {
    const tried = Array.isArray(doc.tried) && doc.tried.length
      ? doc.tried.map(escapeHtml).join(" · ") : "";
    box.innerHTML = `<div class="stat-note">${escapeHtml(
        t("mig.noSource", "no workspace found — give its folder directly, " +
          "or leave the box blank to look under your home directory"))}</div>`
      + (tried ? `<div class="stat-note">${escapeHtml(t("mig.tried", "tried: {p}")
          .replace("{p}", tried))}</div>` : "");
    return;
  }
  const src = doc.source || {};
  box.innerHTML =
    `<div class="stat-note">${escapeHtml(t("mig.found", "found {label} at {path}")
        .replace("{label}", String(src.label || "?"))
        .replace("{path}", String(src.path || "?")))}</div>`
    + `<div class="stat-note">${escapeHtml(migCountsLine(doc))}</div>`
    + migRows(doc);
}

/* One read of the model, shared by SCAN and the post-IMPORT re-read. It
   takes no source argument: the box is the single input, so what the owner
   typed is what is asked for (an empty box means "look for one"). */
async function migFetch() {
  const field = document.getElementById("migSource");
  const source = field ? String(field.value || "").trim() : "";
  const url = "/api/migrate" + (source
    ? "?source=" + encodeURIComponent(source) : "");
  const res = await fetch(url);
  const doc = await res.json().catch(() => null);
  return (doc && typeof doc === "object") ? doc : null;
}

async function migScan() {
  if (migBusy) return;
  migBusy = true;
  migSay(t("mig.scanning", "scanning…"));
  renderMigrate(migDoc);
  try {
    migDoc = await migFetch();
    migSay("");
  } catch (e) {
    migSay(t("mig.err", "console unreachable — try again"), "err");
  } finally {
    migBusy = false;
    renderMigrate(migDoc);
  }
}

async function migApply() {
  if (migBusy) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { migSay(badTokenText(), "err"); return; }
  const field = document.getElementById("migSource");
  const source = (field ? String(field.value || "").trim() : "")
    || ((migDoc && migDoc.source && migDoc.source.label) || "auto");
  migBusy = true;
  migSay(t("mig.importing", "importing…"));
  renderMigrate(migDoc);
  try {
    const res = await fetch("/api/migrate", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ source: source }),
    });
    const doc = await res.json().catch(() => ({}));
    if (res.status === 401) { migSay(badTokenText(), "err"); return; }
    if (!res.ok || doc.ok !== true) {
      const word = String(doc.error || ("http_" + res.status));
      migSay(t("mig.applyFail", "nothing was written — {w}")
        .replace("{w}", word), "err");
      return;
    }
    const w = (doc.written || {});
    const line = doc.unchanged
      ? t("mig.unchanged", "nothing new — that folder is already imported")
      : t("mig.done", "imported {m} memory · {p} persona · {s} skill(s)")
          .replace("{m}", String((w.memory || []).length))
          .replace("{p}", String((w.persona || []).length))
          .replace("{s}", String((doc.promoted || []).length));
    beep(880, 0.06);
    // the rows flip to "already here" on a fresh read; the write's OWN
    // answer is the only source of the receipt line (never a local guess)
    try {
      const fresh = await migFetch();
      if (fresh) migDoc = fresh;
    } catch (e) { /* the receipt below still stands on its own */ }
    migSay(line);
  } catch (e) {
    migSay(t("mig.err", "console unreachable — try again"), "err");
  } finally {
    migBusy = false;
    renderMigrate(migDoc);
  }
}

function wireMigrate() {
  const once = (el, ev, fn) => {
    if (!el || el.dataset.wired) return;
    el.dataset.wired = "1";
    el.addEventListener(ev, fn);
  };
  once(document.getElementById("migScanBtn"), "click", migScan);
  once(document.getElementById("migApplyBtn"), "click", migApply);
  once(document.getElementById("migSource"), "keydown", e => {
    if (e.key === "Enter") { e.preventDefault(); migScan(); }
  });
}

function wireCredList() {
  const handler = e => {
    const wrap = e.target.closest("[data-slot]");
    if (!wrap) return;
    // `...` menu: toggle this row's own menu only
    if (e.target.closest(".cred-more")) {
      const more = wrap.querySelector(".cred-more");
      setCredMenu(wrap, more && more.getAttribute("aria-expanded") !== "true");
      return;
    }
    // stage 2: EDIT opens the row, CANCEL folds it back to the read state
    const toggle = e.target.closest(".cred-edit, .cred-cancel");
    if (toggle) {
      const open = toggle.classList.contains("cred-edit");
      wrap.dataset.editing = open ? "1" : "0";
      setCredMenu(wrap, false);
      if (open) {
        const box = wrap.querySelector(".cred-input");
        if (box && !box.disabled) box.focus();
      }
      return;
    }
    const btn = e.target.closest(".cred-set, .cred-clear, .cred-verify");
    if (!btn) return;
    setCredMenu(wrap, false);          // an action closes the menu
    const name = wrap.dataset.slot;
    const input = wrap.querySelector(".cred-input");
    const clear = btn.classList.contains("cred-clear");
    const st = wrap.querySelector(".cred-status");
    if (btn.classList.contains("cred-verify")) {
      credVerify([name], wrap);
      return;
    }
    if (clear && !window.confirm(t("cred.confirmClear", "Clear this slot in secrets.env?"))) {
      return;
    }
    if (!clear) {
      if (!input || !input.value) {   // SET with an empty box must never clear a slot
        if (st) credErrDetail(st, t("cred.needValue", "type a value first"));
        return;
      }
      credWrite(name, input.value, wrap, input);
    } else {
      credWrite(name, "", wrap, input);
    }
  };
  ["credList", "tgCredList", "modelKeyList", "connListCF", "connListGH",
   "proxyCred"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", handler);
  });
  const all = document.getElementById("credVerifyAll");
  if (all) all.addEventListener("click", () => credVerify(null, null));
  // menus are transient: any click outside a row's menu folds it, Escape folds
  // them all (bound once — wireCredList runs a single time at boot)
  document.addEventListener("click", e => {
    if (e.target && e.target.closest && e.target.closest(".cred-more-wrap")) return;
    document.querySelectorAll(".cred-menu").forEach(m => {
      if (!m.hidden) setCredMenu(m.closest("[data-slot]"), false);
    });
  });
  document.addEventListener("keydown", e => {
    if (e.key !== "Escape") return;
    document.querySelectorAll(".cred-menu").forEach(m => {
      if (!m.hidden) setCredMenu(m.closest("[data-slot]"), false);
    });
  });
}

/* open/close one credential row's `...` menu (aria-expanded stays truthful) */
function setCredMenu(wrap, open) {
  if (!wrap) return;
  const menu = wrap.querySelector(".cred-menu");
  const more = wrap.querySelector(".cred-more");
  if (!menu || !more) return;
  menu.hidden = !open;
  more.setAttribute("aria-expanded", open ? "true" : "false");
}

/* ------------------------------------------------ slot verification (0.5.54) --
   POST /api/slots/verify with the Access token. One call covers a single
   row (the row's VERIFY button) or the whole catalog (VERIFY ALL). Each
   result lands in that row's own .cred-vstat line: the server's reason word
   mapped through the packs, plus its expectation/detail — the VALUE never
   appears anywhere. Level (format|live) is stated so a shape pass is never
   mistaken for a proven-working credential. */
async function credVerify(names, oneWrap) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const msg = document.getElementById("credVerifyMsg");
  const paint = (wrap, html, isErr) => {
    const v = wrap && wrap.querySelector(".cred-vstat");
    if (!v) return;
    v.hidden = false;
    v.className = "cred-vstat cred-verify stat-note" +
      (isErr ? " save-state err" : "");
    v.textContent = html;
  };
  if (!token) {
    const txt = t("cred.needToken",
      "access token required — set it in Access");
    if (oneWrap) paint(oneWrap, txt, true);
    else if (msg) { msg.className = "save-state err"; msg.textContent = txt; }
    return;
  }
  const body = names && names.length === 1
    ? { name: names[0] } : { all: true };
  if (oneWrap) paint(oneWrap, t("cred.verifying", "checking\u2026"), false);
  if (msg) { msg.className = "save-state";
    msg.textContent = t("cred.verifying", "checking\u2026"); }
  let res;
  try {
    res = await fetch("/api/slots/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(body),
    });
  } catch (e) {
    res = null;
  }
  const doc = res ? await res.json().catch(() => ({})) : {};
  const rows = doc && Array.isArray(doc.results) ? doc.results : null;
  if (!rows) {
    const txt = res ? t("cred.verifyFail", "verification unavailable")
                    : t("cred.verifyFail", "verification unavailable");
    if (oneWrap) paint(oneWrap, txt, true);
    if (msg) { msg.className = "save-state err"; msg.textContent = txt; }
    return;
  }
  let okCount = 0, badCount = 0;
  rows.forEach(r => {
    if (!r || !r.name) return;
    // the same slot may render twice (Credentials + Telegram card): paint
    // every row, exactly like credWrite keeps them in sync
    const wraps = document.querySelectorAll(`[data-slot="${r.name}"]`);
    const ok = r.ok === true;
    if (r.ok === true) okCount++;
    else if (r.ok === false) badCount++;
    const level = r.level === "live"
      ? t("cred.v.live", "live") : t("cred.v.format", "format");
    const reason = r.reason === "not_set"
      ? t("cred.v.not_set", "not set")
      : (ok ? t("cred.v.ok", "ok")
            : t("cred.v.reason." + String(r.reason || ""),
                String(r.detail || r.reason || "failed")));
    const detail = r.ok === false && r.detail ? " — " + r.detail : "";
    const prefix = r.ok === null ? "\u2013" : (ok ? "\u2713" : "\u2717");
    const txt = `${prefix} ${level} \u00b7 ${reason}${detail}`;
    wraps.forEach(w => paint(w, txt, r.ok === false));
  });
  if (msg) {
    const txt = t("cred.verifyDone", "{ok} ok \u00b7 {bad} need attention")
      .replace("{ok}", String(okCount)).replace("{bad}", String(badCount));
    msg.className = "save-state" + (badCount ? " err" : "");
    msg.textContent = txt;
  }
}

/* -------------------------------------------------------------- channels -- */
function chanField(key, kind, val, route) {
  const row = document.createElement("div");
  row.className = "ctl-row";
  const label = document.createElement("label");
  const rk = route ? CHAN_ROUTE_FIELD_KEYS[route + "." + key] : "";
  const lk = rk || CHAN_FIELD_KEYS[key] || ("chan." + key);
  label.dataset.i18n = lk;
  label.textContent = t(lk, key);
  row.appendChild(label);
  let input;
  if (kind === "bool") {
    input = document.createElement("input");
    input.type = "checkbox";
    input.checked = !!val;
    input.style.cssText = "width:auto;min-height:auto;accent-color:var(--blue);";
  } else if (kind === "port") {
    input = document.createElement("input");
    input.type = "number";
    input.min = "1";
    input.max = "65535";
    input.value = val == null ? "" : String(val);
    input.style.width = "110px";
  } else {
    input = document.createElement("input");
    input.type = "text";
    input.maxLength = 2048;
    input.autocomplete = "off";
    input.spellCheck = false;
    input.value = kind === "list" && Array.isArray(val)
      ? val.join(", ") : (val == null ? "" : String(val));
  }
  input.dataset.chanField = key;
  if (key === "enabled") input.classList.add("chan-enabled");
  row.appendChild(input);
  return row;
}

function renderChannels() {
  const list = document.getElementById("chanList");
  if (!list) return;
  const base = (settings.channels && typeof settings.channels === "object")
    ? settings.channels : {};
  list.textContent = "";
  Object.keys(CHAN_SCHEMA).forEach(route => {
    const sub = (base[route] && typeof base[route] === "object") ? base[route] : {};
    const blk = document.createElement("div");
    blk.dataset.chanRoute = route;
    blk.style.cssText =
      "margin-top:10px;padding-top:8px;border-top:1px dashed var(--line);";
    const head = document.createElement("div");
    head.className = "ctl-row token-row";
    const nm = document.createElement("span");
    nm.textContent = route;           // server route id: data, never translated
    nm.style.cssText =
      "font-family:var(--mono);font-size:var(--fs-sub);letter-spacing:.06em;color:var(--navy);";
    const chip = document.createElement("span");
    chip.className = "chat-badge";
    chip.dataset.chanChip = route;
    head.appendChild(nm);
    head.appendChild(chip);
    blk.appendChild(head);
    /* Lane N (E3): inbound poll-health note — hidden until paintChanChips
       sees an object `inbound_health` (shape-hide when absent). */
    const note = document.createElement("div");
    note.className = "stat-note chan-inbound";
    note.dataset.chanInbound = route;
    note.hidden = true;
    blk.appendChild(note);
    /* Car X-1: outbound delivery note — hidden until paintChanChips sees an
       object `outbound_health` (same shape-hide rule as inbound). */
    const onote = document.createElement("div");
    onote.className = "stat-note chan-outbound";
    onote.dataset.chanOutbound = route;
    onote.hidden = true;
    blk.appendChild(onote);
    /* Car X-2: credential-check note + its explicit trigger. "The key works"
       and "something was delivered" (X-1) are different claims, so they get
       different lines. Hidden until a probe outcome exists (shape-hide). */
    const vnote = document.createElement("div");
    vnote.className = "stat-note chan-verify";
    vnote.dataset.chanVerifyNote = route;
    vnote.hidden = true;
    blk.appendChild(vnote);
    /* Car AA-1: static topology note — "the settings contradict themselves".
       Hidden until the server hands over a non-empty list (shape-hide). */
    const tnote = document.createElement("div");
    tnote.className = "stat-note chan-topology";
    tnote.dataset.chanTopology = route;
    tnote.hidden = true;
    blk.appendChild(tnote);
    const vbtn = document.createElement("button");
    vbtn.type = "button";
    vbtn.className = "chan-verify-btn";
    vbtn.dataset.chanVerify = route;
    vbtn.textContent = t("chan.verify.btn", "CHECK CREDENTIALS");
    vbtn.setAttribute("aria-label",
      t("chan.verify.aria", "Check credentials for {route}")
        .replace("{route}", route));
    blk.appendChild(vbtn);
    /* car I: the per-route region note (shape-hidden outside the cn tier) */
    const rnote = document.createElement("div");
    rnote.className = "stat-note chan-region";
    rnote.dataset.chanRegion = route;
    rnote.hidden = true;
    blk.appendChild(rnote);
    CHAN_SCHEMA[route].forEach(([key, kind]) =>
      blk.appendChild(chanField(key, kind, sub[key], route)));
    if (route === "webhook") {
      // X8: endpoint hint line (plain note, never a form label/field)
      const ep = document.createElement("div");
      ep.className = "stat-note chan-webhook";
      ep.hidden = true;
      blk.appendChild(ep);
    }
    list.appendChild(blk);
  });
  paintChanChips();
  paintRegionNotes();            // car I: cn-tier dim/notes for the fresh rows
  renderBridges();               // car AD-1: shared threads (own container)
  associateSettingsLabels();
}

/* --- car AD-1: shared threads across bots --------------------------------
   The one conversation rule is server-side (mycore/bridges.py). This card is
   two things only: a VIEW of the stored block (settings.channels.bridges) and
   an editor for it. It never parses a member, never decides what a name may
   be, and never invents a refusal sentence — the server's `problems` list is
   rendered verbatim, kind word and all. The whole list is written back on
   save (deep_merge replaces a list wholesale, and dropping the last thread
   has to persist).                                                          */
let chanBridgeFacts = null;   // GET /api/channels .bridges {bridges, problems}
let chanBridgeDirty = false;      // only a card edit attaches `bridges` to a save

function bridgeStoredList() {
  const base = (settings.channels && typeof settings.channels === "object")
    ? settings.channels : {};
  if (!Array.isArray(base.bridges)) return [];
  return base.bridges;
}

function bridgeEntries() {
  return bridgeStoredList().filter(b => b && typeof b === "object");
}

function bridgeProblemText(pr) {
  const kind = String((pr && pr.kind) || "unknown");
  const detail = [];
  if (pr && pr.name) detail.push(String(pr.name));
  if (pr && pr.member) detail.push(String(pr.member));
  const line = t("bridge.problem", "refused: {kind}").replace("{kind}", kind);
  return detail.length ? line + " \u00b7 " + detail.join(" \u00b7 ") : line;
}

function bridgeRow(entry) {
  const name = String(entry.name || "");
  const row = document.createElement("div");
  row.dataset.bridgeName = name;
  row.style.cssText =
    "margin-top:10px;padding-top:8px;border-top:1px dashed var(--line);";
  const head = document.createElement("div");
  head.className = "ctl-row token-row";
  head.style.cssText = "flex-wrap:wrap;gap:6px;min-width:0;";
  const stem = document.createElement("span");
  stem.className = "chat-badge";
  stem.dataset.bridgeKey = name;      // the shared transcript's stem
  stem.textContent = "bridge-" + name;
  stem.title = t("bridge.shared", "shared thread");
  head.appendChild(stem);
  const members = (Array.isArray(entry.members)) ? entry.members : [];
  members.forEach(m => {
    const chip = document.createElement("span");
    chip.className = "chat-badge";
    chip.dataset.bridgeMember = name;
    chip.textContent = String(m);
    head.appendChild(chip);
  });
  row.appendChild(head);
  const ctl = document.createElement("div");
  ctl.className = "ctl-row token-row";
  ctl.style.cssText = "flex-wrap:wrap;gap:6px;";
  const on = entry.mirror !== "off";
  const mirror = document.createElement("button");
  mirror.type = "button";
  mirror.dataset.bridgeMirror = name;
  mirror.setAttribute("aria-pressed", on ? "true" : "false");
  mirror.textContent = on ? t("bridge.mirrorOn", "MIRROR ON")
                          : t("bridge.mirrorOff", "MIRROR OFF");
  mirror.setAttribute("aria-label",
    t("bridge.mirrorAria", "Mirror every turn to the other members of {name}")
      .replace("{name}", name));
  const del = document.createElement("button");
  del.type = "button";
  del.dataset.bridgeDel = name;
  del.textContent = t("bridge.remove", "REMOVE");
  del.setAttribute("aria-label",
    t("bridge.removeAria", "Remove the shared thread {name}")
      .replace("{name}", name));
  ctl.appendChild(mirror);
  ctl.appendChild(del);
  row.appendChild(ctl);
  return row;
}

function bridgeAddForm() {
  const form = document.createElement("div");
  form.className = "ctl-row token-row";
  form.style.cssText = "margin-top:12px;flex-wrap:wrap;gap:6px;min-width:0;";
  const name = document.createElement("input");
  name.type = "text";
  name.maxLength = 24;
  name.autocomplete = "off";
  name.dataset.bridgeNewName = "";
  name.placeholder = t("bridge.addName", "Name (letters, digits, - and _)");
  name.setAttribute("aria-label", name.placeholder);
  name.style.width = "150px";
  const members = document.createElement("input");
  members.type = "text";
  members.autocomplete = "off";
  members.dataset.bridgeNewMembers = "";
  members.placeholder =
    t("bridge.addMembers", "Members (comma separated, route:target)");
  members.setAttribute("aria-label", members.placeholder);
  members.style.cssText = "flex:1 1 180px;min-width:0;";
  const add = document.createElement("button");
  add.type = "button";
  add.dataset.bridgeAdd = "";
  add.textContent = t("bridge.add", "ADD SHARED THREAD");
  form.appendChild(name);
  form.appendChild(members);
  form.appendChild(add);
  return form;
}

function renderBridges() {
  const card = document.getElementById("chanBridgeCard");
  const list = document.getElementById("chanBridgeList");
  if (!card || !list) return;
  // Shape-hide: a server that has no opinion about bridges renders no card.
  if (!chanBridgeFacts || typeof chanBridgeFacts !== "object") {
    card.hidden = true;
    list.textContent = "";
    return;
  }
  card.hidden = false;
  list.textContent = "";
  const entries = bridgeEntries();
  if (!entries.length) {
    const empty = document.createElement("div");
    empty.className = "stat-note";
    empty.dataset.bridgeEmpty = "";
    empty.textContent = t("bridge.empty",
      "no shared thread — every bot keeps its own conversation");
    list.appendChild(empty);
  }
  entries.forEach(entry => list.appendChild(bridgeRow(entry)));
  const rows = Array.isArray(chanBridgeFacts.problems)
    ? chanBridgeFacts.problems : [];
  const probs = document.createElement("div");
  probs.className = "stat-note in-bad";
  probs.dataset.bridgeProblems = "";
  if (rows.length) {
    probs.textContent = rows.map(bridgeProblemText).join(" \u00b7 ");
  }
  probs.hidden = rows.length === 0;
  list.appendChild(probs);
  list.appendChild(bridgeAddForm());
}

function onBridgeClick(e) {
  const tgt = e.target;
  if (!tgt || !tgt.closest) return;
  const entries = bridgeEntries();
  const mirrorBtn = tgt.closest("[data-bridge-mirror]");
  if (mirrorBtn) {
    const name = mirrorBtn.dataset.bridgeMirror;
    const entry = entries.find(b => String(b.name || "") === name);
    if (!entry) return;
    entry.mirror = (entry.mirror !== "off") ? "off" : "turn";
    chanBridgeDirty = true;
    chanDirty = true;
    renderBridges();
    return;
  }
  const delBtn = tgt.closest("[data-bridge-del]");
  if (delBtn) {
    const name = delBtn.dataset.bridgeDel;
    const base = (settings.channels && typeof settings.channels === "object")
      ? settings.channels : null;
    if (!base) return;
    base.bridges = entries.filter(b => String(b.name || "") !== name);
    chanBridgeDirty = true;
    chanDirty = true;
    renderBridges();
    return;
  }
  const addBtn = tgt.closest("[data-bridge-add]");
  if (addBtn) {
    const card = document.getElementById("chanBridgeCard");
    const nameEl = card && card.querySelector("[data-bridge-new-name]");
    const memEl = card && card.querySelector("[data-bridge-new-members]");
    const name = String((nameEl && nameEl.value) || "").trim();
    const members = String((memEl && memEl.value) || "").split(",")
      .map(s => s.trim()).filter(Boolean);
    if (!name && !members.length) return;
    if (!(settings.channels && typeof settings.channels === "object")) {
      settings.channels = {};
    }
    const base = settings.channels;
    const cur = bridgeEntries().slice();
    cur.push({ name: name, members: members, mirror: "turn" });
    base.bridges = cur;
    chanBridgeDirty = true;
    chanDirty = true;
    renderBridges();
  }
}

function paintChanChips() {
  document.querySelectorAll("#chanList [data-chan-chip]").forEach(chip => {
    const route = chip.dataset.chanChip;
    const row = chanStatusRows.find(r => r && String(r.name) === route);
    if (!row) {
      chip.textContent = t("chan.st.unknown", "status unavailable");
      chip.title = "";
      return;
    }
    chip.textContent =
      (row.enabled ? t("chan.st.enabled", "enabled")
                   : t("chan.st.disabled", "disabled")) + " · " +
      (row.configured ? t("chan.st.configured", "configured")
                      : t("chan.st.unconfigured", "not configured"));
    chip.title = row.note ? String(row.note) : "";   // server note, verbatim
  });
  paintInboundNotes();
  paintOutboundNotes();
  paintTopologyNotes();
  paintVerifyNotes();
  paintWebhookHint();
}

/* Wave 4 (X8): the INBOUND webhook endpoint hint on the webhook route row —
   read-only address + one line of usage. The secret VALUE never renders
   (slot name CHANNEL_WEBHOOK_SECRET only); an absent/unset slot reads as an
   honest disabled note. Shape-hide: no .webhook facts = nothing shown. */
function paintWebhookHint() {
  const el = document.querySelector("#chanList .chan-webhook");
  if (!el) return;
  const m = chanWebhookMeta;
  if (!m || typeof m.url !== "string" || !m.url) {
    el.hidden = true;
    el.textContent = "";
    return;
  }
  const head = t("chan.webhookEp", "inbound endpoint: ") + m.url;
  const tail = m.secret_configured === true
    ? t("chan.webhookOn",
        "auth: Authorization Bearer header carrying the CHANNEL_WEBHOOK_SECRET " +
        "value (never shown here)")
    : t("chan.webhookOff",
        "inbound disabled — set the CHANNEL_WEBHOOK_SECRET slot in secrets.env " +
        "to enable");
  el.textContent = head + " · " + tail;
  el.hidden = false;
}

/* Lane N (E3): channel-row inbound poll-health note. Shape-hide discipline —
   a row without an object `inbound_health` (old backend / health read
   failed) and an outbound-only route (inbound:false) show nothing: honest
   absence beats a guessed status. States come from the server verbatim:
   healthy+cursor (green), healthy without cursor (amber, says both),
   consecutive failures (red, exact count), never polled (neutral gray). */
function inboundAgeText(sec) {
  const n = Math.round(Number(sec));
  if (!Number.isFinite(n) || n < 0) return null;
  return n < 60 ? n + "s"
    : n < 3600 ? Math.round(n / 60) + "m"
    : Math.round(n / 3600) + "h";
}

/* Car AA-1: static topology note. A row can read enabled + configured and
   still be unable to work: a bot with no channel_ids polls zero chats, a
   webhook on plain http to a remote host sends the text in cleartext, an
   SMTP port that disagrees with its TLS mode cannot complete a handshake.
   Every one of those is decidable from this machine's own settings — no
   network call, no credential — and none of them were visible before.
   Severity is per class (the only warn is the one that is a fact about
   where the daemon runs, not a defect); an unknown class prints the server's
   own word plus its key rather than inventing a sentence, and the settings
   KEY is named while its VALUE never is. Multiple findings join with " · ". */
const CHAN_TOPO_SEVERITY = {
  no_ids: "in-bad", plaintext: "in-bad", port_mismatch: "in-bad",
  bad_phone_id: "in-bad", daemon_remote: "in-warn",
};

function chanTopoText(cls, key) {
  const word = String(cls || "");
  const k = String(key || "");
  if (Object.prototype.hasOwnProperty.call(CHAN_TOPO_SEVERITY, word)) {
    return t("chan.topo." + word, word).replace("{key}", k || "?");
  }
  return word + (k ? " · " + k : "");
}

function paintTopologyNotes() {
  document.querySelectorAll("#chanList [data-chan-topology]").forEach(note => {
    const route = note.dataset.chanTopology;
    const row = chanStatusRows.find(r => r && String(r.name) === route);
    const list = (row && Array.isArray(row.topology)) ? row.topology : [];
    note.classList.remove("in-ok", "in-bad", "in-warn", "in-unknown");
    if (!list.length) { note.hidden = true; note.textContent = ""; return; }
    const parts = [];
    let worst = "in-warn";
    list.forEach(item => {
      if (!item || typeof item !== "object") return;
      const cls = String(item.class || "");
      parts.push(chanTopoText(cls, item.key));
      if (CHAN_TOPO_SEVERITY[cls] === "in-bad") worst = "in-bad";
    });
    if (!parts.length) { note.hidden = true; note.textContent = ""; return; }
    note.hidden = false;
    note.classList.add(worst);
    note.textContent = t("chan.topo.prefix", "topology: {notes}")
      .replace("{notes}", parts.join(" · "));
  });
}

function paintInboundNotes() {
  document.querySelectorAll("#chanList [data-chan-inbound]").forEach(note => {
    const route = note.dataset.chanInbound;
    const row = chanStatusRows.find(r => r && String(r.name) === route);
    const h = (row && typeof row.inbound_health === "object"
               && row.inbound_health !== null) ? row.inbound_health : null;
    note.classList.remove("in-ok", "in-bad", "in-warn", "in-unknown");
    if (!h || !row || row.inbound === false) {
      note.hidden = true; note.textContent = ""; return;
    }
    const healthy = h.healthy;
    const nRaw = Number(h.consec_fails);
    const fails = Number.isFinite(nRaw) && nRaw > 0 ? Math.trunc(nRaw) : 0;
    const age = inboundAgeText(h.last_ok_age_sec);
    let text, cls;
    if (healthy === false) {
      text = t("chan.inbound.fail", "inbound: {n} consecutive failures")
        .replace("{n}", String(fails));
      cls = "in-bad";
    } else if (healthy === true && age !== null && h.cursor) {
      text = t("chan.inbound.ok", "inbound: healthy \u00b7 {age} ago")
        .replace("{age}", age);
      cls = "in-ok";
    } else if (healthy === true && age !== null) {
      text = t("chan.inbound.nocursor",
               "inbound: healthy \u00b7 {age} ago \u00b7 no cursor yet")
        .replace("{age}", age);
      cls = "in-warn";
    } else {
      text = t("chan.inbound.never", "inbound: not polled yet");
      cls = "in-unknown";
    }
    note.hidden = false;
    note.classList.add(cls);
    note.textContent = text;
  });
}

/* Car X-1: outbound delivery note. Inbound health answers "can we still
   hear"; this answers "were we ever heard". A route that is configured but
   has never carried a message says exactly that — `configured` is a setting,
   not a delivery, and a console that shows only green settings lies by
   omission. Reasons come from the server's closed set and are translated
   through chan.rec.*; an unknown class renders as the class word itself
   rather than inventing a sentence. Shape-hide: no object, nothing shown. */
function chanReasonText(cls) {
  const key = "chan.rec." + String(cls || "");
  const known = ["ok", "disabled", "unconfigured", "refused", "failed"];
  return known.indexOf(String(cls)) >= 0
    ? t(key, String(cls)) : String(cls || "");
}

function paintOutboundNotes() {
  document.querySelectorAll("#chanList [data-chan-outbound]").forEach(note => {
    const route = note.dataset.chanOutbound;
    const row = chanStatusRows.find(r => r && String(r.name) === route);
    const h = (row && typeof row.outbound_health === "object"
               && row.outbound_health !== null) ? row.outbound_health : null;
    note.classList.remove("in-ok", "in-bad", "in-warn", "in-unknown");
    if (!h) { note.hidden = true; note.textContent = ""; return; }
    const nOk = Number(h.ok_count);
    const okCount = Number.isFinite(nOk) && nOk > 0 ? Math.trunc(nOk) : 0;
    const nFails = Number(h.consec_fails);
    const fails = Number.isFinite(nFails) && nFails > 0 ? Math.trunc(nFails) : 0;
    const okAge = inboundAgeText(h.ok_age_sec);
    const failAge = inboundAgeText(h.fail_age_sec);
    let text, cls;
    if (okCount > 0 && fails === 0) {
      text = t("chan.out.ok", "outbound: delivered \u00b7 {age} ago \u00b7 {n} total")
        .replace("{age}", okAge === null ? "?" : okAge)
        .replace("{n}", String(okCount));
      cls = "in-ok";
    } else if (okCount > 0) {
      text = t("chan.out.failSince",
               "outbound: {n} failed since the last delivery ({age} ago)")
        .replace("{n}", String(fails))
        .replace("{age}", okAge === null ? "?" : okAge);
      cls = "in-bad";
    } else if (h.ever === true) {
      text = t("chan.out.never",
               "outbound: never delivered \u00b7 last attempt {age} ago ({why})")
        .replace("{age}", failAge === null ? "?" : failAge)
        .replace("{why}", chanReasonText(h.last_reason));
      cls = "in-bad";
    } else {
      text = t("chan.out.none", "outbound: never attempted");
      cls = "in-unknown";
    }
    note.hidden = false;
    note.classList.add(cls);
    note.textContent = text;
  });
}

/* Car X-2: credential-check note. Five honest outcomes, one per class the
   server can record:
     ok            the key opened the door (and nothing was sent)
     no_credentials a slot or setting is empty — the check never ran
     disabled       the route is off
     unauthorized / rejected / unreachable
                    the door did not open, and we say which way it failed
     unsupported    this route has no read-only call at all
   Nothing on record = no line: "never checked" is silence, not a green tick. */
function chanVerifyText(cls) {
  const word = String(cls || "");
  const known = ["ok", "disabled", "no_credentials", "unauthorized",
                 "rejected", "unreachable", "unsupported", "unknown"];
  if (known.indexOf(word) >= 0) return t("chan.verify.cls." + word, word);
  // An unseen class is EVIDENCE, not an invitation to invent a sentence:
  // print the word the server chose and let the reader judge it.
  return word || t("chan.verify.cls.unknown", "unknown outcome");
}

function paintVerifyNotes() {
  document.querySelectorAll("#chanList [data-chan-verify-note]").forEach(note => {
    const route = note.dataset.chanVerifyNote;
    const row = chanStatusRows.find(r => r && String(r.name) === route);
    const v = (row && typeof row.credential_check === "object"
               && row.credential_check !== null) ? row.credential_check : null;
    note.classList.remove("in-ok", "in-bad", "in-warn", "in-unknown");
    if (!v || v.checked !== true) {
      note.hidden = true; note.textContent = ""; return;
    }
    const cls = String(v.class || "unknown");
    const age = inboundAgeText(v.checked_age_sec);
    const baseCls = cls === "ok" ? "in-ok"
      : (cls === "unsupported" ? "in-unknown" : "in-bad");
    const prefix = t("chan.verify.prefix", "credentials: {state}");
    let state;
    if (cls === "ok") {
      state = t("chan.verify.okAt", "valid · checked {age} ago")
        .replace("{age}", age === null ? "?" : age);
    } else if (cls === "unsupported") {
      state = chanVerifyText(cls);          // no age: nothing was checked
    } else {
      state = chanVerifyText(cls) +
        (age === null ? "" : " · " +
          t("chan.verify.at", "checked {age} ago").replace("{age}", age));
    }
    note.hidden = false;
    note.classList.add(baseCls);
    note.textContent = prefix.replace("{state}", state);
  });
}

async function chanVerify(route) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const note = document.querySelector(
    `#chanList [data-chan-verify-note="${route}"]`);
  const btn = document.querySelector(`#chanList [data-chan-verify="${route}"]`);
  if (!token) {
    if (note) {
      note.hidden = false;
      note.className = "stat-note chan-verify in-bad";
      note.textContent = t("cred.needToken",
        "access token required — set it in Access");
    }
    return;
  }
  const busy = t("chan.verify.working", "checking…");
  if (btn) { btn.disabled = true; btn.textContent = busy; }
  if (note) {
    note.hidden = false;
    note.className = "stat-note chan-verify in-unknown";
    note.textContent = busy;
  }
  try {
    const res = await fetch("/api/channels/verify", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ route: route }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.ok && typeof body.credential_check === "object"
        && body.credential_check) {
      // Paint from the server's record, not from our guess: re-read the rows
      // so the line matches what the next page load will show.
      const rows = chanStatusRows.filter(r => r && String(r.name) !== route);
      const row = chanStatusRows.find(r => r && String(r.name) === route);
      if (row) row.credential_check = body.credential_check;
      chanStatusRows = rows.concat(row ? [row] : []);
      paintVerifyNotes();
      // car AE-1: the visible line is the evidence you can read later; this
      // region is the ONE announcement of the action, so nothing is read twice.
      // An answer with nothing paintable says nothing rather than clearing.
      if (note && note.textContent) srAnnounce("actAnnounce", note.textContent);
      return;
    }
    const details = Array.isArray(body.details) ? body.details : [];
    const detail = details.length ? details.join("; ")
      : (body.error || ("HTTP " + res.status));
    if (note) {
      note.className = "stat-note chan-verify in-bad";
      note.textContent = res.status + " · " + detail;   // verbatim
      srAnnounce("actAnnounce", note.textContent);
    }
  } catch (e) {
    if (note) {
      note.className = "stat-note chan-verify in-bad";
      note.textContent = String(e).slice(0, 80);
      srAnnounce("actAnnounce", note.textContent);
    }
  } finally {
    if (btn) {
      btn.disabled = false;
      btn.textContent = t("chan.verify.btn", "CHECK CREDENTIALS");
    }
  }
}

async function loadChanStatus() {
  try {
    const body = await fetch("/api/channels").then(r => r.json());
    chanStatusRows = (body && Array.isArray(body.channels)) ? body.channels : [];
    // X8: read-only endpoint facts ride the same fetch; absent = shape-hide
    chanWebhookMeta = (body && typeof body.webhook === "object" && body.webhook)
      ? body.webhook : null;
    // Car AD-1: the server normalizes the stored block; the card renders that
    // promise and its refusal list. Absent = shape-hide (an older server).
    chanBridgeFacts = (body && typeof body.bridges === "object" && body.bridges)
      ? body.bridges : null;
  } catch (e) {
    chanStatusRows = [];
    chanWebhookMeta = null;
    chanBridgeFacts = null;
  }
  paintChanChips();
  renderBridges();
  renderOrch();                 // Lane I: channel count rides this fetch
}

/* The channels block joins the payload ALL-OR-NOTHING on the server, so the
   form always sends the full 9-route tree — but only when a field really
   changed, keeping the blast radius of one edit minimal. */
function channelsPayload() {
  const out = {};
  const base = (settings.channels && typeof settings.channels === "object")
    ? settings.channels : {};
  Object.keys(CHAN_SCHEMA).forEach(route => {
    const blk = document.querySelector(`#chanList [data-chan-route="${route}"]`);
    if (!blk) return;
    const sub = {};
    const stored = (base[route] && typeof base[route] === "object") ? base[route] : {};
    CHAN_SCHEMA[route].forEach(([key, kind]) => {
      const input = blk.querySelector(`[data-chan-field="${key}"]`);
      if (!input) return;
      if (kind === "bool") {
        sub[key] = !!input.checked;
      } else if (kind === "list") {
        sub[key] = String(input.value || "").split(",")
          .map(s => s.trim()).filter(Boolean).slice(0, 256);
      } else if (kind === "port") {
        const n = parseInt(input.value, 10);
        const fallback = parseInt(stored[key], 10);
        const dflt = key === "smtp_port" ? 587 : 993;
        sub[key] = Number.isFinite(n) ? n
          : (Number.isFinite(fallback) ? fallback : dflt);
      } else {
        sub[key] = String(input.value || "").trim();
      }
    });
    out[route] = sub;
  });
  /* Car AD-1: the shared-thread list is written back WHOLE and only when the
     card was edited. Any other channel edit must not rewrite it: the GET view
     only carries the entries the server accepted, so an unrelated save would
     silently delete the hand-edited leftovers the problems line is telling
     the owner about. */
  if (chanBridgeDirty) out.bridges = bridgeStoredList();
  return out;
}

async function chanSendTest() {
  const msg = document.getElementById("chanTestMsg");
  const btn = document.getElementById("chanTestBtn");
  if (!msg) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("cred.needToken", "access token required — set it in Access");
    return;
  }
  const route = (document.getElementById("chanTestRoute") || {}).value || "";
  const target = ((document.getElementById("chanTestTarget") || {}).value || "").trim();
  const text = ((document.getElementById("chanTestText") || {}).value || "").trim();
  if (btn) btn.disabled = true;
  msg.className = "save-state";
  msg.textContent = t("chan.testWorking", "sending…");
  try {
    const res = await fetch("/api/channels/send", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ route: route, target: target, text: text }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.ok && body.ok === true) {
      msg.className = "save-state";
      msg.textContent = t("chan.testOk", "sent ✓");
      return;
    }
    const details = Array.isArray(body.details) ? body.details : [];
    const detail = details.length ? details.join("; ")
      : (body.error || ("HTTP " + res.status));
    msg.className = "save-state err";
    msg.textContent = res.status + " · " + detail;   // 409/400/502 verbatim
  } catch (e) {
    msg.className = "save-state err";
    msg.textContent = String(e).slice(0, 80);
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* ---------------------------------------------------------- event hooks -- */
function hookRowEl(cmd, timeout) {
  const row = document.createElement("div");
  row.className = "ctl-row token-row";
  row.dataset.hookRow = "1";
  row.style.marginTop = "6px";
  const ta = document.createElement("textarea");
  ta.className = "hook-cmd evo-input evo-body";
  ta.rows = 2;
  ta.style.cssText = "flex:1 1 220px;min-width:0;min-height:44px;";
  ta.dataset.i18nPh = "hook.cmdPh";
  ta.placeholder = t("hook.cmdPh",
    "one argv element per line — executed directly, never through a shell");
  ta.value = Array.isArray(cmd) ? cmd.join("\n") : "";
  const lab = document.createElement("label");
  lab.dataset.i18n = "hook.timeout";
  lab.textContent = t("hook.timeout", "Timeout (s)");
  const to = document.createElement("input");
  to.type = "number";
  to.className = "hook-timeout";
  to.min = "1";
  to.max = "30";
  to.placeholder = "5";
  to.value = (typeof timeout === "number" && timeout >= 1 && timeout <= 30)
    ? String(timeout) : "";
  to.style.width = "84px";
  row.appendChild(ta);
  row.appendChild(lab);
  row.appendChild(to);
  return row;
}

function hookCountOf(blk) {
  let n = 0;
  blk.querySelectorAll(".hook-cmd").forEach(ta => {
    if (String(ta.value || "").split("\n").some(line => line.trim())) n += 1;
  });
  return n;
}

function paintHookCount(chip) {
  chip.textContent = t("hook.count", "{n} hook(s)")
    .replace("{n}", chip.dataset.n || "0");
}

function updateHookCount(blk) {
  const chip = blk.querySelector("[data-hook-count]");
  if (!chip) return;
  chip.dataset.n = String(hookCountOf(blk));
  paintHookCount(chip);
}

function updateHookCounts() {
  document.querySelectorAll("#hookList [data-hook-event]").forEach(updateHookCount);
}

function renderHooks() {
  const list = document.getElementById("hookList");
  if (!list) return;
  const stored = (settings.hooks && typeof settings.hooks === "object")
    ? settings.hooks : {};
  list.textContent = "";
  HOOK_EVENTS.forEach(ev => {
    const entries = Array.isArray(stored[ev]) ? stored[ev] : [];
    const blk = document.createElement("div");
    blk.dataset.hookEvent = ev;
    blk.style.cssText =
      "margin-top:10px;padding-top:8px;border-top:1px dashed var(--line);";
    const head = document.createElement("div");
    head.className = "ctl-row token-row";
    const nm = document.createElement("span");
    nm.textContent = ev;              // server event id: data, never translated
    nm.style.cssText =
      "font-family:var(--mono);font-size:var(--fs-sub);letter-spacing:.06em;color:var(--navy);";
    const chip = document.createElement("span");
    chip.className = "chat-badge";
    chip.dataset.hookCount = ev;
    const add = document.createElement("button");
    add.type = "button";
    add.className = "btn";
    add.dataset.i18n = "hook.add";
    add.textContent = t("hook.add", "+ ADD");
    add.addEventListener("click", () => {
      blk.appendChild(hookRowEl([], null));
      associateSettingsLabels();       // the fresh row's timeout label
      hookDirty.add(ev);
      updateHookCount(blk);
    });
    head.appendChild(nm);
    head.appendChild(chip);
    head.appendChild(add);
    blk.appendChild(head);
    const rows = entries.length ? entries : [null];
    rows.forEach(en => {
      const cmd = en && Array.isArray(en.cmd) ? en.cmd : [];
      const to = en && typeof en.timeout === "number" ? en.timeout : null;
      blk.appendChild(hookRowEl(cmd, to));
    });
    list.appendChild(blk);
  });
  updateHookCounts();
  associateSettingsLabels();
}

/* Only the events the operator edited enter the payload; an event whose
   rows are all empty saves [] (that clears the event on the server). */
function hooksPayload() {
  if (!hookDirty.size) return null;
  const out = {};
  hookDirty.forEach(ev => {
    const blk = document.querySelector(`#hookList [data-hook-event="${ev}"]`);
    if (!blk) return;
    const entries = [];
    blk.querySelectorAll("[data-hook-row]").forEach(w => {
      const ta = w.querySelector(".hook-cmd");
      const cmd = String((ta && ta.value) || "").split("\n")
        .map(s => s.trim()).filter(Boolean).slice(0, 32);
      if (!cmd.length) return;
      const to = parseInt((w.querySelector(".hook-timeout") || {}).value, 10);
      entries.push({ cmd: cmd, timeout: Number.isFinite(to) ? to : 5 });
    });
    out[ev] = entries;
  });
  return Object.keys(out).length ? out : null;
}

/* -------------------------------------------- usage / mycore extras ---- */
function renderToolsOff() {
  const grid = document.getElementById("toolsOffList");
  const labRow = document.getElementById("toolsOffRow");
  if (!grid) return;
  const mc = (capsData && capsData.mycore && typeof capsData.mycore === "object")
    ? capsData.mycore : null;
  const known = (mc && Array.isArray(mc.known_tools) && mc.known_tools.length)
    ? mc.known_tools.filter(n => typeof n === "string").slice().sort() : null;
  if (!known) {            // field absent in this build -> hide the grid, honestly
    grid.hidden = true;
    grid.style.cssText = "";   // no inline display may beat the [hidden] rule
    if (labRow) { labRow.hidden = true; labRow.style.display = "none"; }
    return;
  }
  // .ctl-row carries an author `display:flex`, so [hidden] alone would not
  // hide the label row — clear it with an inline display instead.
  if (labRow) { labRow.hidden = false; labRow.style.display = ""; }
  grid.hidden = false;
  const myc = (settings.mycore && typeof settings.mycore === "object")
    ? settings.mycore : {};
  const off = new Set(Array.isArray(myc.tools_off) ? myc.tools_off : []);
  grid.textContent = "";
  grid.style.cssText = "display:grid;" +
    "grid-template-columns:repeat(auto-fill,minmax(150px,1fr));" +
    "gap:6px 12px;margin-bottom:12px;";
  known.forEach(name => {
    const lab = document.createElement("label");
    // car W-1: the row is a TAP TARGET, so its box lives in the stylesheet
    // (the mobile block grows it to 24px); an inline style could not be
    // overridden by a media query.
    lab.className = "tool-off-row";
    const cb = document.createElement("input");
    cb.type = "checkbox";
    cb.className = "tool-off";
    cb.value = name;
    cb.checked = off.has(name);       // checked = the tool is disabled
    lab.appendChild(cb);
    lab.appendChild(document.createTextNode(name));
    grid.appendChild(lab);
  });
}

function toolsOffValue() {
  const grid = document.getElementById("toolsOffList");
  if (!grid || grid.hidden) return null;
  const out = [];
  grid.querySelectorAll("input.tool-off").forEach(cb => {
    if (cb.checked) out.push(cb.value);
  });
  return out.slice(0, 32);
}

function renderEnvOverride() {
  const el = document.getElementById("envOverrideChip");
  if (!el) return;
  const names = (capsData && Array.isArray(capsData.env_overrides))
    ? capsData.env_overrides.filter(n => typeof n === "string") : [];
  if (!names.length) {      // field absent or empty -> the note stays hidden
    el.hidden = true;
    el.textContent = "";
    return;
  }
  el.hidden = false;
  el.textContent = t("ctl.envOverride",
    "Environment overrides: {names} — the console value may be ignored")
    .replace("{names}", names.join(", "));
}

function mycoreExtraPayload() {
  const out = {};
  // Car 4 (D6): the decision endpoint row — its own flag, its own block.
  if (decDirty) {
    const v = id => (((document.getElementById(id) || {}).value || "").trim());
    const on = id => ((document.getElementById(id) || {}).getAttribute
      ("aria-pressed") === "true");
    out.decision = { enabled: on("decToggle"), url: v("decUrl"),
                     model: v("decModel"), router_model: v("decRouter") };
  }
  // v0.5.55: the endpoint manager sets epDirty (NOT mycDirty) on row edits,
  // so the whole block must wake for either flag — otherwise an ADD + url
  // save would ship a payload without `endpoints` and silently write nothing.
  if (mycDirty || epDirty) {
    const g = id => ((document.getElementById(id) || {}).value || "");
    out.context_dirs = g("mycContextDirs").trim();
    out.mcp = g("mycMcp").trim();
    out.shell = g("mycShell").trim();
    // car C: sub-agent bounds — an empty box omits the key (partial patch
    // deep-merges); a typed integer is sent as-is and the SERVER's range
    // grammar refuses an out-of-range value verbatim.
    const subPar = parseInt(g("subParInput"), 10);
    const subIters = parseInt(g("subItersInput"), 10);
    const subBlock = {};
    if (Number.isInteger(subPar)) subBlock.max_parallel = subPar;
    if (Number.isInteger(subIters)) subBlock.max_iters = subIters;
    if (Object.keys(subBlock).length) out.subagent = subBlock;
    // v0.5.55 dual-track: the endpoint manager and the one-line spec are two
    // representations of the SAME chain — the server refuses both non-empty
    // in one patch, so the payload always pairs a non-empty endpoints array
    // with an empty upstreams (and vice versa). An empty array still ships
    // when the panel had rows before (deep_merge replaces lists wholesale —
    // that is how stored rows get CLEARED).
    const stored = (settings.mycore && typeof settings.mycore === "object")
      ? settings.mycore : {};
    const hasRows = Array.isArray(epRows)
      && epRows.some(r => r && String(r.url || "").trim());
    if (epDirty || hasRows) {
      out.endpoints = epRows
        .filter(r => r && String(r.url || "").trim())
        .map(r => {
          const e = { url: String(r.url).trim() };
          const m = String(r.model || "").trim();
          if (m) e.model = m;
          const k = (Array.isArray(r.keys) ? r.keys : [])
            .filter(s => typeof s === "string" && s).slice(0, 8);
          if (k.length) e.keys = k;
          // v0.5.124: a declared cap is sent even when it is 0 ("no cap
          // here"); an untouched (inheriting) field is never written, so a
          // save cannot silently invent a cap or drop an inherited one.
          if (Number.isInteger(r.rpm)) e.rpm = r.rpm;
          if (Number.isInteger(r.tpm)) e.tpm = r.tpm;
          return e;
        });
      out.upstreams = "";
    } else {
      out.upstreams = g("mycUpstreams").trim();
      if (Array.isArray(stored.endpoints) && stored.endpoints.length)
        out.endpoints = [];      // rows existed server-side: clear them too
    }
    // rotation / rate caps: only ship what really changed (untouched form
    // never rewrites the document — B1 discipline).
    const rot = ((document.getElementById("mycRotation") || {}).value || "");
    if (rot !== (stored.rotation || "")) out.rotation = rot;
    const capOf = (id, ceiling) => {
      const raw = parseInt(((document.getElementById(id) || {}).value || ""), 10);
      return Number.isFinite(raw) ? Math.min(ceiling, Math.max(0, raw)) : 0;
    };
    const rpm = capOf("mycMaxRpm", 1000);
    if (rpm !== (Number(stored.max_rpm) || 0)) out.max_rpm = rpm;
    const tpm = capOf("mycMaxTpm", 10000000);
    if (tpm !== (Number(stored.max_tpm) || 0)) out.max_tpm = tpm;
    const mEl = document.getElementById("mycModels");
    if (mEl) {
      const list = String(mEl.value || "").split(",").map(s => s.trim())
        .filter(Boolean).slice(0, 32);
      const had = Array.isArray(stored.models) && stored.models.length;
      if (list.length || had) out.models = list;
    }
    const bEl = document.getElementById("mycBudget");
    if (bEl && String(bEl.value || "").trim() !== "") {
      const n = parseInt(bEl.value, 10);
      if (Number.isFinite(n)) out.budget = n;   // server enforces 4000..1000000
    }
    const tEl = document.getElementById("mycTimeout");
    if (tEl && String(tEl.value || "").trim() !== "") {
      const n = parseInt(tEl.value, 10);
      // untouched default (120) never rides along — B1 dirty-block discipline;
      // the server enforces 5..600 and its refusal is the honest signal
      if (Number.isFinite(n) && n !== (Number(stored.timeout) || 120)) {
        out.timeout = n;
      }
    }
    const mxEl = document.getElementById("mycMaxTokens");
    if (mxEl && String(mxEl.value || "").trim() !== "") {
      const n = parseInt(mxEl.value, 10);
      // untouched default (4096) never rides along — same dirty-block rule;
      // the server enforces 128..65536 and its refusal is the honest signal
      if (Number.isFinite(n) && n !== (Number(stored.max_tokens) || 4096)) {
        out.max_tokens = n;
      }
    }
    // X12/X15 opt-in switches: they enter the payload only when they really
    // say something (a non-zero day count, or a stored value being cleared) —
    // an untouched default never rides along and never rewrites the document.
    const pEl = document.getElementById("mycPrune");
    if (pEl) {
      const n = parseInt(pEl.value, 10);
      const days = Number.isFinite(n) ? Math.min(3650, Math.max(0, n)) : 0;
      if (days !== 0 || stored.session_prune_days) out.session_prune_days = days;
    }
    const eEl = document.getElementById("mycEffort");
    if (eEl) {
      const eff = eEl.value || "";
      if (eff || stored.reasoning_effort) out.reasoning_effort = eff;
    }
  }
  if (toolsDirty) {
    const off = toolsOffValue() || [];
    const myc = (settings.mycore && typeof settings.mycore === "object")
      ? settings.mycore : {};
    const stored = Array.isArray(myc.tools_off) ? myc.tools_off : [];
    // an empty list is sent only when it really clears a stored list — the
    // server refuses tools_off: [] (1..32) and says so honestly
    if (off.length || stored.length) out.tools_off = off;
  }
  return Object.keys(out).length ? out : null;
}

/* Builds the settings values of the panels once at boot (after
   GET /api/settings resolved). Programmatic value writes fire no input
   events, so no dirty flag is raised here. */

/* car 7 (D11): dirty marks for the guardrails + obedience blocks. Attached
   once (initSettingsPanels can run again after a restore). */
let _guardObedWired = false;
function wireGuardObed() {
  if (_guardObedWired) return;
  _guardObedWired = true;
  ["grUsdDay", "grTokenDay"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", () => { guardDirty = true; });
  });
  // Car B-3: the per-chat cap fields ride the same contract (checkbox = change).
  ["grChatTokensDay", "grChatUsdDay", "grChatExempt"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", () => { chatDirty = true; });
  });
  const chatOnEl = document.getElementById("grChatEnabled");
  if (chatOnEl) chatOnEl.addEventListener("change", () => { chatDirty = true; });
  ["obRules", "obForbidden"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", () => { obedDirty = true; });
  });
}

/* D2 ledger car: the opt-out switch marks dirty like every other settings
   block; the status face reads GET /api/ledger (last report day + install-id
   prefix) and is fail-soft — a network error keeps the last good paint. */
function wireLedger() {
  if (_ledgerWired) return;
  _ledgerWired = true;
  const el = document.getElementById("ledToggle");
  if (el) el.addEventListener("change", () => { ledDirty = true; });
}

let ledgerStatusData = null;
async function loadLedgerStatus() {
  try {
    ledgerStatusData = await fetch("/api/ledger").then(r => r.json());
  } catch (e) { /* keep last paint */ }
  paintLedgerStatus();
}

function paintLedgerStatus() {
  const doc = ledgerStatusData;
  if (!doc || typeof doc !== "object") return;
  const last = document.getElementById("ledLastStat");
  if (last) last.textContent = doc.last_report || t("led.never", "never");
  const idEl = document.getElementById("ledIdStat");
  if (idEl) {
    idEl.textContent = doc.install_id_prefix
      ? doc.install_id_prefix + "…" : t("led.noId", "not generated yet");
  }
  const status = document.getElementById("ledStatus");
  if (status) {
    status.textContent = doc.enabled
      ? t("led.on", "reporting ON — one anonymous report per day")
      : t("led.off", "reporting OFF — nothing leaves this machine");
  }
}

/* car V-1: the action ladder. The console is the READER of the ledger the
   agent's own `ladder` tool writes, so nothing on this page can invent a
   measurement it never observed. Two honest shapes matter here: a step this
   build has no executor for names the MISSING piece (never a 0% rate), and a
   step nobody has tried says "not tried yet" rather than "0 of 0 worked".
   The status line states where the file lives, in one sentence. */
/* car V-7a: the eyes. The console can turn the permission on and say what the
   machine would read with — it can NEVER ask for a look from here (the read
   face returns capability only), so no page can pull another program's text
   into a browser tab. Four honest states, in this order: no reader on this
   platform > switched off > on but unsaved > on. */
let eyesData = null;
let eyesDirty = false;

async function loadEyesStatus() {
  try {
    eyesData = await fetch("/api/eyes", { cache: "no-store" })
      .then(r => (r.ok ? r.json() : null));
  } catch (e) { /* keep the last paint: an offline console still shows the
                  stored switch, which is the fact that matters */ }
  paintEyesState();
}

function eyesBackendName(code) {
  return t("eyes.backend." + String(code || "none"),
           t("eyes.backend.none", "no reader"));
}

function paintEyesState() {
  const el = document.getElementById("eyesState");
  if (!el) return;
  const tog = document.getElementById("eyesOn");
  const boxed = tog ? tog.checked === true : false;
  el.classList.remove("err");
  const d = eyesData;
  if (!d) {
    el.textContent = t("eyes.state.unknown",
      "The eyes could not report their own state \u2014 the settings page "
      + "still works, but nothing here can be trusted until the next reload.");
    el.classList.add("err");
    return;
  }
  if (!d.available) {
    el.textContent = t("eyes.state.missing",
      "This machine cannot look yet: {w} The switch stays off, and the rest of "
      + "the product does not depend on it.").replace("{w}", String(d.why || ""));
    el.classList.add("err");
    return;
  }
  if (!boxed) {
    el.textContent = t("eyes.state.off",
      "Off. Nothing is read until you turn this on, and turning it on is the "
      + "only thing that lets the dog see another window.");
    return;
  }
  const live = t("eyes.state.on",
    "On \u2014 reading with {b}. It can look (labels only, {n} controls at "
    + "most) and cannot touch: no click, no key, no screenshot.")
    .replace("{b}", eyesBackendName(d.backend))
    .replace("{n}", String(d.max_elements || 200));
  el.textContent = d.enabled === true ? live
    : live + " " + t("eyes.unsaved",
                     "Not saved yet \u2014 press Save to let it read.");
}

function wireEyes() {
  const tog = document.getElementById("eyesOn");
  if (!tog || tog.dataset.wired) return;
  tog.dataset.wired = "1";
  tog.addEventListener("change", () => { eyesDirty = true; paintEyesState(); });
}

/* car HOME-1: the house. The console can turn the permission on, name the
   address and READ the list — and it can never act, because no route exists
   that turns anything on. Six honest states, in this order: nothing answered
   > switched off > an edit that is not saved > missing parts > a refused
   token > an unreachable hub > a list. The rows show five fields and no
   attributes: a Home Assistant attribute bag can carry a camera address with
   a token inside it, and a console that prints "everything the hub said" is
   a console that leaks what it prints. */
let homeData = null;
let homeDirty = false;
let homeMaxEntities = null;   // remembered: a save must keep the stored bound

async function loadHomeStatus() {
  try {
    homeData = await fetch("/api/home", { cache: "no-store" })
      .then(r => (r.ok ? r.json() : null));
  } catch (e) { /* keep the last paint: an offline console still says what it
                  last knew, which is the fact that matters */ }
  paintHomeState();
  loadHomePlans();               // the queue is painted with the same read
}

function homeEntityRow(row) {
  const unit = row.unit ? " " + String(row.unit) : "";
  const changed = row.changed ? String(row.changed) : "";
  return '<div class="ladder-row" data-home-entity="' +
    escapeHtml(String(row.entity_id || "")) + '"><span>' +
    escapeHtml(String(row.name || row.entity_id || "")) + '</span>' +
    '<span class="what">' + escapeHtml(String(row.entity_id || "")) +
    '</span><span>' + escapeHtml(String(row.state || "") + unit) +
    '</span>' + (changed
      ? '<span class="what" title="' + escapeHtml(changed) + '">' +
        escapeHtml(t("home.changed", "changed {t}").replace("{t}",
          changed.slice(0, 16).replace("T", " "))) + '</span>'
      : "") + '</div>';
}

function paintHomeState() {
  const el = document.getElementById("homeState");
  const rowsBox = document.getElementById("homeRows");
  if (!el || !rowsBox) return;
  el.classList.remove("err");
  const tog = document.getElementById("homeOn");
  const boxed = tog ? tog.checked === true : false;
  const d = homeData;
  rowsBox.innerHTML = "";
  if (!d) {
    el.textContent = t("home.state.unknown",
      "The house could not report its own state — this page still works, but "
      + "nothing here can be trusted until the next read.");
    el.classList.add("err");
    return;
  }
  if (!boxed) {
    el.textContent = t("home.state.off",
      "Off. Nothing is read until you turn this on, and the rest of the "
      + "product does not depend on it.");
    return;
  }
  if (homeDirty) {
    el.textContent = t("home.unsaved",
      "Not saved yet — press Save, then READ AGAIN to look at the house.");
    return;
  }
  const state = String(d.state || "unknown");
  if (state === "unconfigured") {
    const missing = Array.isArray(d.missing) ? d.missing : [];
    const parts = [];
    if (missing.indexOf("base_url") >= 0) {
      parts.push(t("home.needUrl",
        "type your Home Assistant address above (for example "
        + "http://homeassistant.local:8123)"));
    }
    if (missing.indexOf("HA_TOKEN") >= 0) {
      parts.push(t("home.needToken",
        "add HA_TOKEN in the Connections card — in Home Assistant open your "
        + "profile, Security, and create a long-lived access token"));
    }
    el.textContent = t("home.state.unconfigured",
      "Not set up yet — {m}.").replace("{m}", parts.join("; "));
    return;
  }
  if (state === "unauth") {
    el.textContent = t("home.state.unauth",
      "The hub answered but refused the token: HA_TOKEN is wrong or was "
      + "revoked. Create a new long-lived token and paste it in Connections.");
    el.classList.add("err");
    return;
  }
  if (state === "unreachable") {
    el.textContent = t("home.state.unreachable",
      "Could not reach the hub ({r}). Check the address above, that Home "
      + "Assistant is running, and that this computer is on the same "
      + "network.").replace("{r}", String(d.reason || ""));
    el.classList.add("err");
    return;
  }
  if (state !== "ok") {
    el.textContent = t("home.state.odd",
      "The hub answered, but not with a state list ({r}) — the address may "
      + "point at something else.").replace("{r}", String(d.reason || ""));
    el.classList.add("err");
    return;
  }
  const rows = Array.isArray(d.entities) ? d.entities : [];
  const total = typeof d.count === "number" ? d.count : rows.length;
  el.textContent = d.truncated
    ? t("home.state.okMore",
        "Read {n} of {total} entities. The rest are not hidden — they do not "
        + "fit on one page.")
        .replace("{n}", String(rows.length)).replace("{total}", String(total))
    : t("home.state.ok", "Read {n} of {total} entities.")
        .replace("{n}", String(rows.length)).replace("{total}", String(total));
  rowsBox.innerHTML = rows.map(homeEntityRow).join("");
  const sense = Array.isArray(d.sense_urls) ? d.sense_urls : [];
  if (sense.length && d.base_url) {
    const same = sense.some(u => String(u) === String(d.base_url));
    rowsBox.innerHTML += '<div class="ladder-row"><span class="what">' +
      escapeHtml(same
        ? t("home.senseSame", "the SENSE board reads the same house")
        : t("home.senseDrift", "the SENSE board reads a different house: {u}")
            .replace("{u}", String(sense[0]))) + '</span></div>';
  }
}

function wireHome() {
  const tog = document.getElementById("homeOn");
  if (tog && !tog.dataset.wired) {
    tog.dataset.wired = "1";
    tog.addEventListener("change", () => { homeDirty = true; paintHomeState(); });
  }
  const urlEl = document.getElementById("homeUrl");
  if (urlEl && !urlEl.dataset.wired) {
    urlEl.dataset.wired = "1";
    urlEl.addEventListener("input", () => { homeDirty = true; paintHomeState(); });
  }
  const btn = document.getElementById("homeRefresh");
  if (btn && !btn.dataset.wired) {
    btn.dataset.wired = "1";
    btn.addEventListener("click", () => {
      const msg = document.getElementById("homeMsg");
      if (msg) { msg.className = "save-state"; msg.textContent = ""; }
      loadHomeStatus();
      loadHomePlans();
    });
  }
}

/* car HOME-3: the door. The console can ANSWER the dog's ask; it never sends
   a service call itself — that is `mycore.homeact` on the server, fail-closed,
   behind this page's Bearer token, and the model has neither. Three honest
   shapes matter: an empty queue is a sentence rather than a blank, a row
   names the ENTITY (the friendly name from the list above, the id when that
   row is not loaded — the hub is the only party that can name its own
   things), and the answer to a press is the server's own word plus its own
   state pair. The card offers only what the module allows: the verbs and the
   window come from the payload, never from this file. */
let homePlans = null;      // {plans, ttl_sec, max_pending} | null (never loaded)
let homePlanBusy = {};     // id -> action while its POST is in flight
let homeActResult = null;  // {state, entity_id, service, from, to, why} | null

function homePlanVerb(service) {
  return t("home.plan." + String(service || ""),
           t("home.plan.unknown", "switch"));
}

function homePlanName(entityId) {
  const id = String(entityId || "");
  const rows = (homeData && Array.isArray(homeData.entities))
    ? homeData.entities : [];
  const hit = rows.find(r => String(r.entity_id || "") === id);
  return hit && hit.name ? String(hit.name) : id;
}

async function loadHomePlans() {
  try {
    const res = await fetch("/api/home/plans", { cache: "no-store" });
    const body = await res.json().catch(() => null);
    if (res.ok && body && Array.isArray(body.plans)) {
      homePlans = body;
    } else {
      homePlans = null;   // keep the last result sentence, drop the stale queue
    }
  } catch (e) { /* an offline console keeps the last paint */ }
  paintHomePlans();
}

function homePlanLeft(p) {
  const exp = Number(p && p.expires_at);
  if (!isFinite(exp)) return "";
  const left = Math.max(0, Math.floor(exp - Date.now() / 1000));
  return left > 0
    ? t("home.plan.left", "{n}s left").replace("{n}", String(left))
    : t("home.plan.expiredWord", "expired");
}

function homePlanRow(p) {
  const id = String(p.id || "");
  const verb = homePlanVerb(p.service);
  const name = homePlanName(p.entity_id);
  const busy = homePlanBusy[id];
  const yes = t("home.plan.yes", "DO IT");
  const no = t("home.plan.no", "NO");
  const said = t("home.plan.ask", "{verb} {name}")
    .replace("{verb}", verb).replace("{name}", name);
  return '<div class="ladder-row" data-home-plan="' + escapeHtml(id) + '">' +
    '<span>' + escapeHtml(said) + '</span>' +
    '<span class="what">' + escapeHtml(homePlanLeft(p)) + '</span>' +
    '<button class="btn" type="button" data-home-do="' + escapeHtml(id) +
    '" aria-label="' +
    escapeHtml(t("home.plan.yesAria", "do it: {said}").replace("{said}", said)) +
    '"' + (busy ? " disabled" : "") + '>' + escapeHtml(yes) + '</button>' +
    '<button class="btn" type="button" data-home-no="' + escapeHtml(id) +
    '" aria-label="' +
    escapeHtml(t("home.plan.noAria", "no: {said}").replace("{said}", said)) +
    '"' + (busy ? " disabled" : "") + '>' + escapeHtml(no) + '</button>' +
    '</div>';
}

function homeActSentence(r) {
  if (!r || typeof r !== "object") return "";
  const state = String(r.state || "refused");
  const verb = homePlanVerb(r.service);
  const name = homePlanName(r.entity_id);
  const from = String(r.from_state || "");
  const to = String(r.to_state || "");
  const why = String(r.reason || "");
  if (state === "ok") {
    const key = to ? "home.act.ok" : "home.act.okUnknown";
    const fallback = to
      ? "Done \u2014 {verb} {name}: was {from}, now {to}."
      : "Done \u2014 the hub accepted it; it read {from} before, and the new "
        + "state could not be read back.";
    return t(key, fallback).replace("{verb}", verb).replace("{name}", name)
      .replace("{from}", from || "\u2014").replace("{to}", to);
  }
  const falls = {
    off: "Not done \u2014 the house is switched off in Settings, Home. "
         + "Nothing was sent.",
    unconfigured: "Not done \u2014 the house has no address or no HA_TOKEN "
                  + "yet. Nothing was sent.",
    unauth: "Not done \u2014 the hub refused the token: HA_TOKEN is wrong or "
            + "was revoked. Nothing was sent.",
    unreachable: "Not done \u2014 the hub could not be reached ({why}). "
                 + "Nothing was sent.",
    refused: "Not done \u2014 {why}.",
    expired: "Not done \u2014 this request expired; ask again for a fresh one. "
             + "The house was not touched.",
    stale: "Not done \u2014 {why}. Nothing was sent.",
  };
  return t("home.act." + state, falls[state] || "Not done \u2014 {why}.")
    .replace("{why}", why || t("home.act.why", "it was refused"));
}

function paintHomePlans() {
  const box = document.getElementById("homePlans");
  const said = document.getElementById("homeActState");
  if (!box) return;
  const rows = (homePlans && Array.isArray(homePlans.plans)) ? homePlans.plans
    : [];
  const pending = rows.filter(p => p && p.status === "pending");
  box.innerHTML = pending.length
    ? pending.map(homePlanRow).join("")
    : '<div class="ladder-row"><span class="what">' +
      escapeHtml(t("home.plan.none",
        "Nothing is waiting \u2014 the dog has not asked to switch anything.")) +
      '</span></div>';
  if (said) {
    const line = homeActResult ? homeActSentence(homeActResult) : "";
    said.textContent = line;
    said.className = "stat-note" +
      (homeActResult && homeActResult.state !== "ok" ? " err" : "");
  }
}

async function homeDecide(id, action) {
  id = String(id || "");
  if (!id || homePlanBusy[id]) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {                  // same honest token rule as every write op
    homeActResult = { state: "refused", entity_id: "", service: "",
                      reason: t("save.needToken", "token required") };
    paintHomePlans();
    return;
  }
  homePlanBusy[id] = action;
  paintHomePlans();             // both buttons go inert while the POST flies
  try {
    const res = await fetch("/api/home/plans/" + encodeURIComponent(id), {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: action }) });
    const body = await res.json().catch(() => null);
    if (res.ok && body && body.result && typeof body.result === "object") {
      homeActResult = body.result;      // the house's own word and states
    } else if (res.ok && body && body.status === "rejected") {
      homeActResult = { state: "refused", entity_id: "", service: "",
                        reason: t("home.plan.refusedByYou",
                                  "you said no \u2014 nothing was sent") };
    } else {
      homeActResult = { state: "refused", entity_id: "", service: "",
                        reason: exErrText(res, body) };
    }
  } catch (e) {
    homeActResult = { state: "refused", entity_id: "", service: "",
                      reason: String(e).slice(0, 200) };
  } finally {
    delete homePlanBusy[id];
    loadHomeStatus();   // re-reads the queue AND the list the act changed; the
                        // answer the queue shows is the server's, never ours
  }
}

function wireHomePlans() {
  const box = document.getElementById("homePlans");
  if (!box || box.dataset.wired) return;
  box.dataset.wired = "1";
  box.addEventListener("click", ev => {
    const doIt = ev.target.closest("[data-home-do]");
    if (doIt) { homeDecide(doIt.getAttribute("data-home-do"), "approve"); return; }
    const no = ev.target.closest("[data-home-no]");
    if (no) homeDecide(no.getAttribute("data-home-no"), "reject");
  });
}

let ladderData = null;

async function loadLadderStatus() {
  try {
    ladderData = await fetch("/api/ladder").then(r => r.json());
  } catch (e) { /* keep the last paint */ }
  paintLadderStatus();
}

function ladderTierName(tier) {
  return t("ladder.tier." + tier, String(tier));
}

function ladderBlocked(code) {
  return t("ladder.blocked." + code,
           t("ladder.blocked.unknown", "no executor in this build"));
}

function ladderRate(row) {
  const tries = Number((row || {}).tries || 0);
  if (!tries) return t("ladder.untried", "not tried yet");
  return t("ladder.rate", "{ok} of {tries} worked")
    .replace("{ok}", String(Number((row || {}).ok || 0)))
    .replace("{tries}", String(tries));
}

function paintLadderStatus() {
  const doc = ladderData;
  const tiersBox = document.getElementById("ladderTiers");
  const tasksBox = document.getElementById("ladderTasks");
  const statusEl = document.getElementById("ladderStatus");
  if (!doc || typeof doc !== "object" || !tiersBox || !tasksBox) return;
  const tiers = Array.isArray(doc.tiers) ? doc.tiers : [];
  tiersBox.innerHTML = tiers.map(row => {
    const tier = String(row.tier || "");
    const name = '<span class="chip">' + escapeHtml(ladderTierName(tier)) +
      '</span>';
    if (row.installed === false) {
      const why = ladderBlocked(String(row.blocked || ""));
      const said = t("ladder.missing", "not installed — {why}")
        .replace("{why}", why);
      return '<div class="ladder-row" data-ladder-tier="' +
        escapeHtml(tier) + '">' + name +
        '<span class="gap">' + escapeHtml(said) + '</span></div>';
    }
    return '<div class="ladder-row" data-ladder-tier="' + escapeHtml(tier) +
      '">' + name + '<span class="what">' +
      escapeHtml(t("ladder.ready", "ready")) + '</span><span>' +
      escapeHtml(ladderRate(row)) + '</span></div>';
  }).join("");

  const tasks = Array.isArray(doc.top) ? doc.top : [];
  if (!tasks.length) {
    tasksBox.innerHTML = '<div class="ladder-row"><span class="what">' +
      escapeHtml(t("ladder.empty", "no task recorded yet — the agent writes " +
                   "one here the first time a task works")) +
      '</span></div>';
  } else {
    tasksBox.innerHTML = tasks.map(row => {
      const reused = Number(row.reused || 0);
      const reuse = reused
        ? '<span class="what">' + escapeHtml(t(
            "ladder.reused",
            "handed over {n} times without asking the model")
            .replace("{n}", String(reused))) + '</span>'
        : "";
      const tier = row.tier
        ? '<span class="chip">' +
          escapeHtml(ladderTierName(String(row.tier))) + '</span>'
        : "";
      return '<div class="ladder-row" data-ladder-task="' +
        escapeHtml(String(row.task || "")) + '"><span>' +
        escapeHtml(String(row.task || "")) + '</span>' + tier +
        '<span>' + escapeHtml(ladderRate(row)) + '</span>' + reuse +
        '</div>';
    }).join("");
  }
  if (statusEl) {
    statusEl.textContent = doc.enabled === false
      ? t("ladder.off", "the ladder is switched off — every step is asked " +
                        "again")
      : t("ladder.on", "recorded on this machine only");
  }
}

/* car V-3: the routing slots. The console is the READER of a ledger the
   console's own turns write, so nothing here can invent a saving. Three
   honest shapes matter: a slot nobody has used says "nothing routed here
   yet" rather than a 0 rate; the money answer is "not known yet" with the
   reason, because what the capable model WOULD have spent on the same words
   is not measurable from here; and an unconfigured cheap model is stated in
   words instead of showing a saving of zero. The card's only control is COPY
   — the settings line that names a cheap model, which the product never
   guesses on the owner's behalf. */
let routeData = null;

async function loadRouteStatus() {
  try {
    routeData = await fetch("/api/route").then(r => r.json());
  } catch (e) { /* keep the last paint */ }
  paintRouteStatus();
}

function routeSlotName(slot) {
  return t("route.slot." + slot, String(slot));
}

function routeModelName(model) {
  return t("route.model." + model, String(model));
}

function routeShapeName(row) {
  const parts = [];
  const len = String((row || {}).len || "");
  if (len) parts.push(t("route.shape.len." + len, len));
  if ((row || {}).attachments) {
    parts.push(t("route.shape.attach", "with an attachment"));
  }
  if ((row || {}).code) parts.push(t("route.shape.code", "with code"));
  parts.push((row || {}).first
    ? t("route.shape.first", "first turn")
    : t("route.shape.later", "later turn"));
  return parts.join(" · ");
}

function routeSettingsSnippet() {
  const doc = routeData || {};
  const cheap = String(doc.cheap_model || "");
  return '"route": {"enabled": true, "cheap_model": "' +
    (cheap || "<model-id>") + '", "deep_thinking": "' +
    String(doc.deep_thinking || "high") + '"}';
}

function paintRouteStatus() {
  const doc = routeData;
  const slotsBox = document.getElementById("routeSlots");
  const savedBox = document.getElementById("routeSaved");
  const shapesBox = document.getElementById("routeShapes");
  const statusEl = document.getElementById("routeStatus");
  const snippetBox = document.getElementById("routeSnippet");
  if (!doc || typeof doc !== "object" || !slotsBox || !savedBox) return;

  const slots = Array.isArray(doc.slots) ? doc.slots : [];
  slotsBox.innerHTML = slots.map(row => {
    const slot = String(row.slot || "");
    const turns = Number(row.turns || 0);
    const rate = Number(row.escalations || 0);
    const name = '<span class="chip">' + escapeHtml(routeSlotName(slot)) +
      '</span>';
    const model = '<span class="what">' +
      escapeHtml(routeModelName(String(row.model || ""))) + '</span>';
    const used = turns
      ? escapeHtml(t("route.turns", "{n} turns")
                   .replace("{n}", String(turns)))
      : escapeHtml(t("route.untried", "nothing routed here yet"));
    const back = rate
      ? '<span class="gap">' + escapeHtml(t("route.escalations",
          "{n} came back").replace("{n}", String(rate))) + '</span>'
      : "";
    return '<div class="ladder-row" data-route-slot="' + escapeHtml(slot) +
      '">' + name + model + '<span>' + used + '</span>' + back + '</div>';
  }).join("");

  const moved = Number(doc.moved || 0);
  const spent = doc.moved_tokens && typeof doc.moved_tokens === "object"
    ? doc.moved_tokens : {};
  const savedRows = [];
  savedRows.push('<div class="ladder-row"><span>' + escapeHtml(
    t("route.moved", "{n} turns answered by the cheap slot")
      .replace("{n}", String(moved))) + '</span></div>');
  if (moved) {
    savedRows.push('<div class="ladder-row"><span class="what">' +
      escapeHtml(t("route.movedTokens",
                   "{in} in, {out} out tokens spent there")
        .replace("{in}", String(Number(spent.in || 0)))
        .replace("{out}", String(Number(spent.out || 0)))) +
      '</span></div>');
  }
  const saved = doc.saved && typeof doc.saved === "object" ? doc.saved : {};
  const money = saved.money;
  savedRows.push('<div class="ladder-row"><span class="gap">' +
    escapeHtml(money === null || money === undefined
      ? t("route.savedUnknown", "not known yet — what the capable model " +
          "would have spent on the same words cannot be measured here")
      : String(money)) + '</span></div>');
  savedBox.innerHTML = savedRows.join("");

  const shapes = Array.isArray(doc.top) ? doc.top : [];
  if (shapesBox) {
    shapesBox.innerHTML = shapes.length
      ? shapes.map(row => {
          const turns = Number(row.turns || 0);
          const back = Number(row.escalations || 0);
          const mark = row.avoided
            ? '<span class="gap">' + escapeHtml(
                t("route.avoidedRow", "goes straight to the main model")) +
              '</span>'
            : "";
          return '<div class="ladder-row" data-route-shape="' +
            escapeHtml(String(row.shape || "")) + '"><span>' +
            escapeHtml(routeShapeName(row)) + '</span><span class="what">' +
            escapeHtml(t("route.turns", "{n} turns")
                       .replace("{n}", String(turns))) + '</span>' +
            (back ? '<span class="what">' + escapeHtml(
              t("route.escalations", "{n} came back")
                .replace("{n}", String(back))) + '</span>' : "") + mark +
            '</div>';
        }).join("")
      : '<div class="ladder-row"><span class="what">' + escapeHtml(
          t("route.empty", "no question has been routed yet")) +
        '</span></div>';
  }

  if (snippetBox) {
    const line = routeSettingsSnippet();
    const shown = doc.armed
      ? escapeHtml(t("route.armedLine",
                     "the cheap slot is {model}")
          .replace("{model}", String(doc.cheap_model || "")))
      : escapeHtml(line);
    snippetBox.innerHTML = '<div class="ladder-row"><code class="broker-cmd">' +
      shown + '</code><button type="button" class="btn route-copy" ' +
      'data-copy="' + escapeHtml(line) + '">' +
      escapeHtml(t("route.copy", "copy")) + '</button></div>';
    snippetBox.querySelectorAll(".route-copy").forEach(btn => {
      btn.addEventListener("click", () => {
        const text = btn.dataset.copy || "";
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).catch(() => {});
        }
        btn.textContent = t("route.copied", "copied");
      });
    });
  }

  if (statusEl) {
    const why = String(doc.why || "");
    statusEl.textContent = doc.armed
      ? t("route.status.armed", "routing is on — a short question goes to " +
          "the cheap slot first")
      : t("route.status." + (why || "no-cheaper-model"),
          "no cheap model is configured — every turn uses the model you set");
  }
}

/* car V-5 (routines): a routine is what a person did once, remembered as a
   sequence of presses. This card is READ-ONLY on purpose — it lists what was
   learned and copies the one line that runs it, and there is no route on this
   server that can start one. A routine holds no values either (it presses
   controls, it never types), so nothing typed once can leak out of a file. */
let routineData = null;

async function loadRoutineStatus() {
  try {
    routineData = await fetch("/api/routines", { cache: "no-store" })
      .then(r => (r.ok ? r.json() : null));
  } catch (e) { /* keep the last paint */ }
  paintRoutineStatus();
}

function paintRoutineStatus() {
  const box = document.getElementById("routineRows");
  const statusEl = document.getElementById("routineStatus");
  if (!box) return;
  const doc = routineData;
  if (!doc || typeof doc !== "object") {
    box.innerHTML = '<div class="ladder-row"><span class="what">' +
      escapeHtml(t("rt.empty",
        "No routine yet. Confirm a few presses on a screen, then learn them: " +
        "python3 -m mycore.routine learn <name> --last 3")) + '</span></div>';
    if (statusEl) statusEl.textContent = "";
    return;
  }
  const rows = Array.isArray(doc.routines) ? doc.routines : [];
  if (!rows.length) {
    box.innerHTML = '<div class="ladder-row"><span class="what">' +
      escapeHtml(t("rt.empty",
        "No routine yet. Confirm a few presses on a screen, then learn them: " +
        "python3 -m mycore.routine learn <name> --last 3")) + '</span></div>';
  } else {
    box.innerHTML = rows.map(row => {
      const n = Number(row.steps) || 0;
      const cmd = String(row.command || "");
      const preview = (Array.isArray(row.preview) ? row.preview : [])
        .join(" \u2192 ");
      return '<div class="ladder-row"><span><strong>' +
        escapeHtml(String(row.name || "")) + '</strong></span>' +
        '<span class="chip">' +
        escapeHtml(t("rt.steps", "{n} presses").replace("{n}", String(n))) +
        '</span><span class="what">' + escapeHtml(preview) + '</span>' +
        '<code class="broker-cmd">' + escapeHtml(cmd) + '</code>' +
        '<button type="button" class="btn rt-copy" data-copy="' +
        escapeHtml(cmd) + '">' +
        escapeHtml(t("broker.copy", "copy")) + '</button></div>';
    }).join("");
    box.querySelectorAll(".rt-copy").forEach(btn => {
      btn.addEventListener("click", () => {
        const text = btn.dataset.copy || "";
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).catch(() => {});
        }
        btn.textContent = t("broker.copied", "copied");
      });
    });
  }
  if (statusEl) {
    const n = Number(doc.journal) || 0;
    statusEl.textContent = n
      ? t("rt.journal", "{n} confirmed presses to learn from")
          .replace("{n}", String(n))
      : "";
  }
}

/* car V-2 (approval broker): the console's READ of what is waiting for the
   owner's signature. Deliberately no decide control: the whole point is that
   this page can ask and never give. Every row therefore carries the ONE
   command that signs it (copyable) plus the chat alternative, and the card
   says in one sentence what a signature does not protect against. */
let brokerData = null;

async function loadBrokerStatus() {
  try {
    brokerData = await fetch("/api/broker").then(r => r.json());
  } catch (e) { /* keep the last paint */ }
  paintBrokerStatus();
}

function paintBrokerStatus() {
  const doc = brokerData;
  const box = document.getElementById("brokerRows");
  const statusEl = document.getElementById("brokerStatus");
  const alteredEl = document.getElementById("brokerAltered");
  if (!doc || typeof doc !== "object" || !box) return;
  const rows = Array.isArray(doc.pending) ? doc.pending : [];
  if (!rows.length) {
    box.innerHTML = '<div class="ladder-row"><span class="what">' +
      escapeHtml(t("broker.empty",
                   "nothing is waiting for your signature")) +
      '</span></div>';
  } else {
    box.innerHTML = rows.map(row => {
      const left = Number(row.expires_in_sec);
      const when = Number.isFinite(left) && left >= 0
        ? t("broker.left", "{n}s left").replace("{n}", String(left))
        : "";
      const cmd = String(row.command || "");
      return '<div class="ladder-row" data-broker-request="' +
        escapeHtml(String(row.id || "")) + '"><span>' +
        escapeHtml(String(row.summary || row.ref || "")) + '</span>' +
        '<span class="chip">' + escapeHtml(String(row.digest || "")) +
        '</span><span class="what">' + escapeHtml(when) + '</span>' +
        '<code class="broker-cmd">' + escapeHtml(cmd) + '</code>' +
        '<button type="button" class="btn broker-copy" ' +
        'data-copy="' + escapeHtml(cmd) + '">' +
        escapeHtml(t("broker.copy", "copy")) + '</button></div>';
    }).join("");
    box.querySelectorAll(".broker-copy").forEach(btn => {
      btn.addEventListener("click", () => {
        const text = btn.dataset.copy || "";
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(text).catch(() => {});
        }
        btn.textContent = t("broker.copied", "copied");
      });
    });
  }
  if (statusEl) {
    statusEl.textContent = doc.enabled === false || doc.gate === "off"
      ? t("broker.off", "switched off — this window decides alone")
      : t("broker.armed",
          "armed for {gate} — a signature is needed to approve")
          .replace("{gate}", String(doc.gate || "money"));
  }
  if (alteredEl) {
    const bad = Number(((doc.counts || {}).invalid) || 0);
    alteredEl.hidden = !bad;
    alteredEl.textContent = bad
      ? t("broker.altered",
          "{n} record(s) no longer match their own signature — an altered "
          + "record is never honoured").replace("{n}", String(bad))
      : "";
  }
}

/* car C (agent foundation): the owner's approval surface for the
   assistant's settings proposals. Data comes from GET
   /api/agent/settings-plans — every pending row carries the console's own
   DRY validation verdict (the same validator a hand-typed save runs);
   APPROVE re-validates server-side and applies through the same write
   core. Fail-soft: an unreachable store keeps the last paint. */
let agentPlanData = null;

function aplanAge(ts) {
  const m = Math.max(0, Math.round((Date.now() / 1000 - Number(ts || 0)) / 60));
  return m < 60
    ? t("aplan.agoMin", "{v}m ago").replace("{v}", String(m))
    : t("aplan.agoHour", "{v}h ago").replace("{v}", String(Math.round(m / 60)));
}

function renderAgentPlans() {
  const list = document.getElementById("agentPlanList");
  const empty = document.getElementById("agentPlanEmpty");
  if (!list) return;
  const rows = (Array.isArray(agentPlanData) ? agentPlanData : []).slice(0, 12);
  if (empty) empty.hidden = rows.length > 0;
  list.innerHTML = rows.map(r => {
    const st = String(r.status || "pending");
    const id = String(r.id || "");
    const keys = (Array.isArray(r.keys) ? r.keys : [])
      .map(k => `<span class="chip">${escapeHtml(String(k))}</span>`).join(" ");
    const age = `<span class="stat-note" style="margin:0;display:inline;">` +
      `${escapeHtml(aplanAge(r.ts))}</span>`;
    if (st === "pending") {
      const okv = r.valid === false
        ? `<span class="chip" style="color:var(--red);">` +
          `${escapeHtml(t("aplan.invalid", "invalid"))}</span>`
        : `<span class="chip" style="color:var(--ok);">` +
          `${escapeHtml(t("aplan.valid", "valid"))}</span>`;
      const errs = (Array.isArray(r.errors) ? r.errors : [])
        .map(e => escapeHtml(String(e))).join("; ");
      return `<div class="plan-row" data-plan-row="${escapeHtml(id)}">` +
        `<div class="ctl-row" style="margin-bottom:4px;align-items:center;">` +
        `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
        `${keys || escapeHtml(id)} ${age}</label>${okv}` +
        `<button class="btn" type="button" data-plan-decide="approve" ` +
        `data-plan-id="${escapeHtml(id)}" data-i18n="aplan.approve">` +
        `APPROVE</button>` +
        `<button class="btn" type="button" data-plan-decide="reject" ` +
        `data-plan-id="${escapeHtml(id)}" data-i18n="aplan.reject">` +
        `REJECT</button></div>` +
        (errs ? `<div class="stat-note" style="margin-top:0;` +
          `color:var(--red);">${errs}</div>` : "") + `</div>`;
    }
    const word = st === "approved" ? t("aplan.stApproved", "approved")
      : st === "rejected" ? t("aplan.stRejected", "rejected")
      : st === "withdrawn" ? t("aplan.stWithdrawn", "withdrawn") : st;
    return `<div class="plan-row" data-plan-row="${escapeHtml(id)}">` +
      `<div class="ctl-row" style="margin-bottom:0;">` +
      `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
      `${keys || escapeHtml(id)} ${age}</label>` +
      `<span class="stat-note" style="margin:0;">${escapeHtml(word)}</span>` +
      `</div></div>`;
  }).join("");
}

async function refreshAgentPlans() {
  try {
    const doc = await fetch("/api/agent/settings-plans").then(r => r.json());
    agentPlanData = (doc && Array.isArray(doc.plans)) ? doc.plans : [];
  } catch (e) { /* keep the last paint */ }
  renderAgentPlans();
}

async function decideAgentPlan(id, action) {
  const msg = document.getElementById("agentPlanMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("save.needToken", "token required"); }
    return;
  }
  if (msg) { msg.className = "save-state"; msg.textContent = "…"; }
  try {
    const res = await fetch("/api/agent/settings-plans/"
      + encodeURIComponent(id), {
        method: "POST",
        headers: { "Content-Type": "application/json",
                   "Authorization": "Bearer " + token },
        body: JSON.stringify({ action }) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = badTokenText(); }
      return;
    }
    if (!res.ok) {
      const det = ((body && (body.details || [body.error])) || ["error"])
        .join("; ");
      if (msg) { msg.className = "save-state err";
        msg.textContent = det.slice(0, 160); }
      refreshAgentPlans();          // the row re-shows its honest verdict
      return;
    }
    if (msg) {
      msg.className = "save-state";
      msg.textContent = "✓ " + (action === "approve"
        ? (body.changed ? t("save.ok", "saved ✓")
                        : t("save.same", "no change ✓"))
        : t("aplan.stRejected", "rejected"));
    }
    // an applied patch repaints the form ONLY when nothing is dirty — a
    // concurrent unsaved edit is never silently clobbered
    if (action === "approve" && body.changed
        && !document.querySelector(".set-grid > .card[data-dirty='1']")) {
      loadSettings().then(() => initSettingsPanels());
    }
    refreshAgentPlans();
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = String(e).slice(0, 80); }
  }
}

/* car K (recovery center): the owner's web recovery surface. Data comes
   from GET /api/recovery (diagnose-only facts); every action posts through
   the Bearer gate, lands in the event stream, and says exactly what it
   applied. Fail-soft: an unreachable server keeps the last paint. */
let recData = null;

function fmtBytes(n) {
  n = Number(n) || 0;
  return n >= 1048576 ? (n / 1048576).toFixed(1) + " MB"
    : n >= 1024 ? Math.round(n / 1024) + " KB" : n + " B";
}

function recRow(label, value, bad) {
  return `<div class="ctl-row" style="margin-bottom:4px;">` +
    `<label>${escapeHtml(label)}</label>` +
    `<span class="stat-note" style="margin:0;${bad ?
      "color:var(--red);" : ""}">${escapeHtml(value)}</span></div>`;
}

function renderRecovery() {
  const list = document.getElementById("recList");
  if (!list) return;
  const d = recData;
  if (!d || typeof d !== "object") { list.innerHTML = ""; return; }
  const wd = (d.watchdog && typeof d.watchdog === "object") ? d.watchdog : {};
  const esc = (wd.escalation && typeof wd.escalation === "object")
    ? wd.escalation : {};
  const okWord = t("rec.ok", "OK");
  const rows = [];
  rows.push(recRow(t("rec.wd", "Watchdog"),
    wd.process ? (wd.state === "up" ? okWord
                 : String(wd.state || "unknown"))
               : t("rec.down", "NOT RUNNING"),
    wd.process !== true || wd.state === "down"));
  if (Number(esc.level) > 0) {
    rows.push(recRow(t("rec.escalation", "Escalation"),
      t("rec.escLevel", "L{v} \u00b7 {t}")
        .replace("{v}", String(esc.level))
        .replace("{t}", String(esc.target || "?")), true));
  }
  rows.push(recRow(t("rec.settings", "Settings file"),
    d.settings_unreadable
      ? t("rec.unreadable", "UNREADABLE \u2014 running on defaults")
      : okWord, !!d.settings_unreadable));
  if (Number(d.console_restarts) > 0) {
    rows.push(recRow(t("rec.restarts", "Console restarts (watchdog)"),
      String(d.console_restarts)));
  }
  rows.push(recRow(t("rec.clock", "Clock"),
    d.clock_skew_sec
      ? t("rec.skew", "SKEW \u2014 timestamps {v}s in the future")
          .replace("{v}", String(d.clock_skew_sec))
      : okWord, !!d.clock_skew_sec));
  const leftovers = Array.isArray(d.leftovers) ? d.leftovers : [];
  rows.push(recRow(t("rec.leftovers", "Retired sessions"),
    leftovers.length ? leftovers.join(", ") : t("rec.none", "none")));
  const logs = (d.old_logs && typeof d.old_logs === "object") ? d.old_logs : {};
  rows.push(recRow(t("rec.logs", "Old logs"),
    t("rec.logsCount", "{n} file(s) \u00b7 {b}")
      .replace("{n}", String(logs.count || 0))
      .replace("{b}", fmtBytes(logs.bytes || 0))));
  const mode = ((d.proxy || {}).mode) || "default";
  rows.push(recRow(t("rec.proxy", "Proxy"),
    { default: t("rec.proxyRowDefault", "default (env chain)"),
      direct: t("rec.proxyRowDirect", "DIRECT (proxy.local empty)"),
      custom: t("rec.proxyRowCustom", "custom (proxy.local pinned)"),
      unknown: "?" }[mode] || "?"));
  const dirty = Array.isArray(d.git_dirty) ? d.git_dirty : [];
  rows.push(recRow(t("rec.git", "Worktree"),
    dirty.length
      ? t("rec.dirty", "{n} uncommitted file(s) \u2014 aidog update will "
          + "refuse; the choice is yours (never auto-cleaned)")
          .replace("{n}", String(dirty.length))
      : t("rec.clean", "clean"), dirty.length > 0));
  list.innerHTML = rows.join("");
  // the retry button appears ONLY when the circuit is actually open
  const retry = document.getElementById("recWdRetry");
  if (retry) retry.hidden = !(Number(esc.level) >= 2);
  // the proxy toggle label FLIPS with the current mode (honest action name)
  const px = document.getElementById("recProxyToggle");
  if (px) {
    px.dataset.i18n = mode === "direct" ? "rec.proxyDefaultBtn"
                                        : "rec.proxyDirect";
    px.textContent = t(px.dataset.i18n,
      mode === "direct" ? "USE DEFAULT PROXY" : "DIRECT MODE");
  }
}

async function refreshRecovery() {
  try {
    recData = await fetch("/api/recovery").then(r => r.json());
  } catch (e) { /* keep the last paint */ }
  renderRecovery();
}

async function recAction(path, body, confirmKey, confirmFallback) {
  if (confirmKey && !window.confirm(t(confirmKey, confirmFallback))) return;
  const msg = document.getElementById("recMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = badTokenText(); }
    return;
  }
  if (msg) { msg.className = "save-state"; msg.textContent = "\u2026"; }
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(body || {}) });
    const doc = await res.json().catch(() => ({}));
    if (res.status === 401) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = badTokenText(); }
      return;
    }
    if (!res.ok) {
      const det = ((doc && (doc.details || [doc.error])) || ["error"])
        .join("; ");
      if (msg) { msg.className = "save-state err";
        msg.textContent = det.slice(0, 160); }
      refreshRecovery();
      return;
    }
    if (msg) {
      msg.className = "save-state";
      msg.textContent = "\u2713 " + (doc.note || t("rec.done", "done"))
        + (doc.restart_required
           ? " \u00b7 " + t("rec.restartRequired", "restart required") : "");
    }
    refreshRecovery();
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = String(e).slice(0, 80); }
  }
}

/* car E (security self-check, owner ask #6): the SECURITY card's read face.
   Data comes from GET /api/security (Bearer-gated, fresh probes per call);
   six fixed rows + an honest verdict line. Fail-soft: an unreachable server
   or a missing token keeps the last good paint and says exactly why. The
   response carries names, counts and states only — a value never renders
   here (the server never sends one). */
let secData = null;
const SEC_STATES = ["ok", "warn", "fail", "unknown"];

function secStateWord(state) {
  const fallback = { ok: "OK", warn: "REVIEW", fail: "RISK",
                     unknown: "UNKNOWN" }[state] || state;
  return t("sck.st." + state, fallback);
}

function renderSecurity() {
  const list = document.getElementById("secList");
  const verd = document.getElementById("secVerdict");
  if (!list) return;
  const d = secData;
  if (!d || typeof d !== "object" || !Array.isArray(d.checks)) {
    list.innerHTML = "";
    if (verd) { verd.hidden = true; verd.textContent = ""; }
    return;
  }
  const rows = d.checks.map(c => {
    const id = (c && typeof c.id === "string") ? c.id : "?";
    const st = SEC_STATES.includes(c && c.state) ? c.state : "unknown";
    let detail = t((c && c.i18n) || "", (c && c.detail) || "");
    const args = (c && c.args && typeof c.args === "object") ? c.args : {};
    Object.keys(args).forEach(k => {
      detail = detail.split("{" + k + "}").join(String(args[k]));
    });
    const color = st === "fail" ? "color:var(--red);"
      : st === "warn" ? "color:var(--amber);" : "";
    return `<div class="ctl-row" style="margin-bottom:4px;">` +
      `<label>${escapeHtml(t("sck.row." + id, id))}</label>` +
      `<span class="stat-note" style="margin:0;${color}">` +
      `<b>${escapeHtml(secStateWord(st))}</b> · ` +
      `${escapeHtml(detail)}</span></div>`;
  });
  list.innerHTML = rows.join("");
  if (verd) {
    const s = (d.summary && typeof d.summary === "object") ? d.summary : {};
    const v = SEC_STATES.includes(d.verdict) ? d.verdict : "unknown";
    const n = Number(s[v]) || 0;
    verd.hidden = false;
    verd.textContent = t("sck.verdict." + v,
      { ok: "all clear — {n} check(s) passed",
        warn: "{n} item(s) to review — details above",
        fail: "{n} finding(s) — details above",
        unknown: "{n} check(s) could not run" }[v])
      .split("{n}").join(String(n));
  }
}

async function refreshSecurity(fromButton) {
  const msg = document.getElementById("secMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = badTokenText(); }
    return;
  }
  if (msg && fromButton) { msg.className = "save-state";
    msg.textContent = "\u2026"; }
  try {
    const res = await fetch("/api/security", {
      headers: { "Authorization": "Bearer " + token } });
    if (res.status === 401) {
      // e2e_shell root cause (console fix car 0.5.78): an unread error body
      // never finishes the request in Chromium — `networkidle` then never
      // settles and every networkidle navigation hangs. Drain the 25-byte
      // body before the early return (same rule any other fetch follows).
      await res.text().catch(() => "");
      if (msg) { msg.className = "save-state err";
        msg.textContent = badTokenText(); }
      return;
    }
    const doc = await res.json().catch(() => ({}));
    if (!res.ok) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = ((doc && (doc.error || doc.reason)) || "error")
          .slice(0, 160); }
      return;
    }
    secData = doc;
    renderSecurity();
    if (msg) { msg.className = "save-state";
      msg.textContent = "\u2713 " + t("sck.done", "check complete"); }
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = String(e).slice(0, 80); }
  }
}

const secRunEl = document.getElementById("secRun");
if (secRunEl) secRunEl.addEventListener("click", () => refreshSecurity(true));

/* car 7 (D11): the leash read face — tail state + budget status. Refreshed
   on the SAME cadence as the status panel plus right after every control
   action/save, so the Overview row and the Guardrails card never show a
   stale verdict. Fail-soft: a network error keeps the last good paint. */
let controlData = null;
async function refreshControl() {
  try {
    controlData = await fetch("/api/control").then(r => r.json());
    renderControl();
    renderOvState();           // round C (P4): pause/resume flips the sentence
  } catch (e) { /* keep last */ }
}

function renderControl() {
  const doc = controlData;
  if (!doc || typeof doc !== "object") return;
  // --- tail state (Overview head) ---
  const tail = document.getElementById("tailState");
  if (tail) {
    // server state: idle | working | paused | blocked — mapped through the
    // packs; the pause reason rides along verbatim (server-supplied data).
    const map = { idle: "tail.idle", working: "tail.working",
                  paused: "tail.paused", blocked: "tail.blocked" };
    let txt = t(map[doc.tail_state] || "tail.idle", doc.tail_state || "idle");
    if (doc.tail_state === "paused" && doc.reason) txt += " · " + doc.reason;
    tail.textContent = txt;
    // car B (D3): the mood rides NEXT to the words, never instead of them —
    // the text stays the accessible truth; the glyph only adds color+motion.
    const mood = document.getElementById("tailMood");
    if (mood) mood.dataset.state = doc.tail_state || "idle";
  }
  const pbtn = document.getElementById("ctlPauseBtn");
  if (pbtn) {
    const paused = doc.paused === true;
    pbtn.dataset.i18n = paused ? "ctl.resume" : "ctl.pause";
    pbtn.textContent = t(paused ? "ctl.resume" : "ctl.pause",
                         paused ? "RESUME" : "PAUSE");
    pbtn.classList.toggle("primary", paused);
  }
  // --- guardrails status row ---
  const b = (doc.budget && typeof doc.budget === "object") ? doc.budget : {};
  const cell = (id, st, used, limit, money) => {
    const el = document.getElementById(id);
    if (!el) return;
    const label = st === "over" ? t("gr.over", "OVER")
      : st === "near" ? t("gr.near", "NEAR")
      : st === "unknown" ? t("gr.unknown", "UNKNOWN")
      : st === "off" ? t("gr.off", "OFF") : t("gr.ok", "OK");
    let val = label;
    if (st === "ok" || st === "near" || st === "over") {
      const n = v => money ? "USD " + Number(v || 0).toFixed(2)
                           : Number(v || 0).toLocaleString("en-US");
      val = `${label} ${n(used)} / ${n(limit)}`;
    } else if (st === "unknown" && limit > 0) {
      val = `${label} / ${money ? "USD " + Number(limit).toFixed(2)
                                : Number(limit).toLocaleString("en-US")}`;
    } else if (st === "off") {
      val = t("gr.off", "OFF");
    }
    el.textContent = val;
    el.style.color = st === "over" ? "var(--urgent, #c0392b)"
      : st === "near" ? "var(--amber, #a05a04)"
      : st === "unknown" ? "var(--muted)" : "";
  };
  const lim = (b.limits && typeof b.limits === "object") ? b.limits : {};
  const usd = (b.usd && typeof b.usd === "object") ? b.usd : {};
  const tok = (b.tokens && typeof b.tokens === "object") ? b.tokens : {};
  cell("grUsdStat", usd.state || "off", usd.used, lim.usd_day != null
    ? lim.usd_day : usd.limit, true);
  cell("grTokStat", tok.state || "off", tok.used, lim.token_day != null
    ? lim.token_day : tok.limit, false);
  const gstat = document.getElementById("grStatus");
  if (gstat) {
    // why-UNKNOWN stays visible (never a silent pass): reason from the server
    gstat.textContent = (usd.state === "unknown" && (b.reason || ""))
      ? String(b.reason) : "";
  }
  // --- car B-3: the per-chat table (hashes mapped to console names) ---
  const cc = (doc.chat_caps && typeof doc.chat_caps === "object")
    ? doc.chat_caps : {};
  const chatTable = document.getElementById("grChatTable");
  if (chatTable) {
    const rows = Array.isArray(cc.rows) ? cc.rows : [];
    chatTable.textContent = "";
    if (!cc.available) {
      // absent/unreadable store: UNKNOWN, never a fabricated 0
      chatTable.textContent = t("gr.chatUnknown",
        "UNKNOWN — the per-chat counter is not readable yet");
      chatTable.style.color = "var(--muted)";
    } else if (!rows.length) {
      chatTable.textContent = t("gr.chatEmpty", "no spend recorded today");
      chatTable.style.color = "";
    } else {
      chatTable.style.color = "";
      rows.forEach(r => {
        const el = document.createElement("div");
        el.setAttribute("data-chat-row", String(r.hashed || ""));
        el.textContent = `${r.label || "?"} · `
          + `${Number(r.tokens || 0).toLocaleString("en-US")} tokens · `
          + `${Number(r.calls || 0)} calls`
          + (r.usd == null ? "" : ` · $${Number(r.usd).toFixed(2)}`)
          + (r.over ? ` · ${t("gr.over", "OVER")}` : "");
        if (r.over) el.style.color = "var(--urgent, #c0392b)";
        chatTable.appendChild(el);
      });
    }
  }
  // C2 B-1: the Overview rings read the SAME payload — repaint them here so
  // the budget view is never a snapshot behind the Guardrails card
  renderSelfBudget();
}

/* car 7 (D11): one POST /api/control for stop | pause | resume. */
async function postControl(action) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const msg = document.getElementById("ctlMsg");
  const say = (cls, text) => { if (msg) { msg.className = "save-state " + cls; msg.textContent = text; } };
  if (!token) { say("err", t("save.needToken", "token required")); return; }
  say("", "…");
  try {
    const res = await fetch("/api/control", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action }),
    });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const detail = body.details?.[0] || body.error || "error";
      say("err", res.status === 401 ? badTokenText()
        : (res.status === 409 ? t("ctl.stopNoChat",
            "No active console chat reply; Telegram replies are not affected.")
          : String(detail)));
      return;
    }
    say("", action === "stop" ? "✓ " + t("ctl.stop", "STOP CHAT")
      : action === "pause" ? "✓ " + t("ctl.pause", "PAUSE")
      : "✓ " + t("ctl.resume", "RESUME"));
    refreshControl(); refreshStatus();
    beep(660, 0.05);
  } catch (e) {
    say("err", String(e).slice(0, 50));
  }
}

/* UX fix car (2026-11-06): static AND dynamic controls were unlabeled —
   visible text sat next to the field but never named it for assistive tech
   (WCAG 1.3.1/4.1.2). Pair every unpaired <label> with its control when the
   box holds exactly one of each (never guess on ambiguity). Shapes in this
   DOM: (0) ADJACENCY — the label's next sibling is the field it names (the
   builder convention everywhere; also the only wire for mixed rows like
   hookRowEl = textarea + label + timeout); (1) label + control in one box
   (cred rows) — direct child first, then nested (Backup file rides inside
   .file-face); (2) a label-only box whose control FOLLOWS as the next
   sibling — bare textarea (missionGoal/usageModelPricing/mycMcp) or its own
   .ctl-row (obRules); (3) JS-built rows whose input never got an id —
   synthesize a unique one (a11yctl-N, never repeats) so for= can reference
   it. htmlFor is language-neutral (the label TEXT repaints on lang switch,
   the link does not), so no staleness. Idempotent: wired labels are skipped;
   re-run after every row rebuild (renderCreds/renderChannels/renderHooks). */
let a11yCtlSeq = 0;             // synthetic id counter — unique across re-renders
function associateSettingsLabels() {
  const CTL = "input, select, textarea";
  const wire = (lab, ctl) => {
    if (!ctl.id) ctl.id = "a11yctl-" + (++a11yCtlSeq);
    lab.htmlFor = ctl.id;
  };
  document.querySelectorAll("label").forEach(lab => {
    if (lab.htmlFor) return;
    const p = lab.parentElement;
    if (!p) return;
    if (p.querySelectorAll(":scope > label").length !== 1) return;
    // (0) adjacency: the label's NEXT sibling is the control it names —
    //     the builder convention everywhere (label precedes its field), and
    //     the ONLY way to wire a mixed row (hookRowEl = textarea + label +
    //     timeout: the label names the number, not the command box).
    const nxt = lab.nextElementSibling;
    if (nxt && nxt.matches && nxt.matches(CTL)) { wire(lab, nxt); return; }
    // (1) control in the same box
    let ctls = p.querySelectorAll(":scope > " + CTL);
    if (!ctls.length) ctls = p.querySelectorAll(CTL);
    if (ctls.length === 1) { wire(lab, ctls[0]); return; }
    if (ctls.length > 1) return;          // several controls: never guess
    // (2) label-only box: the control follows as the next sibling
    const q = p.nextElementSibling;
    if (!q) return;
    if (q.matches && q.matches(CTL)) { wire(lab, q); return; }
    if (q.classList && q.classList.contains("ctl-row")
        && !q.querySelector("label") && q.querySelectorAll(CTL).length === 1) {
      wire(lab, q.querySelector(CTL));
    }
  });
  // Car Z-1: a row whose ONLY control is a switch. The pass above names
  // fields, and a `.toggle` is not a field — so `soundToggle`, `decToggle`,
  // `evoEnabled` sat in the DOM with no accessible name at all (a screen
  // reader said "button, pressed" and nothing else). They are labelable via
  // `aria-labelledby`; `for` would ALSO make the whole label click the
  // switch, which is a different, louder behaviour than naming it.
  document.querySelectorAll("label").forEach(lab => {
    if (lab.htmlFor) return;
    const p = lab.parentElement;
    if (!p || p.querySelectorAll(":scope > label").length !== 1) return;
    if (p.querySelector(CTL)) return;          // a field owns this row
    const sw = p.querySelector(":scope > button.toggle");
    if (!sw) return;
    if (sw.getAttribute("aria-label") || sw.getAttribute("aria-labelledby")) return;
    if (!lab.id) lab.id = "a11ylab-" + (++a11yCtlSeq);
    sw.setAttribute("aria-labelledby", lab.id);
  });
}

function initSettingsPanels() {
  const u = (settings.usage && typeof settings.usage === "object")
    ? settings.usage : {};
  const myc = (settings.mycore && typeof settings.mycore === "object")
    ? settings.mycore : {};
  const setField = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.value = val == null ? "" : String(val);
  };
  setField("usageMetricsUrl", u.metrics_url);
  setField("usagePricingCfg", u.pricing_config);
  setField("usageLogDir", u.log_dir);
  // v0.5.55: self-metered price table round-trips as pretty JSON. A value
  // that is not an object (hand-edited junk) shows as-is — the server's
  // refusal on save is the honest signal, never a silent rewrite here.
  const prEl = document.getElementById("usageModelPricing");
  if (prEl) {
    const mp = u.model_pricing;
    prEl.value = (mp && typeof mp === "object" && !Array.isArray(mp)
      && Object.keys(mp).length) ? JSON.stringify(mp, null, 2) : "";
  }
  setField("mycContextDirs", myc.context_dirs);
  setField("mycUpstreams", myc.upstreams);
  setField("mycMcp", myc.mcp);
  setField("mycShell", myc.shell);
  // activation car: mycore.models / mycore.budget are console-managed now
  setField("mycModels", Array.isArray(myc.models) ? myc.models.join(", ") : "");
  // D1: chips mirror the field, and the discovery panel starts clean again
  // (programmatic fills fire no input event, so the chips are painted here)
  renderModelChips();
  discState = { models: [], total: 0, ready: false, srcs: [],
                filter: "", page: 0, collapsed: false };
  renderDiscResults();
  discMsg(null);
  discPaintAdd();
  setField("mycBudget", myc.budget);
  // backlog (owner 2026-11-02): model timeout — show the stored value, the
  // DEFAULT (120) when absent; programmatic fill fires no input event, so an
  // untouched field never raises mycDirty.
  setField("mycTimeout", myc.timeout == null ? 120 : myc.timeout);
  // console fix car (owner 2026-11-05): output cap — stored value, the
  // DEFAULT (4096) when absent (same fill pattern as timeout above).
  setField("mycMaxTokens", myc.max_tokens == null ? 4096 : myc.max_tokens);
  // Wave 6 delta2: the two opt-in switches round-trip like the other fields
  setField("mycPrune", myc.session_prune_days);
  setField("mycEffort", myc.reasoning_effort || "");
  // car C: owner-configurable sub-agent bounds — round-trip raw (the
  // server's grammar refusal on save is the honest signal)
  const sub = (myc.subagent && typeof myc.subagent === "object")
    ? myc.subagent : {};
  setField("subParInput", sub.max_parallel == null ? "" : sub.max_parallel);
  setField("subItersInput", sub.max_iters == null ? "" : sub.max_iters);
  // v0.5.55 gateway knobs + the endpoint manager's first load
  setField("mycRotation", myc.rotation || "");
  setField("mycMaxRpm", Number(myc.max_rpm) || 0);
  setField("mycMaxTpm", Number(myc.max_tpm) || 0);
  // car 7 (D11): guardrails + obedience prefill (raw stored values; the
  // server's grammar refusal on save is the honest signal).
  const guard = (settings.guardrails && typeof settings.guardrails === "object")
    ? settings.guardrails : {};
  setField("grUsdDay", guard.usd_day == null ? 0 : guard.usd_day);
  setField("grTokenDay", guard.token_day == null ? 0 : guard.token_day);
  // Car B-3: the per-chat cap prefill — raw stored values; the server's
  // grammar refusal on save is the honest signal.
  const leashBlk = (myc.leash && typeof myc.leash === "object") ? myc.leash : {};
  const capsBlk = (leashBlk.chat_caps && typeof leashBlk.chat_caps === "object")
    ? leashBlk.chat_caps : {};
  const chatOnPrefill = document.getElementById("grChatEnabled");
  if (chatOnPrefill) chatOnPrefill.checked = capsBlk.enabled === true;
  setField("grChatTokensDay", capsBlk.tokens_day == null ? 0 : capsBlk.tokens_day);
  setField("grChatUsdDay", capsBlk.usd_day == null ? 0 : capsBlk.usd_day);
  setField("grChatExempt", Array.isArray(capsBlk.exempt)
    ? capsBlk.exempt.join("\n") : "");
  chatDirty = false;
  const obed = (settings.obedience && typeof settings.obedience === "object")
    ? settings.obedience : {};
  setField("obRules", Array.isArray(obed.rules) ? obed.rules.join("\n") : "");
  setField("obForbidden", Array.isArray(obed.forbidden) ? obed.forbidden.join("\n") : "");
  // D2 ledger: the opt-out switch + live status face (fail-soft).
  const led = (settings.ledger && typeof settings.ledger === "object")
    ? settings.ledger : {};
  // Car A-5: the token-economy switches (read the stored block; a hand-edited
  // value the server refuses shows up as the server's own detail on save).
  const teBlk = (myc.tokenecon && typeof myc.tokenecon === "object")
    ? myc.tokenecon : {};
  const tePrefill = (id, val) => {
    const el = document.getElementById(id);
    if (el) el.checked = val === true;
  };
  tePrefill("teZero", teBlk.zero_token);
  tePrefill("teDigest", teBlk.digest);
  tePrefill("teLazy", teBlk.lazy_tools);
  teDirty = false;
  // The card lives on SENSE, where the Settings sticky bar does not reach,
  // so it owns one SAVE that runs the same single writer.
  const teSave = document.getElementById("teSave");
  if (teSave && !teSave.dataset.wired) {
    teSave.dataset.wired = "1";
    teSave.addEventListener("click", () => saveSettings());
  }
  ["teZero", "teDigest", "teLazy"].forEach(id => {
    const el = document.getElementById(id);
    if (el && !el.dataset.wired) {
      el.dataset.wired = "1";
      el.addEventListener("change", () => { teDirty = true; });
    }
  });
  const ledTogPrefill = document.getElementById("ledToggle");
  if (ledTogPrefill) ledTogPrefill.checked = led.enabled === true;
  ledDirty = false;
  wireLedger();
  loadLedgerStatus();
  loadLadderStatus();
  loadBrokerStatus();
  loadRoutineStatus();
  loadRouteStatus();
  const eyTogPrefill = document.getElementById("eyesOn");
  if (eyTogPrefill) {
    eyTogPrefill.checked = !!(settings && settings.eyes
                              && settings.eyes.enabled === true);
  }
  eyesDirty = false;
  wireEyes();
  loadEyesStatus();
  // Car HOME-1: the house — switch + address prefilled from the stored block,
  // the bound remembered (the card shows no control for it), then ONE read.
  const hBlock = (settings && typeof settings.home === "object" && settings.home)
    ? settings.home : {};
  homeMaxEntities = Number(hBlock.max_entities) || 60;
  const hTogPrefill = document.getElementById("homeOn");
  if (hTogPrefill) hTogPrefill.checked = hBlock.enabled === true;
  const hUrlPrefill = document.getElementById("homeUrl");
  if (hUrlPrefill) hUrlPrefill.value = String(hBlock.base_url || "");
  homeDirty = false;
  wireHome();
  wireHomePlans();
  loadHomeStatus();
  loadHomePlans();
  // Car I: region select prefill + immediate cn-note preview; the change
  // marks dirty like every other block (sticky bar owns the write)
  const regSel = document.getElementById("regionSel");
  if (regSel) {
    regSel.value = regionCode();
    regionDirty = false;
    const cnNoteEl = document.getElementById("regionCnNote");
    if (cnNoteEl) cnNoteEl.hidden = regSel.value !== "cn";
    if (!regSel.dataset.wired) {
      regSel.dataset.wired = "1";
      regSel.addEventListener("change", () => {
        regionDirty = true;
        const n = document.getElementById("regionCnNote");
        if (n) n.hidden = regSel.value !== "cn";
      });
    }
  }
  // Discoverability car: botmenu prefill — the switch plus the 11-box
  // subset picker. NOTHING checked is the shipped state (publish every
  // command), so an absent `commands` must read as all-unchecked here, never
  // as all-checked. One listener set per card (dataset.wired, region parity).
  const bmBlock = (settings.botmenu && typeof settings.botmenu === "object")
    ? settings.botmenu : {};
  const bmOnPrefill = document.getElementById("bmEnabled");
  if (bmOnPrefill) bmOnPrefill.checked = bmBlock.enabled !== false;
  const bmWanted = Array.isArray(bmBlock.commands) ? bmBlock.commands : [];
  document.querySelectorAll("#bmCmdList input.bm-cmd").forEach(cb => {
    cb.checked = bmWanted.length > 0 && bmWanted.indexOf(cb.value) >= 0;
  });
  bmDirty = false;
  const bmCard = document.getElementById("botmenuCard");
  if (bmCard && !bmCard.dataset.wired) {
    bmCard.dataset.wired = "1";
    const markBm = () => { bmDirty = true; };
    if (bmOnPrefill) bmOnPrefill.addEventListener("change", markBm);
    document.querySelectorAll("#bmCmdList input.bm-cmd")
      .forEach(cb => cb.addEventListener("change", markBm));
  }
  // Car 4 (D6): decision endpoint row (raw stored strings; empty = default)
  const dec = (myc.decision && typeof myc.decision === "object")
    ? myc.decision : {};
  setField("decUrl", dec.url);
  setField("decModel", dec.model);
  setField("decRouter", dec.router_model);
  const decTog = document.getElementById("decToggle");
  if (decTog) decTog.setAttribute("aria-pressed",
                                  dec.enabled === true ? "true" : "false");
  wireDecisionPanel();
  epDirty = false;
  decDirty = false;
  loadEndpoints();
  chanDirty = false; usageDirty = false; mycDirty = false; toolsDirty = false;
  mycRestartDirty = false;
  guardDirty = false; obedDirty = false;
  wireGuardObed();             // car 7 (D11): dirty marks for the two blocks
  hookDirty.clear();
  renderToolsOff();
  renderEnvOverride();
  renderHooks();
  renderChannels();
  loadChanStatus();
  loadCreds();
  evoPrefill();                // B2: evolution schedule form <- settings
  exCapPrefill();              // B2: exchange caps form <- settings.web3
  missionPrefillCfg();         // car 3: quiet hours + min_interval <- settings
  convPrefill();               // P-A2: reply matrix + cast <- settings (+ catalog)
  deskPrefill();               // HUB-19: the window's layout <- settings.desktop
  proPrefill();                // P-A2: the observation budget <- settings
  habPrefill();                // N-B: the usage counter switches <- settings
  bridgePrefill();             // car 6: bridge fields <- settings.bridge
  wireBridge();                // car 6: switch, save, kill, test, template
  proxyPrefill();              // car H: outbound proxy <- settings.outbound_proxy
  wireProxy();                 // car H: switch, own save, TEST
  loadBridgeStatus();          // car 6: routing state + the audit tail
  wireFederation();            // car F (F3): the FRIENDS card's six writes
  refreshFederation();         // car F (F3): the read model (loopback, no auth)
  wireMigrate();               // car B-7: the MIGRATE card (scan + one write)
}

/* ------------------------------ round C (P6): sticky save bar ------------ */
/* ONE delegated listener marks the CARD that actually changed. Credential
   rows, the Access token, the send-test box and the four cards with their
   OWN write path (backup / bridge / connections / mission) are never dirty
   for saveSettings, so the bar can never promise a write it cannot do. The
   bar mirrors #saveState verbatim — never a second invented status — and its
   SAVE runs the very same saveSettings(). */
const SAVE_BAR_SKIP = "#credList, #tokenInput, #profCreate, #chanTestText, "
  + "#chanTestTarget, #chanTestRoute, #backupCard, #bridgeCard, "
  + "#proxyCard, #connectionsCard, #fedCard, #missionCard, #orchCard, "
  + "#migCard, #discPanel, #mycModelAdd, #modelKeyList";
let saveBarCardEl = null;

function saveBarPaint(text, kind) {
  const bar = document.getElementById("saveBar");
  const state = document.getElementById("saveBarState");
  const name = document.getElementById("saveBarCard");
  if (!bar || !state) return;
  state.dataset.kind = kind || "dirty";
  if (text !== undefined) state.textContent = text;
  if (name && saveBarCardEl) {
    const h = saveBarCardEl.querySelector("h2");
    name.textContent = h ? h.textContent.trim() : "";
  }
}

function saveBarShow(card, kind, text) {
  const bar = document.getElementById("saveBar");
  if (!bar) return;
  if (card) saveBarCardEl = card;
  saveBarPaint(text, kind);
  bar.hidden = false;
}

function saveBarHide(delayMs) {
  const bar = document.getElementById("saveBar");
  if (!bar) return;
  const drop = () => {
    if (!document.querySelector(".set-grid > .card[data-dirty='1']")) bar.hidden = true;
  };
  if (delayMs) setTimeout(drop, delayMs); else drop();
}

function saveBarDirty(e) {
  const el = e.target;
  if (!el || !el.closest) return;
  if (el.closest(SAVE_BAR_SKIP)) return;        // not a saveSettings field
  const card = el.closest(".set-grid > .card");
  if (!card) return;
  card.dataset.dirty = "1";
  saveBarShow(card, "dirty", t("save.dirty", "unsaved changes"));
}

function paintSaveBar() {                        // language switch (loadLang)
  const bar = document.getElementById("saveBar");
  if (!bar || bar.hidden) return;
  const state = document.getElementById("saveBarState");
  if (!state) return;
  const kind = state.dataset.kind;
  if (kind === "dirty") state.textContent = t("save.dirty", "unsaved changes");
  else if (kind === "ok") state.textContent = t("save.ok", "saved ✓");
  else if (kind === "same") state.textContent = t("save.same", "no change ✓");
  else if (kind === "cancel") state.textContent =
    t("save.discarded", "changes discarded ✓");
  // kind === "err": the server's own detail stays verbatim, like repaintSaveState
}

/* car B (#17): CANCEL = discard every pending edit and repaint the form
   from the SERVER's truth — the exact boot prefill path (loadSettings ->
   initSettingsPanels resets every block flag), never a locally guessed
   "previous value". The bar briefly confirms, then steps aside. */
async function saveBarCancel() {
  document.querySelectorAll(".set-grid > .card[data-dirty='1']")
    .forEach(c => delete c.dataset.dirty);
  const state = document.getElementById("saveState");
  if (state) {                       // a stale error dies with the edits
    state.className = "save-state";
    state.textContent = "";
    delete state.dataset.saveKind;
    delete state.dataset.restartHint;
  }
  try { await loadSettings(); initSettingsPanels(); } catch (e) { /* keep */ }
  saveBarShow(saveBarCardEl, "cancel",
    t("save.discarded", "changes discarded ✓"));
  saveBarHide(1400);
}

/* car B: three one-click model presets (mass-market onboarding 4.1). They
   only FILL #mycUrl (+#mycModel when a matching local server was detected
   by the server-side loopback probe in GET /api/capabilities) and dispatch
   one `input` event each — dirty tracking, the sticky bar and the existing
   saveSettings() stay the single writer, exactly like the D1 discovery
   ADD. Nothing is written until the operator presses SAVE.
   Detection kinds come from mycore.localmodels: ollama / llamacpp /
   lmstudio. "OpenAI-compatible" has no loopback probe (it is the shipped
   local gateway default, or any URL the operator brings). */
const PRESET_DEFAULTS = {
  ollama: "http://127.0.0.1:11434/v1",
  lmstudio: "http://127.0.0.1:1234/v1",
  openai: "http://127.0.0.1:3460/v1",
};
let presetMsgState = null;      // {hit:bool, label:string} | null — relang

function paintPresetMsg() {                        // settingsRelang + apply
  const msg = document.getElementById("presetMsg");
  if (!msg || !presetMsgState) return;
  msg.className = "save-state";
  if (presetMsgState.custom) {          // cloud/manual preset: its own sentence
    msg.textContent = t(presetMsgState.custom, presetMsgState.fb || "");
    return;
  }
  msg.textContent = presetMsgState.hit
    ? t("myc.presetApplied", "endpoint filled — press SAVE to keep it")
    : t("myc.presetNone",
        "no local {k} server detected — default address filled anyway")
        .replace("{k}", presetMsgState.label);
}

// A probe key typed for the endpoint now being replaced must not travel to
// the next host when DISCOVER runs (audit 2026-12-04, P1): fail closed and
// clear it. Re-clicking the SAME endpoint keeps the key; nothing is ever
// sent by this function — it only touches the local input.
function presetClearStaleKey(nextUrl) {
  const urlEl = document.getElementById("mycUrl");
  const kEl = document.getElementById("discKey");
  if (!urlEl || !kEl) return;
  if ((urlEl.value || "").trim() !== nextUrl) kEl.value = "";
}

function presetApply(kind, labelKey) {
  const urlEl = document.getElementById("mycUrl");
  const modelEl = document.getElementById("mycModel");
  if (!urlEl) return;
  const detected = (capsData && capsData.local_models &&
    Array.isArray(capsData.local_models.detected))
    ? capsData.local_models.detected : [];
  // "openai" maps to no probe kind on purpose: the shipped gateway default
  // is what an OpenAI-compatible operator starts from.
  const hit = kind === "openai" ? null
    : (detected.find(e => e && e.kind === kind) || null);
  const base = hit ? String(hit.base_url || "") : PRESET_DEFAULTS[kind];
  if (!base) return;
  presetClearStaleKey(base);
  urlEl.value = base;
  urlEl.dispatchEvent(new Event("input", { bubbles: true }));
  if (hit && modelEl && hit.model) {
    modelEl.value = String(hit.model);
    modelEl.dispatchEvent(new Event("input", { bubbles: true }));
  }
  presetMsgState = { hit: !!hit, label: t(labelKey, kind) };
  paintPresetMsg();
}

function wireRoundC() {
  // P4 disclosure toggle
  const techBtn = document.getElementById("ovTechBtn");
  const tech = document.getElementById("ovTech");
  if (techBtn && tech && !techBtn.dataset.wired) {
    techBtn.dataset.wired = "1";
    techBtn.addEventListener("click", () => {
      tech.hidden = !tech.hidden;
      paintOvTechBtn();
    });
  }
  // P6: dirty tracking + the bar's own SAVE + success mirror
  const view = document.getElementById("view-settings");
  if (view && !view.dataset.wiredRoundC) {
    view.dataset.wiredRoundC = "1";
    ["input", "change"].forEach(ev => view.addEventListener(ev, saveBarDirty));
    const barBtn = document.getElementById("saveBarBtn");
    if (barBtn) barBtn.addEventListener("click", () => saveSettings());
    const barCancel = document.getElementById("saveBarCancelBtn");
    if (barCancel) barCancel.addEventListener("click", () => saveBarCancel());
    const src = document.getElementById("saveState");
    if (src && "MutationObserver" in window) {
      new MutationObserver(() => {
        const bar = document.getElementById("saveBar");
        if (!bar || bar.hidden) return;
        if (src.classList.contains("err")) {
          saveBarShow(saveBarCardEl, "err", src.textContent);
          return;                              // errors stay until the next try
        }
        const kind = src.dataset.saveKind;
        if (!kind) return;                     // still empty: nothing yet
        document.querySelectorAll(".set-grid > .card[data-dirty='1']")
          .forEach(c => delete c.dataset.dirty);
        saveBarShow(saveBarCardEl, kind, src.textContent);
        saveBarHide(2200);                     // then the bar steps aside
      }).observe(src, { attributes: true, attributeFilter: ["class", "data-save-kind"] });
    }
  }
}

/* repainted after a language switch: the save row may carry a restart hint
   written in the previous pack (only ever the two success templates — an
   error detail stays verbatim as it was shown) */
function repaintSaveState() {
  const state = document.getElementById("saveState");
  if (!state || !state.dataset.saveKind || state.classList.contains("err")) return;
  let text = state.dataset.saveKind === "same"
    ? t("save.same", "no change ✓") : t("save.ok", "saved ✓");
  if (state.dataset.restartHint === "1") {
    text += " · " + t("ctl.restartSvcHint",
      "restart the chat service to apply — button in Overview");
  }
  state.textContent = text;
}

/* Pack-driven texts that live inside JS-built rows: re-applied on a
   language switch (data-i18n nodes are already handled by loadLang itself). */
function settingsRelang() {
  paintCredHint();
  repaintCredStatuses();   // "set / empty / {n} chars" follows the language too
  // stage 2: the `...` button carries a glyph, so its accessible name is set
  // here instead of through a data-i18n text node
  document.querySelectorAll(".cred-more").forEach(b =>
    b.setAttribute("aria-label", t("cred.more", "more actions")));
  repaintSaveState();      // activation car: saved row + restart hint follow
  renderEndpoints();       // v0.5.55: manager rows rebuilt with pack strings
  renderEndpointCooldown();
  paintChanChips();
  renderBridges();          // car AD-1: card labels follow the pack too
  // car X-2: the credential trigger carries a glyph-free English label built
  // at render time, so the language switch has to relabel it explicitly
  // car Z-1: the discovery bar's toggle is a glyph ( − / + ), so its name is
  // packed and re-set on every language switch, like the credential trigger
  (() => {
    const t0 = document.getElementById("discToggle");
    if (t0) t0.setAttribute("aria-label", t("myc.discToggle",
      "show or hide the discovery sources"));
    // the lesson box used to be named by its placeholder alone — a name that
    // erases itself the moment someone types (car Z-1)
    const b0 = document.getElementById("evoBody");
    if (b0) b0.setAttribute("aria-label",
      t("evo.bodyLabel", "skill body or lesson text"));
  })();
  document.querySelectorAll("#chanList [data-chan-verify]").forEach(b => {
    b.textContent = t("chan.verify.btn", "CHECK CREDENTIALS");
    b.setAttribute("aria-label",
      t("chan.verify.aria", "Check credentials for {route}")
        .replace("{route}", b.dataset.chanVerify));
  });
  updateHookCounts();
  document.querySelectorAll(".cred-status[data-err-detail]").forEach(el => {
    el.textContent = t("cred.err", "error: ") + el.dataset.errDetail;
  });
  renderEnvOverride();
  renderCapGrid();             // B2: system card + cron list follow the pack
  renderCronList();
  renderSetup();               // activation car: checklist rows re-translate
  renderMission();             // mission card: dynamic lines follow the pack
  renderOrch();                // Lane I: orchestration rows follow the pack
  evoCrossCheck();
  renderAgentBackup();         // car 8: agent-backup rows follow the pack too
  renderFileFace();            // round C: file face text follows the pack
  renderModelChips();          // D1: chip remove labels follow the pack
  paintInstallFolder();      // novice recovery: the install-folder line follows the pack
  renderJourney();           // car D: journey chips + moments follow the pack
  renderExtensions();        // car D: curated board tabs follow the pack too
  paintLedgerStatus();        // D2: ledger card dynamic rows follow the pack too
  renderAgentPlans();         // car C: plan rows follow the pack too
  renderRecovery();           // car K: recovery rows follow the pack too
  renderSecurity();           // car E: security rows follow the pack too
  paintPresetMsg();           // car B: preset status line follows the pack
  renderFederation();         // car F (F3): the FRIENDS card's painted rows
  discPaintMsg();              // D1: discovery status line repaints
  discPaintAdd();              // D1: ADD label repaints with the selection
  discPaintBar();              // D1: source filter chips repaint with the pack
  nbsRelang();                 // novice car: checklist states + preset placeholder follow
}

/* ------------------------------ car B2: evolution / exchange / overview --
   Lane B2 of the frontend coverage car. Three console faces, all fail-soft:
     - evolution schedule editor -> POST /api/settings {evolution:{...}}
       (Bearer; all four keys), prefilled from GET /api/settings and
       cross-checked against GET /api/evolution (the ACTIVE schedule);
     - exchange cap editor -> POST /api/settings {web3:{...}} with BOTH keys
       always (the server is all-or-nothing), then chips + capabilities
       refresh so the read-only summary above shows the stored numbers;
     - Overview system card -> GET /api/capabilities (names and counts only)
       plus GET /api/cron (read route); the 0.5.40 activation car adds the
       doctor button and the per-row cron delete action next to them.
   Hard rules: a server 400 detail is shown VERBATIM (it names keys, bounds
   and grammar — never a value); a field the server does not send degrades
   to t("cap.unavailable") or a hidden row, never to an invented number. */
const EVO_DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"];

function evoSettingsBlock() {
  return (settings.evolution && typeof settings.evolution === "object")
    ? settings.evolution : {};
}

/* the form <- GET /api/settings evolution partition (always present after
   lane A-1.5; the fallback below mirrors mycore.evolution.DEFAULT_SETTINGS
   so an absent block renders the same defaults the server would apply) */
function evoPrefill() {
  const ev = evoSettingsBlock();
  const en = document.getElementById("evoEnabled");
  if (en) en.setAttribute("aria-pressed", String(ev.enabled === true));
  const da = document.getElementById("evoDailyAt");
  if (da) da.value = ev.daily_at || "09:10";
  const wd = document.getElementById("evoWeeklyDay");
  if (wd) wd.value = EVO_DAYS.indexOf(ev.weekly_day) >= 0 ? ev.weekly_day : "sun";
  const md = document.getElementById("evoMonthlyDay");
  if (md) {
    const d = Number(ev.monthly_day);
    md.value = String(Number.isInteger(d) && d >= 1 && d <= 28 ? d : 1);
  }
}

/* display cross-check: the FORM (operator edits) vs the ACTIVE schedule
   served by GET /api/evolution. Equal -> the note stays hidden; different
   (unsaved edit, or settings stored elsewhere) -> one honest line saying
   the form is not applied yet. Never a silent guess, never a rewrite. */
function evoCrossCheck() {
  const el = document.getElementById("evoCrossNote");
  if (!el) return;
  const sc = (evoData && typeof evoData === "object") ? evoData : null;
  const da = document.getElementById("evoDailyAt");
  const wd = document.getElementById("evoWeeklyDay");
  const md = document.getElementById("evoMonthlyDay");
  const en = document.getElementById("evoEnabled");
  // before either side is loaded there is nothing honest to say
  if (!sc || !sc.schedule || sc.schedule.daily_at === undefined ||
      !da || !da.value || !wd || !md || !en) {
    el.hidden = true; el.textContent = ""; return;
  }
  const s = sc.schedule;
  const same = da.value === String(s.daily_at)
    && wd.value === String(s.weekly_day)
    && Number(md.value) === Number(s.monthly_day)
    && (en.getAttribute("aria-pressed") === "true") === Boolean(sc.enabled);
  el.hidden = same;
  if (!same) el.textContent = t("evo.diff",
    "form and the active schedule differ — press SAVE to apply");
}

async function evoSave() {
  const state = document.getElementById("evoSaveState");
  if (!state) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    state.className = "save-state err";
    state.textContent = t("save.needToken", "token required");
    return;
  }
  const wd = document.getElementById("evoWeeklyDay");
  const md = document.getElementById("evoMonthlyDay");
  const patch = { evolution: {
    enabled: document.getElementById("evoEnabled").getAttribute("aria-pressed") === "true",
    daily_at: ((document.getElementById("evoDailyAt") || {}).value || ""),
    weekly_day: wd ? wd.value : "sun",
    // an empty input yields NaN -> JSON null: the SERVER then answers with
    // its own 1..28 detail, shown verbatim below (nothing invented here)
    monthly_day: md ? parseInt(md.value, 10) : 1,
  } };
  state.className = "save-state";
  state.textContent = t("evo.working", "saving…");
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(patch),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      state.className = "save-state err";
      state.textContent = badTokenText();
      return;
    }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      state.className = "save-state err";
      state.textContent = details.length ? details.join("; ")
        : (body.error || ("HTTP " + res.status));
      return;
    }
    settings = Object.assign(settings, body.settings || patch);
    evoPrefill();              // re-read what the server actually stored
    state.className = "save-state";
    state.textContent = body.changed === false
      ? t("save.same", "no change ✓") : t("save.ok", "saved ✓");
    beep(880, 0.06);
    refreshEvolution();        // status line + badge + cross-check follow
  } catch (e) {
    state.className = "save-state err";
    state.textContent = String(e).slice(0, 60);
  }
}

/* exchange caps: prefilled from settings.web3 (the stored value), falling
   back to the capability block — both carry the same two numbers. */
function exCapPrefill() {
  const src = (settings.web3 && typeof settings.web3 === "object")
    ? settings.web3
    : ((capsData && typeof capsData.web3 === "object") ? capsData.web3 : null);
  if (!src) return;            // honest: no source -> the inputs stay empty
  const num = v => { const n = Number(v); return isFinite(n) ? String(n) : ""; };
  const pt = document.getElementById("exCapPerTx");
  const dc = document.getElementById("exCapDaily");
  if (pt) pt.value = num(src.auto_usd_per_tx);
  if (dc) dc.value = num(src.auto_usd_daily);
}

async function exCapSave() {
  const state = document.getElementById("exCapState");
  if (!state) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    state.className = "save-state err";
    state.textContent = t("save.needToken", "token required");
    return;
  }
  const val = id => {
    const el = document.getElementById(id);
    return el ? parseFloat(el.value) : NaN;   // empty -> NaN -> JSON null -> 400
  };
  const patch = { web3: { auto_usd_per_tx: val("exCapPerTx"),
                          auto_usd_daily: val("exCapDaily") } };
  state.className = "save-state";
  state.textContent = t("ex.capWorking", "saving…");
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(patch),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      state.className = "save-state err";
      state.textContent = badTokenText();
      return;
    }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      state.className = "save-state err";
      state.textContent = details.length ? details.join("; ")
        : (body.error || ("HTTP " + res.status));
      return;
    }
    settings = Object.assign(settings, body.settings || patch);
    state.className = "save-state";
    state.textContent = body.changed === false
      ? t("save.same", "no change ✓") : t("save.ok", "saved ✓");
    beep(880, 0.06);
    exCapPrefill();
    renderExThreshold();       // chips repaint at once …
    refreshCaps();             // … then the fresh catalog repaints them
  } catch (e) {
    state.className = "save-state err";
    state.textContent = String(e).slice(0, 60);
  }
}

/* ------------------------------------------ Overview system card (B2) --
   One kv row per capability block; a block the server did not send shows
   t("cap.unavailable") instead of a number. Names and counts only — this is
   the same no-auth catalog the smoke test scrubs for value substrings. */
function capRowsOf(c) {
  const rows = [];
  const NA = t("cap.unavailable", "unavailable");
  const push = (key, fb, val) => rows.push(
    [t(key, fb), (val === null || val === undefined) ? NA : String(val)]);
  const none = t("cap.none", "none");

  const tools = Array.isArray(c.tools) ? c.tools : null;
  push("cap.tools", "Registered tools", tools ? tools.length : null);
  if (tools) {
    const exT = tools
      .map(x => (x && typeof x === "object" ? String(x.name || "") : ""))
      .filter(n => n.indexOf("exchange_") === 0);
    if (exT.length) push("cap.exTools", "Exchange tools", exT.join(", "));
  }
  push("cap.skills", "Skills",
    Array.isArray(c.skills) ? c.skills.length : null);

  const ch = (c.channels && typeof c.channels === "object") ? c.channels : null;
  push("cap.channels", "Channels",
    (ch && Array.isArray(ch.enabled) && Array.isArray(ch.configured))
      ? t("cap.chanCounts", "{e} enabled · {c} configured")
          .replace("{e}", String(ch.enabled.length))
          .replace("{c}", String(ch.configured.length))
      : null);

  const hk = (c.hooks && typeof c.hooks === "object") ? c.hooks : null;
  push("cap.hooks", "Event hooks",
    (hk && Array.isArray(hk.events))
      ? (hk.events.length ? hk.events.join(", ") : none) : null);

  const cr = (c.cron && typeof c.cron === "object") ? c.cron : null;
  push("cap.cron", "Cron jobs",
    (cr && typeof cr.jobs === "number") ? cr.jobs : null);

  const br = (c.browser && typeof c.browser === "object") ? c.browser : null;
  push("cap.browser", "Browser automation",
    (br && typeof br.available === "boolean")
      ? (br.available ? t("cap.avail", "available")
                      : t("cap.noAvail", "not available"))
      : null);

  const tm = (c.terminal && typeof c.terminal === "object") ? c.terminal : null;
  push("cap.terminal", "Terminal backend",
    (tm && tm.backend !== undefined)
      ? (tm.backend ? String(tm.backend)
                    : (tm.note ? String(tm.note) : t("cap.terminalOff", "not set")))
      : null);

  const lm = (c.local_models && typeof c.local_models === "object")
    ? c.local_models : null;
  push("cap.localModels", "Local models",
    (lm && typeof lm.count === "number") ? lm.count : null);

  const myc = (c.mycore && typeof c.mycore === "object") ? c.mycore : null;
  const mcp = (myc && myc.mcp_servers && typeof myc.mcp_servers === "object")
    ? myc.mcp_servers : null;
  push("cap.mcp", "MCP servers",
    (mcp && Array.isArray(mcp.names))
      ? (mcp.names.length ? mcp.names.join(", ") : none) : null);

  const exb = (c.exchange && typeof c.exchange === "object") ? c.exchange : null;
  push("cap.venues", "Exchange venues",
    (exb && Array.isArray(exb.venues)) ? exb.venues.length : null);

  const w3 = (c.web3 && typeof c.web3 === "object") ? c.web3 : null;
  push("cap.web3", "Web3 auto caps",
    (w3 && w3.auto_usd_per_tx !== undefined && w3.auto_usd_daily !== undefined)
      ? ((Number(w3.auto_usd_per_tx) === 0 && Number(w3.auto_usd_daily) === 0)
          // console fix car (owner 2026-11-05): both caps at 0 IS the
          // fail-closed off state — "0 USD · 0 USD" noise becomes the honest
          // verdict (the exchange view keeps the full hint sentence).
          ? t("cap.web3Off", "off — nothing auto-approves")
          : t("ex.thr.perTx", "per-tx cap {v} USD")
              .replace("{v}", exNum(w3.auto_usd_per_tx)) + " · " +
            t("ex.thr.daily", "daily cap {v} USD")
              .replace("{v}", exNum(w3.auto_usd_daily)))
      : null);

  push("cap.env", "Environment overrides",
    Array.isArray(c.env_overrides)
      ? (c.env_overrides.length ? c.env_overrides.join(", ") : none) : null);

  return rows;
}

function renderCapGrid() {
  const grid = document.getElementById("capGrid");
  if (!grid) return;
  const c = (capsData && typeof capsData === "object") ? capsData : null;
  if (!c) {
    // before the FIRST fetch settles the table simply stays empty (nothing
    // is claimed yet); a failed/shapeless fetch says "unavailable" honestly
    if (!capsSeen) { grid.textContent = ""; return; }
    grid.innerHTML = `<tr><td colspan="2">${escapeHtml(
      t("cap.unavailable", "capability catalog unavailable"))}</td></tr>`;
    return;
  }
  grid.innerHTML = capRowsOf(c).map(([k, v]) =>
    `<tr><td>${escapeHtml(k)}</td><td>${escapeHtml(v == null ? "—" : String(v))}</td></tr>`)
    .join("");
}

/* ---------------------------------------------------- cron list (B2) --
   GET /api/cron stays a READ route (the 0.5.40 car adds a DELETE action via
   POST {action:"del"}, creation stays natural language / CLI / Telegram).
   Absent endpoint or shape -> honest note. */
let cronData = null;
let cronSeen = false;        // false until the FIRST cron fetch settles

/* car AE-1: a "test now" is a round trip in TWO halves — the click answers
   `queued` (that sentence already announces through #cronMsg), and the
   verdict arrives on a LATER poll, on a row a screen reader is not watching.
   Remember each job's class and announce the transition, never the first
   paint: a page that announces eight old verdicts on load is noise. */
let cronProbeSeen = Object.create(null);

function announceCronVerdicts() {
  const jobs = (cronData && Array.isArray(cronData.jobs)) ? cronData.jobs : [];
  jobs.forEach(job => {
    const id = String((job && job.id) || "");
    if (!id) return;
    const cls = (job.probe_result && typeof job.probe_result === "object")
      ? String(job.probe_result.class || "") : "";
    const prev = cronProbeSeen[id];
    const first = !(id in cronProbeSeen);
    cronProbeSeen[id] = cls;
    if (first || !cls || cls === prev) return;
    const sentence = cronProbeText(job);
    if (sentence) srAnnounce("actAnnounce", sentence);
  });
  // a job that vanished (deleted) must not resurrect its old class later
  const live = new Set(jobs.map(j => String((j && j.id) || "")));
  Object.keys(cronProbeSeen).forEach(id => {
    if (!live.has(id)) delete cronProbeSeen[id];
  });
}

async function refreshCron() {
  try {
    const d = await fetch("/api/cron").then(r => r.json());
    cronData = (d && typeof d === "object" && Array.isArray(d.jobs)) ? d : null;
  } catch (e) { cronData = null; }
  cronSeen = true;
  announceCronVerdicts();
  renderCronList();
}

/* car Y-1: the sentence for a job's last "test now" — the class word is
   translated, an unrecognised class is printed as itself (evidence over
   vocabulary, same rule as the channel rows), and a test nobody picked up
   escalates to the honest question instead of sounding hopeful forever. */
function cronProbeText(job) {
  // `null` coerces to 0 in Number(), which would read a FINISHED test as one
  // still waiting forever (live finding 2026-12-10: a completed row said
  // "test queued (waiting 0s)"). Only a real number counts as waiting.
  const waited0 = job.probe_awaited_sec;
  const waited = (typeof waited0 === "number" && Number.isFinite(waited0))
    ? waited0 : null;
  if (waited !== null) {
    const w = inboundAgeText(waited) || "0s";
    return waited >= 60
      ? t("cron.probe.stale",
          "test queued {v} ago — is the service running?")
          .replace("{v}", w)
      : t("cron.probe.queued", "test queued — the service sends it within a minute")
          .replace("{v}", w);
  }
  const res = (job.probe_result && typeof job.probe_result === "object")
    ? job.probe_result : null;
  if (!res) return "";                       // never tested: say nothing
  const cls = String(res.class || "");
  const age = inboundAgeText(res.age_sec);
  const ago = age ? t("cron.probe.at", " · {v} ago").replace("{v}", age) : "";
  const label = String(res.label || "");
  if (cls === "sent") {
    const via = label.indexOf("channel:") === 0
      ? t("cron.probe.via", " via {r}").replace("{r}", label.slice(8))
      : "";
    // car AG-1: `sent` = the transport took it; `ack` = the platform answered
    // with a message id, which is a receipt from the far side. Two different
    // claims, so they are two different sentences.
    const ack = String(res.receipt || "") === "ack"
      ? t("cron.probe.ack", " · acknowledged by the platform") : "";
    return t("cron.probe.sent", "test message sent{v}{x}{a}")
      .replace("{v}", via).replace("{x}", ack).replace("{a}", ago);
  }
  if (cls === "no_target") {
    return t("cron.probe.noTarget",
      "test not sent — this job has nowhere to deliver") + ago;
  }
  if (cls === "failed") {
    return t("cron.probe.failed", "test failed — the route refused it") + ago;
  }
  if (cls === "unknown") {
    return t("cron.probe.unknown", "test result unknown (unreadable record)")
      + ago;
  }
  return cls + ago;                          // unknown word: show the word
}

function renderCronList() {
  const el = document.getElementById("cronList");
  if (!el) return;
  if (!cronData) {
    if (!cronSeen) { el.textContent = ""; return; }   // not fetched yet
    el.innerHTML = `<div class="stat-note">${escapeHtml(
      t("cron.unavailable", "cron list unavailable"))}</div>`;
    return;
  }
  if (!cronData.jobs.length) {
    el.innerHTML = `<div class="stat-note">${escapeHtml(t("cron.empty",
      "no cron jobs yet — ask in chat, the CLI or any connected channel to create one"))}</div>` +
      `<div class="ctl-actions" style="margin-top:8px;">` +
      `<button class="btn" type="button" id="cronEmptyAsk" ` +
      `data-i18n="cron.emptyAsk">ASK IN CHAT</button></div>`;
    const ask = document.getElementById("cronEmptyAsk");
    if (ask) ask.addEventListener("click", () => {
      setView("chat", true);
      const input = document.getElementById("chatInput");
      if (input) {
        input.value = t("cron.emptyPrompt",
          "every morning at 8:00, send me a summary of yesterday's memory");
        try { input.focus(); } catch (e) { /* focus is optional */ }
      }
    });
    return;
  }
  const lostJobs = cronData.jobs.filter(j => j && j.last_delivery === "none");
  const lostNote = lostJobs.length
    ? `<div class="stat-note" style="color:var(--warn,#b45309);">` +
      escapeHtml(t("cron.lostBanner",
        "{n} job(s) fired with nowhere to deliver — check the chat target")
        .replace("{n}", String(lostJobs.length))) + `</div>`
    : "";
  el.innerHTML = lostNote + cronData.jobs.map(j => {
    const job = (j && typeof j === "object") ? j : {};
    const spec = String(job.spec || "");
    const title = String(job.text || spec);
    const meta = [];
    if (job.name) meta.push(String(job.name));   // X9: create-form label rides the row
    if (spec && job.text) meta.push(spec);
    if (job.origin !== null && job.origin !== undefined && job.origin !== "") {
      meta.push(t("cron.origin", "origin {v}").replace("{v}", String(job.origin)));
    }
    if (job.next) {
      meta.push(t("cron.next", "next {v}").replace("{v}", String(job.next)));
    }
    if (job.due) meta.push(t("cron.due", "due now"));
    // car C1 (A-3): control state rides the row — never hidden behind hover
    if (job.missed) meta.push(t("cron.missed", "missed"));
    else if (job.done) meta.push(t("cron.doneMark", "done"));
    if (job.paused) meta.push(t("cron.pausedMark", "paused"));
    if (job.catchup === "off") meta.push(t("cron.catchupOff", "catch-up off"));
    if (job.run_queued) meta.push(t("cron.runQueued", "run queued"));
    // car A-1: a job that cannot reach a chat, or whose last fire went
    // nowhere, says so ON THE ROW — a silent reminder must never look healthy.
    if (job.destination === "none" && !job.done) {
      meta.push(t("cron.noDestMark", "nowhere to deliver"));
    }
    if (job.last_delivery === "none") {
      meta.push(t("cron.lostMark", "last fire went nowhere ×{n}")
        .replace("{n}", String(job.lost_count || 1)));
    }
    const jid = String(job.id || "");
    const btn = (action, label, hint, value) =>
      `<button class="btn" type="button" data-cron-action="${action}" ` +
      `data-job="${escapeHtml(jid)}"${value ? ` data-value="${value}"` : ""} ` +
      `title="${escapeHtml(hint)}" ` +
      `style="padding:2px 7px;font-size:var(--fs-sub);">${escapeHtml(label)}</button>`;
    const ctrls = jid ? [
      job.paused
        ? btn("resume", t("cron.btnResume", "▶ resume"),
              t("cron.resumeHint", "allow this job to fire automatically"))
        : btn("pause", t("cron.btnPause", "⏸ pause"),
              t("cron.pauseHint", "stop automatic fires; manual run still works")),
      btn("run", t("cron.btnRun", "↻ run"),
          t("cron.runHint", "run it now (fires within a minute; the schedule is unchanged)")),
      job.catchup === "off"
        ? btn("catchup", t("cron.btnCuOn", "cu on"),
              t("cron.cuOnHint", "missed windows fire late once (default)"), "on")
        : btn("catchup", t("cron.btnCuOff", "cu off"),
              t("cron.cuOffHint", "missed windows are skipped, never fired late"), "off"),
    ].join(" ") : "";
    // car V-1: a job the banner warned about is FIXABLE on its own row — type
    // a chat id / route:target, or pin the fallback chat in one click. A job
    // that already has a target can let go of it again (clearing restores the
    // environment's answer, it never invents one).
    let tgt = "";
    if (jid && !job.done) {
      if (job.origin === null || job.origin === undefined) {
        // no pin yet: whether the job is warned ("none") or leaning on the
        // fallback, the operator can name a chat right here. (Live check
        // 2026-12-10: an install WITH a fallback otherwise had no control at
        // all, so the only way to pin was to switch the fallback off first.)
        const fb = cronData.fallback_chat
          ? `<button class="btn" type="button" data-cron-action="target" ` +
            `data-job="${escapeHtml(jid)}" data-value="@fallback" ` +
            `title="${escapeHtml(t("cron.tgtFallbackHint",
              "pin the fallback chat (MYCORE_WD_CHAT) to this job"))}" ` +
            `style="padding:2px 7px;font-size:var(--fs-sub);">` +
            `${escapeHtml(t("cron.tgtFallback", "use fallback chat"))}</button>`
          : "";
        tgt = `<span class="cron-target">` +
          `<input class="cron-target-in" type="text" data-cron-input="${escapeHtml(jid)}" ` +
          `placeholder="${escapeHtml(t("cron.tgtPlaceholder", "chat id or telegram:42"))}" ` +
          `aria-label="${escapeHtml(t("cron.tgtLabel", "delivery target"))}">` +
          `<button class="btn" type="button" data-cron-action="target" ` +
          `data-job="${escapeHtml(jid)}" ` +
          `title="${escapeHtml(t("cron.tgtSetHint",
            "send this job's output here instead of a log line"))}" ` +
          `style="padding:2px 7px;font-size:var(--fs-sub);">` +
          `${escapeHtml(t("cron.tgtSet", "set target"))}</button>${fb}</span>`;
      } else {
        tgt = `<button class="btn" type="button" data-cron-action="target" ` +
          `data-job="${escapeHtml(jid)}" data-value="" ` +
          `title="${escapeHtml(t("cron.tgtUnsetHint",
            "stop pinning a chat — the job falls back to the environment"))}" ` +
          `style="padding:2px 7px;font-size:var(--fs-sub);">` +
          `${escapeHtml(t("cron.tgtUnset", "clear target"))}</button>`;
      }
    }
    const del = jid
      ? `<button class="btn" id="cronDelBtn" type="button" data-job="${escapeHtml(jid)}" ` +
        `title="${escapeHtml(t("cron.delConfirm", "Delete cron job {id}?"))
          .replace("{id}", escapeHtml(jid))}" ` +
        `style="padding:2px 9px;font-size:var(--fs-sub);" aria-label="delete">×</button>`
      : "";
    // car Y-1: "test now" — one labelled test line through THIS job's own
    // delivery chain, queued for the service (this page never sends to a
    // chat). The verdict rides the row as evidence, in words.
    const probeTxt = cronProbeText(job);
    const waiting = typeof job.probe_awaited_sec === "number"
      && Number.isFinite(job.probe_awaited_sec);
    const probeBtn = (jid && !job.done)
      ? `<button class="btn cron-probe-btn" type="button" data-cron-action="probe" ` +
        `data-job="${escapeHtml(jid)}"${waiting ? " disabled" : ""} ` +
        `title="${escapeHtml(t("cron.probe.hint",
          "send ONE test message through this job's target — the schedule, "
          + "the next fire and the lost count are untouched"))}">` +
        `${escapeHtml(t("cron.probe.btn", "🔔 test"))}</button>`
      : "";
    const probeNote = probeTxt
      ? `<span class="stat-note cron-probe" data-cron-probe="${escapeHtml(jid)}" ` +
        `data-probe-class="${escapeHtml(String(
          (job.probe_result && job.probe_result.class) || "queued"))}" ` +
        `style="margin-top:0;">${escapeHtml(probeTxt)}</span>`
      : "";
    return `<div class="ctl-row" data-cron="${escapeHtml(jid)}">` +
      `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">${escapeHtml(title)}</label>` +
      `<span class="stat-note" style="margin-top:0;">${escapeHtml(meta.join(" · "))}</span>` +
      probeNote + tgt + ctrls + probeBtn + del +
      `</div>`;
  }).join("");
}

/* car C1 (A-3): the console leg of the per-job controls — pause / resume /
   run / catchup through POST /api/cron {action, id[, value]}, the SAME
   scheduler helpers the /cron command, the model tool and the ops CLI call
   (one grammar, four entries). The row re-renders from the RESPONSE row
   (byte-identical to a GET row); a refusal shows the server's detail
   verbatim. `run` answers queued:true because the SERVICE process fires it
   at its next 60 s tick — the note says so instead of pretending instant. */
async function cronControl(action, id, value) {
  const msg = document.getElementById("cronMsg");
  if (!id) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("save.needToken", "token required"); }
    return;
  }
  const payload = { action: action, id: id };
  // car V-1: "" is a REAL value (clear the target exactly like the server
  // documents) — only undefined/null mean "this action takes no value".
  if (value !== undefined && value !== null) payload.value = value;
  if (msg) { msg.className = "save-state"; msg.textContent = "…"; }
  try {
    const res = await fetch("/api/cron", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (!res.ok) {
      // car V-1: the DETAIL is the sentence that says why ("a target must be
      // a chat id …"); `error` is the category ("validation failed"). A
      // refusal must quote the reason, not the category.
      const err = (body && (Array.isArray(body.details) && body.details.length
        ? body.details.join("; ")
        : body.error)) || ("HTTP " + res.status);
      if (msg) {
        msg.className = "save-state err";
        msg.textContent = t("cron.ctlErr", "action failed: {e}")
          .replace("{e}", String(err));
      }
      return;
    }
    if (msg) {
      msg.className = "save-state";
      msg.textContent = action === "run"
        ? t("cron.ctlQueued", "queued — the service runs it within a minute")
        : action === "probe"
          ? t("cron.probe.ctlQueued",
              "test queued — the service sends it within a minute")
        : action === "target"
          ? (String(value || "") === ""
              ? t("cron.tgtCleared", "target cleared")
              : t("cron.tgtDone", "target set"))
          : "";
    }
    refreshCron();
  } catch (e) {
    if (msg) {
      msg.className = "save-state err";
      msg.textContent = t("cron.ctlErr", "action failed: {e}")
        .replace("{e}", String(e).slice(0, 120));
    }
  }
}

/* Wave 4 (X9): structured cron create — POST /api/cron {action:"create"}.
   The SAME registry/grammar as the NL/CLI paths, so one source of truth:
   a refusal renders the server's details[0] VERBATIM, a success takes the
   returned row (byte-identical to a GET row) straight into the list. The
   natural-language hint above stays — both creation paths coexist. */
async function cronCreate() {
  const btn = document.getElementById("cronCreateBtn");
  const msg = document.getElementById("cronCreateMsg");
  if (!btn || !msg) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("cred.needToken", "access token required — set it in Access");
    return;
  }
  const val = id => (((document.getElementById(id) || {}).value) || "");
  const payload = {
    action: "create",
    name: val("cronName").trim(),
    schedule: val("cronSpec").trim(),
    prompt: val("cronPrompt"),
  };
  btn.disabled = true;
  msg.className = "save-state";
  msg.textContent = t("cron.creating", "creating…");
  try {
    const res = await fetch("/api/cron", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      msg.className = "save-state err";
      msg.textContent = details[0] || body.error || ("HTTP " + res.status);
      return;
    }
    const job = body.job;
    if (job && typeof job === "object") {
      if (!cronData || typeof cronData !== "object" ||
          !Array.isArray(cronData.jobs)) cronData = { jobs: [], count: 0 };
      cronData.jobs.push(job);
      cronData.count = cronData.jobs.length;
      renderCronList();
    } else {
      refreshCron();                  // shape surprise: re-read, never guess
    }
    const set = (id, v) => {
      const el = document.getElementById(id);
      if (el) el.value = v;
    };
    set("cronName", ""); set("cronSpec", ""); set("cronPrompt", "");
    if (job && typeof job === "object" && job.destination === "none") {
      msg.className = "save-state err";
      msg.textContent = t("cron.createdNoDest",
        "created ✓ — but nowhere to deliver: connect a chat or set the " +
        "fallback chat, or this job will only write a log line");
    } else {
      msg.className = "save-state";
      msg.textContent = t("cron.created", "created ✓");
    }
  } catch (e) {
    msg.className = "save-state err";
    msg.textContent = t("cron.fail", "request failed — ") +
      String((e && e.message) || e).slice(0, 80);
  } finally {
    btn.disabled = false;
  }
}

/* ============================ Wave 5 delta1: X10 checkpoints + X11 profiles
   ----------------------------------------------------------------------
   X10 (Overview, Services card): GET /api/checkpoints is METADATA ONLY —
   id / time / size / repo-relative path / hash. A snapshot may cover a
   credential file, so no snapshot byte is ever rendered; the row layout is
   fixed and a failed read HIDES the block (an honest absence beats a guess).
   Restore is a Bearer-gated POST whose server refusal renders verbatim.

   X11 (Settings, CONSOLE card): GET /api/profiles is a read-only catalog of
   presence + counts (a slot value never renders); create/remove are
   Bearer-gated POSTs that run the SAME `aidog profile` CLI rules — the
   server owns every refusal and its details[0] shows word for word.
   All copy below is a t(key, fallback) string whose pack entries were added
   by the 0.5.53 i18n completion lane (795 keys per pack). */
let ckptData = null;

async function refreshCheckpoints() {
  try {
    const r = await fetch("/api/checkpoints");
    const d = r.ok ? await r.json() : null;
    ckptData = (d && Array.isArray(d.entries)) ? d : null;
  } catch (e) { ckptData = null; }
  renderCheckpoints();
}

function renderCheckpoints() {
  const box = document.getElementById("ckptBlock");
  const list = document.getElementById("ckptList");
  if (!box || !list) return;
  if (!ckptData) { box.hidden = true; return; }   // failed/absent read: hide
  const rows = (ckptData.entries || []).filter(
    c => c && Number.isFinite(Number(c.id)));
  if (!rows.length) {
    list.innerHTML = `<div class="stat-note">${escapeHtml(
      t("ckpt.empty", "no checkpoints yet"))}</div>`;
    box.hidden = false;
    return;
  }
  list.innerHTML = rows.map(c => {
    const id = Number(c.id);
    const bits = ["#" + id];
    if (c.when) bits.push(String(c.when));
    bits.push((Number(c.size) || 0) + " B");
    const p = String(c.path || c.file || "");
    const restore = `<button class="btn" type="button" ` +
      `data-ckpt-restore="${id}" ` +
      `title="${escapeHtml(t("ckpt.restoreTip",
        "Restore this checkpoint — the current file is snapshotted first, so the restore is itself undoable"))}" ` +
      `style="padding:2px 9px;font-size:var(--fs-sub);" ` +
      `aria-label="restore checkpoint ${id}">` +
      `${escapeHtml(t("ckpt.restoreBtn", "RESTORE"))}</button>`;
    return `<div class="ctl-row" data-ckpt="${id}">` +
      `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
      `${escapeHtml(bits.join(" · "))}</label>` +
      `<span class="stat-note" style="margin-top:0;overflow-wrap:anywhere;" ` +
      `title="${escapeHtml(p)}">${escapeHtml(p)}</span>` +
      restore + `</div>`;
  }).join("");
  box.hidden = false;
}

async function checkpointRestore(id) {
  const msg = document.getElementById("ckptMsg");
  if (!msg) return;
  const ask = t("ckpt.restoreConfirm",
    "Restore checkpoint #{id}? The current file is snapshotted first, " +
    "so the restore is itself undoable.").replace("{id}", id);
  if (!window.confirm(ask)) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("cred.needToken",
      "access token required — set it in Access");
    return;
  }
  msg.className = "save-state";
  msg.textContent = t("ckpt.restoring", "restoring…");
  try {
    const res = await fetch("/api/checkpoints", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "restore", id: Number(id) }) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      msg.className = "save-state err";
      msg.textContent = details[0] || body.error || ("HTTP " + res.status);
      return;
    }
    msg.className = "save-state";
    msg.textContent = t("ckpt.restored", "restored ✓");
    refreshCheckpoints();
  } catch (e) {
    msg.className = "save-state err";
    msg.textContent = t("cron.fail", "request failed — ") +
      String((e && e.message) || e).slice(0, 80);
  }
}

let profData = null;

async function refreshProfiles() {
  try {
    const r = await fetch("/api/profiles");
    const d = r.ok ? await r.json() : null;
    profData = (d && Array.isArray(d.profiles)) ? d : null;
  } catch (e) { profData = null; }
  renderProfiles();
}

function renderProfiles() {
  const list = document.getElementById("profList");
  if (!list) return;
  if (!profData) {
    list.innerHTML = `<div class="stat-note">${escapeHtml(
      t("prof.unavailable", "profiles unavailable"))}</div>`;
    return;
  }
  // active name reuses the status row's own `profile` field ("" = default)
  const active = (statusData && typeof statusData.profile === "string")
    ? statusData.profile : String(profData.active || "");
  const head = `<div class="stat-note" style="margin-top:0;">${escapeHtml(
    t("prof.active", "active profile") + ": " + (active || "default"))}</div>`;
  const rows = (profData.profiles || []).map(p => {
    const name = String((p && p.name) || "");
    if (!name) return "";
    const badge = p.default
      ? `<span class="chat-badge">${escapeHtml(
          t("prof.defaultBadge", "default"))}</span>` : "";
    const bits = [p.secrets ? "secrets ✓" : "secrets –",
                  p.settings ? "settings ✓" : "settings –",
                  p.web_port ? ("port " + p.web_port) : "port –",
                  (p.state_files === null || p.state_files === undefined)
                    ? "state unknown"
                    : ("state " + p.state_files + " file" +
                       (p.state_files === 1 ? "" : "s"))];
    if (p.active) bits.push(t("prof.activeMark", "active"));
    if (!p.default && p.can_remove === false) {
      bits.push(t("prof.stateNotEmpty", "state must be empty to remove"));
    }
    // the × stays for every non-default row: the SERVER owns the refusal and
    // its detail renders verbatim (hiding it would hide the honest error)
    const del = p.default ? "" :
      `<button class="btn" type="button" data-prof-rm="${escapeHtml(name)}" ` +
      `title="${escapeHtml(t("prof.rmTip", "Remove this profile (only when its state dir is empty)"))}" ` +
      `style="padding:2px 9px;font-size:var(--fs-sub);" ` +
      `aria-label="remove profile ${escapeHtml(name)}">×</button>`;
    return `<div class="ctl-row" data-prof="${escapeHtml(name)}">` +
      `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
      `${escapeHtml(name)}${badge}</label>` +
      `<span class="stat-note" style="margin-top:0;">` +
      `${escapeHtml(bits.join(" · "))}</span>` + del + `</div>`;
  }).join("");
  list.innerHTML = head + rows;
}

async function profileCreate() {
  const btn = document.getElementById("profCreateBtn");
  const msg = document.getElementById("profMsg");
  const input = document.getElementById("profName");
  if (!btn || !msg || !input) return;
  const name = String(input.value || "").trim();
  if (!name) {
    msg.className = "save-state err";
    msg.textContent = t("prof.nameRequired", "profile name required");
    return;
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("cred.needToken",
      "access token required — set it in Access");
    return;
  }
  btn.disabled = true;
  msg.className = "save-state";
  msg.textContent = t("prof.creating", "creating…");
  try {
    const res = await fetch("/api/profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "create", name: name }) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      msg.className = "save-state err";
      msg.textContent = details[0] || body.error || ("HTTP " + res.status);
      return;
    }
    input.value = "";
    msg.className = "save-state";
    msg.textContent = t("prof.created", "created ✓");
    refreshProfiles();
  } catch (e) {
    msg.className = "save-state err";
    msg.textContent = t("cron.fail", "request failed — ") +
      String((e && e.message) || e).slice(0, 80);
  } finally {
    btn.disabled = false;
  }
}

async function profileRm(name) {
  const msg = document.getElementById("profMsg");
  if (!name || !msg) return;
  const ask = t("prof.rmConfirm",
    'Remove profile "{name}"? It is deleted only when its state dir is empty.')
    .replace("{name}", name);
  if (!window.confirm(ask)) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("cred.needToken",
      "access token required — set it in Access");
    return;
  }
  msg.className = "save-state";
  msg.textContent = t("prof.removing", "removing…");
  try {
    const res = await fetch("/api/profiles", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "rm", name: name }) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      msg.className = "save-state err";
      msg.textContent = details[0] || body.error || ("HTTP " + res.status);
      return;
    }
    msg.className = "save-state";
    msg.textContent = t("prof.removed", "removed ✓");
    refreshProfiles();
  } catch (e) {
    msg.className = "save-state err";
    msg.textContent = t("cron.fail", "request failed — ") +
      String((e && e.message) || e).slice(0, 80);
  }
}

/* ------------------------------------ activation & operations (0.5.40) --
   Lane B of the activation & operations car. Four honest console faces:
     - ACTIVATION card (Overview, FIRST card): GET /api/setup — required
       slot / endpoint / service rows, each with a fix deep-link into the
       Settings control that repairs it, a fresh-run welcome line (or run
       `aidog setup` in a terminal) and #actRecheck. A build without the
       endpoint keeps the whole card hidden — an honest absence, never a
       guessed state. Credential values never appear: presence/format only.
     - Bot block: token + allowlist presence/format chips, service state and
       #svcRestartBtn -> confirm -> POST /api/service/restart {target:
       "service"} -> poll GET /api/status up to 20s for state "running";
       409 / failure / timeout each render their own honest line with the
       server error verbatim.
     - Doctor: POST /api/doctor/run -> summary counts + up to 80 verbatim
       output lines in a scrollable monospace block (button disabled while
       running; non-zero FAIL is output, not an error).
     - cron delete: per-row #cronDelBtn[data-job] -> confirm -> POST /api/cron
       {action:"del", id} -> list refresh; creation stays natural-language. */
let setupData = null, setupUnavailable = false, setupBusy = false;
/* Car HUB-8: a 409 from CREATE MY KEY is proof the key exists even when the
   last /api/setup read predates it. The recipe stays painted until a read
   says the slot is empty again — the refusal must not blink away. */
let accessGetForced = false;
let setupRequest = null;

/* item id -> the Settings control that fixes it (deep-link target) */
const ACT_FIX = {
  web_token: { slot: "WEB_TOKEN" },
  model_key: { slot: "MODEL_API_KEY" },
  tg_token: { slot: "MYCORE_TG_TOKEN" },
  tg_allowlist: { slot: "AIDOG_TG_ALLOWED_USERS" },
  model_endpoint: { field: "mycUrl" },
  service: { restart: true },
};

/* Internal identifier behind each checklist row — HOVER TITLE ONLY since
   car 5 (0.5.48): the visible label is plain language (packs act.item.*),
   the exact name rides `title` so a hover (or a server 400 detail) still
   shows what to look for in secrets.env / settings. */
const ACT_INTERNAL = {
  web_token: "WEB_TOKEN",
  model_key: "MODEL_API_KEY",
  tg_token: "MYCORE_TG_TOKEN",
  tg_allowlist: "AIDOG_TG_ALLOWED_USERS",
  model_endpoint: "mycore.base_url",
};

function actChip(text, tone) {
  // relayout P3: the chip speaks the shared four-state vocabulary through a
  // class — an inline colour would outrank the chip stylesheet and keep
  // speaking the old green dialect (design §3, one status set).
  const cls = tone === "ok" ? "st-ok"
    : tone === "bad" ? "st-err"
    : tone === "warn" ? "st-warn" : "st-off";
  return `<span class="chat-badge ${cls}">${escapeHtml(text)}</span>`;
}

function actTone(state) {
  const s = String(state || "");
  if (s === "set" || s === "reachable" || s === "running") return "ok";
  if (s === "empty" || s === "unreachable" || s === "stopped") return "bad";
  if (s === "invalid" || s.indexOf("pending") === 0) return "warn";
  return "";                       // unknown state: raw text, neutral chip
}

function actChipText(state) {
  const s = String(state || "");
  const key = s.indexOf("pending") === 0 ? "pending" : s;
  const map = {
    set: ["act.st.set", "set ✓"],
    empty: ["act.st.empty", "empty ✗"],
    invalid: ["act.st.invalid", "invalid ⚠"],
    reachable: ["act.st.reachable", "reachable ✓"],
    unreachable: ["act.st.unreachable", "unreachable ✗"],
    running: ["act.st.running", "running ✓"],
    stopped: ["act.st.stopped", "stopped"],
    pending: ["act.st.pending", "pending (fail-closed)"],
  };
  if (map[key]) return t(map[key][0], map[key][1]);
  return s || "—";                 // server state verbatim, never invented
}

function renderSetup() {
  paintChanTgRow();             // car I: the Channels TG row tracks setupData
  paintTokenCreate();           // T-1: the create-key row follows the server truth
  paintFirstRun();              // T-1: and so does the first-run strip's lead
  const card = document.getElementById("actCard");
  if (!card) return;
  const service = document.getElementById("actService");
  if (service) service.hidden = !setupData;
  if (!setupData) {
    card.hidden = !setupUnavailable;
    card.style.display = setupUnavailable ? "" : "none";
    const tgBotHide = document.getElementById("tgBotState");
    if (tgBotHide) { tgBotHide.hidden = true; tgBotHide.textContent = ""; }
    const badge = document.getElementById("actBadge");
    if (badge) {
      badge.textContent = "—";
      badge.classList.remove("st-ok", "st-warn");
    }
    const start = document.getElementById("actStart");
    if (start) {
      start.hidden = !setupUnavailable;
      start.textContent = t("act.cliCheck", "In a terminal, run ./aidog setup --check.");
    }
    const list = document.getElementById("actList");
    if (list) list.replaceChildren();
    return;
  }
  card.hidden = false;
  card.style.display = "";
  const ready = setupData.ready === true;
  const badge = document.getElementById("actBadge");
  if (badge) {
    badge.textContent = ready ? t("act.ready", "READY ✓")
      : t("act.notReady", "NOT READY");
    // relayout P3: the badge speaks the shared four-state vocabulary — an
    // inline colour would outrank the chip stylesheet and keep it green.
    badge.classList.toggle("st-ok", ready);
    badge.classList.toggle("st-warn", !ready);
  }
  // fresh-run welcome: this IS the first-boot onboarding (3 steps + the CLI)
  const start = document.getElementById("actStart");
  if (start) {
    start.hidden = ready;
    if (!ready) {
      const startCn = regionCode() === "cn";
      start.innerHTML = escapeHtml(t(startCn ? "act.start.cn" : "act.start",
        startCn
          ? "Welcome — 3 steps to activate: 1) set the console access token, " +
            "2) connect a chat channel — Feishu, DingTalk, WeChat or Telegram " +
            "(Telegram needs a route you provide here), 3) point the model " +
            "endpoint. Fix each row below, or run in a terminal:"
          : "Welcome — 3 steps to activate: 1) set the console access token, " +
            "2) connect a chat channel — bot token and owner allowlist, " +
            "3) point the model endpoint. Fix each row below, or run in a terminal:")) + " " +
        `<code style="font-family:Consolas,monospace;font-size:var(--fs-sub);` +
        `color:var(--blue-ink);border:1px dashed var(--line);` +
        `padding:1px 6px;border-radius:6px;">aidog setup</code>` +
        // car B (mass-market 4.1): point step 3 at the one-click presets —
        // same checklist, just an easier door
        `<div class="stat-note" style="margin-top:4px;">` +
        `${escapeHtml(t("act.startTip",
          "Tip: the Model card has one-click presets — OpenAI-compatible / " +
          "Ollama / LM Studio — with local-server auto-detection " +
          "(a local server needs no API key)."))}</div>` +
        // car D (5.1, keyless branch): the watchdog mode is a REAL start —
        // no brain, no key, no terminal. One button to the SENSE board.
        `<div class="stat-note" style="margin-top:4px;">` +
        `${escapeHtml(t("act.startKeyless",
          "No API key yet? Start in watchdog mode — no brain needed: watch " +
          "a page or set a reminder on the SENSE board, and add a brain " +
          "later."))} ` +
        `<button class="btn" type="button" data-jrn-go="sniff" ` +
        `data-i18n="act.startKeylessGo">OPEN THE SENSE BOARD</button></div>`;
    }
  }
  const items = Array.isArray(setupData.items) ? setupData.items : [];
  const list = document.getElementById("actList");
  if (list) {
    list.innerHTML = items.map(it => {
      const o = (it && typeof it === "object") ? it : {};
      const id = String(o.id || "");
      if (!id) return "";
      const label = t("act.item." + id, id);
      const opt = o.required === false
        ? ` <span class="stat-note" style="margin-top:0;display:inline;">` +
          `${escapeHtml(t("act.optional", "optional"))}</span>` : "";
      const fix = ACT_FIX[id]
        ? `<button class="btn" type="button" data-act-fix="${escapeHtml(id)}" ` +
          `style="padding:3px 10px;">${escapeHtml(t("act.fix", "FIX"))}</button>`
        : "";
      const hint = o.hint
        ? `<div class="stat-note" style="margin-top:0;">` +
          `${escapeHtml(t(String(o.hint), String(o.hint_en || "")))}</div>`
        : "";
      return `<div data-act-item="${escapeHtml(id)}">` +
        `<div class="ctl-row">` +
        `<label style="flex:1;min-width:0;overflow-wrap:anywhere;"` +
        `${ACT_INTERNAL[id] ? ` title="${escapeHtml(ACT_INTERNAL[id])}"` : ""}>` +
        `${escapeHtml(label)}</label>${opt}` +
        actChip(actChipText(o.state), actTone(o.state)) + fix +
        `</div>${hint}</div>`;
    }).join("");
  }
  // bot block: token / allowlist presence + format, service state — painted
  // into BOTH faces (Overview #actBotState + Settings Telegram card
  // #tgBotState) from the same honest setup payload; a missing payload
  // leaves the Settings chip hidden (renderSetup already returned above).
  const find = id => items.find(x => x && x.id === id) || null;
  const parts = [];
  ["tg_token", "tg_allowlist"].forEach(id => {
    const o = find(id);
    if (!o) return;
    parts.push(escapeHtml(t("act.item." + id, id)) + " " +
      actChip(actChipText(o.state), actTone(o.state)));
  });
  const svc = String(setupData.service || "");
  if (svc) {
    parts.push(escapeHtml(t("act.item.service", "Chat service")) + " " +
      actChip(actChipText(svc), actTone(svc)));
  }
  const botHtml = parts.length ? parts.join(" · ") : "—";
  const bot = document.getElementById("actBotState");
  if (bot) bot.innerHTML = botHtml;
  const tgBot = document.getElementById("tgBotState");
  if (tgBot) { tgBot.hidden = false; tgBot.innerHTML = botHtml; }
}

function refreshSetup() {
  if (!setupRequest) {
    const retry = document.getElementById("actRecheck");
    const msg = document.getElementById("actMsg");
    if (retry) retry.disabled = true;
    if (msg) {
      msg.className = "save-state";
      msg.textContent = t("act.checking", "checking…");
    }
    setupRequest = readSetup().finally(() => {
      setupRequest = null;
      if (retry) retry.disabled = false;
    });
  }
  return setupRequest;
}

async function readSetup() {
  const msg = document.getElementById("actMsg");
  let reason = "network error";
  try {
    const res = await fetch("/api/setup", { redirect: "error" });
    if (res.status === 404) {
      setupData = null;       // legacy console has no setup endpoint
      setupUnavailable = false;
    } else {
      reason = `HTTP ${res.status}`;
      if (!res.ok) throw new Error(reason);
      reason = "invalid response";
      const d = await res.json();
      if (!d || !Array.isArray(d.items) || typeof d.ready !== "boolean") {
        throw new Error(reason);
      }
      setupData = d;
      setupUnavailable = false;
    }
    if (msg) { msg.className = "save-state"; msg.textContent = ""; }
  } catch {
    setupUnavailable = true;
    if (msg) {
      msg.className = "save-state err";
      msg.textContent = t("act.checkFail", "setup check failed: {e}")
        .replace("{e}", reason);
    }
  }
  renderSetup();
  paintAccessGet();            // car HUB-8: recipe follows the server truth
  renderOvState();             // round C (P4): ready / endpoint state follows
  renderOvTech();
  nbsOnSetup();                // novice car: checklist model/bot steps follow this read
  frLand();                    // green-build first run: land on the one real step
}

/* --- green-build first run (0.5.133) ---------------------------------- *
   deploy/portable/launch.py appends ?firstrun=1 exactly once per folder, and
   only when that folder's /api/setup is not ready. The console still decides:
     - setupData.ready true  -> this person already configured a model, so the
       hand-off would be a lie: stay on Overview, never show the strip;
     - setupData unavailable -> honest absence (no endpoint / network error):
       Overview, its normal face;
     - not ready             -> open Settings, show #frStrip, drop the query so
       the address bar reads the truth (?view=settings) and a refresh stays put.
   Runs from readSetup(), so the decision is made on REAL state, never a guess. */
let firstRunPending = params.get("firstrun") === "1";

function frLand() {
  if (!firstRunPending) return;
  firstRunPending = false;              // one landing per page load, ever
  const strip = document.getElementById("frStrip");
  if (!setupData || setupData.ready === true) {
    if (strip) strip.hidden = true;
    return;
  }
  if (strip) strip.hidden = false;
  paintFirstRun();                      // T-1: key step before the model step
  setView("settings", true);
  const p = new URLSearchParams(location.search);
  p.delete("firstrun");
  p.set("view", "settings");
  try {
    history.replaceState(null, "", location.pathname + "?" + p.toString());
  } catch (e) { /* file:// or a locked history: the landing stands anyway */ }
  window.scrollTo(0, 0);
}

/* Novice car 0.5.134: a deep link must never land on a control it cannot
   show. An element inside a CLOSED <details> is not rendered, so focus()
   and scrollIntoView() are silent no-ops — the "I pressed SHOW ME THE
   FIELD and nothing happened" class of bug this repo keeps finding. Open
   every enclosing fold first, then let the caller scroll/focus normally. */
function openFolds(el) {
  if (!el || typeof el.closest !== "function") return el;
  let d = el.closest("details");
  while (d) {
    if (!d.open) d.open = true;
    d = (d.parentElement && d.parentElement.closest)
      ? d.parentElement.closest("details") : null;
  }
  return el;
}

function actFocusEl(el) {
  if (!el) return;
  openFolds(el);
  try { el.scrollIntoView({ block: "center", behavior: "smooth" }); }
  catch (e) { el.scrollIntoView(); }
  const input = (el.querySelector && el.querySelector("input, textarea")) || el;
  if (input && typeof input.focus === "function") {
    try { input.focus({ preventScroll: true }); } catch (e) { input.focus(); }
  }
}

/* fix path: deep-link to the control that repairs this item */
function actFix(id) {
  const fix = ACT_FIX[id];
  if (!fix) return;
  if (fix.restart) {
    const b = document.getElementById("svcRestartBtn");
    actFocusEl(b);
    return;
  }
  setView("settings", true);
  requestAnimationFrame(() => {
    if (fix.slot) {
      const sel = `#credList [data-slot="${fix.slot}"]`;
      // Guided settings hides whole cards (display:none via .is-filtered);
      // focusing a hidden row is a silent no-op — the beginner clicks FIX
      // and nothing happens (novice pass 2026-12-06, P1). Reveal the target
      // card first, the same way nbsGoBot does for its deep links.
      const reveal = (el) => {
        const card = el && el.closest(".card");
        if (card) card.classList.remove("is-filtered");
        return el;
      };
      const row = document.querySelector(sel);
      if (row) { actFocusEl(reveal(row)); return; }
      loadCreds().then(() => {
        const loaded = document.querySelector(sel);
        if (loaded) actFocusEl(reveal(loaded));
      });
      return;
    }
    if (fix.field) actFocusEl(document.getElementById(fix.field));
  });
}

/* shared chat-service restart (Overview #svcRestartBtn + Settings Telegram
   card #tgRestartBtn): confirm -> POST /api/service/restart {target:
   "service"} -> poll /api/status up to 20s. Behavior for the Overview face
   is byte-for-byte the pre-existing one (activation E2E U2 depends on it). */
async function svcRestartWith(btn, msg) {
  if (!btn || !msg) return;
  if (!window.confirm(t("act.restartConfirm",
      "Restart the chat service now? Bot token / allowlist / tool changes " +
      "take effect after a restart."))) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("save.needToken", "token required");
    return;
  }
  btn.disabled = true;
  msg.className = "save-state";
  msg.textContent = t("act.restarting", "restarting… waiting for the service");
  try {
    const res = await fetch("/api/service/restart", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ target: "service" }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) {
      msg.className = "save-state err";
      msg.textContent = badTokenText();
      btn.disabled = false;
      return;
    }
    if (!res.ok) {
      const err = (body && (body.error || (Array.isArray(body.details) &&
        body.details.length && body.details.join("; ")))) || ("HTTP " + res.status);
      msg.className = "save-state err";
      msg.textContent = (res.status === 409
        ? t("act.restartNoTmux", "no service session to restart (tmux) — start it first")
        : t("act.restartFail", "restart failed")) + " · " + String(err);
      btn.disabled = false;
      refreshSetup();
      return;
    }
    // restart accepted: poll /api/status up to 20s for state "running"
    const deadline = Date.now() + 20000;
    let running = false;
    while (Date.now() < deadline) {
      await actSleep(1500);
      try {
        const st = await fetch("/api/status").then(r => r.json());
        const s = st && st.mycore && st.mycore.service && st.mycore.service.state;
        if (st && typeof st === "object") { statusData = st; renderStatus(); }
        if (s === "running") { running = true; break; }
      } catch (e) { /* transient while the service restarts — keep waiting */ }
    }
    if (running) {
      msg.className = "save-state";
      msg.textContent = t("act.restartOk", "service restarted ✓");
      beep(880, 0.06);
    } else {
      msg.className = "save-state err";
      msg.textContent = t("act.restartTimeout",
        "the service did not report running within 20s — check the Overview panels");
    }
  } catch (e) {
    msg.className = "save-state err";
    msg.textContent = t("act.restartFail", "restart failed") + " · " +
      String(e).slice(0, 120);
  }
  btn.disabled = false;
  refreshSetup();
}

/* two faces of the same flow (element ids resolved at call time) */
function svcRestart() {
  return svcRestartWith(
    document.getElementById("svcRestartBtn"),
    document.getElementById("svcRestartMsg"));
}
function tgRestart() {
  return svcRestartWith(
    document.getElementById("tgRestartBtn"),
    document.getElementById("tgRestartMsg"));
}

/* ------------------------------------------------------ doctor (0.5.40) -- */
async function doctorRun() {
  const btn = document.getElementById("doctorRunBtn");
  const out = document.getElementById("doctorOut");
  const msg = document.getElementById("doctorMsg");
  if (!btn || !out || !msg) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    msg.className = "save-state err";
    msg.textContent = t("save.needToken", "token required");
    return;
  }
  btn.disabled = true;
  msg.className = "save-state";
  msg.textContent = t("cap.doctorRunning", "running doctor…");
  out.hidden = true;
  out.textContent = "";
  try {
    const res = await fetch("/api/doctor/run", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({}),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) {
      msg.className = "save-state err";
      msg.textContent = badTokenText();
      return;
    }
    if (!res.ok) {
      const err = (body && (body.error || (Array.isArray(body.details) &&
        body.details.length && body.details.join("; ")))) || ("HTTP " + res.status);
      msg.className = "save-state err";
      msg.textContent = t("cap.doctorErr", "doctor run failed: {e}")
        .replace("{e}", String(err));
      out.hidden = false;
      out.textContent = msg.textContent;
      return;
    }
    const lines = Array.isArray(body.lines) ? body.lines.map(String) : [];
    // the doctor's own summary line passes through verbatim when it parsed;
    // without it the counts are composed from the parsed numbers instead
    const counts = t("cap.doctorCounts", "FAIL {f} · WARN {w}")
      .replace("{f}", String(body.fail == null ? 0 : body.fail))
      .replace("{w}", String(body.warn == null ? 0 : body.warn));
    const summary = (typeof body.summary === "string" && body.summary)
      ? body.summary : counts;
    out.textContent = lines.length ? lines.slice(0, 80).join("\n") : summary;
    out.hidden = false;
    msg.className = "save-state" + ((Number(body.fail) || 0) > 0 ? " err" : "");
    msg.textContent = summary;
  } catch (e) {
    msg.className = "save-state err";
    msg.textContent = t("cap.doctorErr", "doctor run failed: {e}")
      .replace("{e}", String(e).slice(0, 120));
  } finally {
    btn.disabled = false;
  }
}

/* ------------------------------------------------- cron delete (0.5.40) -- */
async function cronDel(id) {
  const msg = document.getElementById("cronMsg");
  if (!id) return;
  if (!window.confirm(t("cron.delConfirm", "Delete cron job {id}?")
      .replace("{id}", id))) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("save.needToken", "token required"); }
    return;
  }
  if (msg) { msg.className = "save-state"; msg.textContent = "…"; }
  try {
    const res = await fetch("/api/cron", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "del", id: id }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (!res.ok) {
      const err = (body && (body.error || (Array.isArray(body.details) &&
        body.details.length && body.details.join("; ")))) || ("HTTP " + res.status);
      if (msg) {
        msg.className = "save-state err";
        msg.textContent = t("cron.delErr", "delete failed: {e}")
          .replace("{e}", String(err));
      }
      return;
    }
    if (msg) { msg.className = "save-state"; msg.textContent = ""; }
    refreshCron();               // the row disappearing is the confirmation
  } catch (e) {
    if (msg) {
      msg.className = "save-state err";
      msg.textContent = t("cron.delErr", "delete failed: {e}")
        .replace("{e}", String(e).slice(0, 120));
    }
  }
}

/* ------------------------------------------------ mission board (0.5.44) --
   Settings MISSIONS card (autonomous-ops car, Lane F): reads
   GET /api/mission -> {reporting, active|null, recent[≤10], count} and
   drives POST /api/mission {action: start|pause|resume|stop} with the
   Bearer token. The reporting tier select writes its own settings partition
   (POST /api/settings {mission:{reporting}} — the same validated merge every
   other block uses) AND rides along with start, so the displayed tier is
   never a guess: it is what GET /api/mission reports. Honest states only:
   no active mission renders `mission.idle`, an unreachable board renders
   `mission.unavail`, a server 400/409 detail passes through VERBATIM (it
   names the state rule — never a value). `goal` is user input: escaped here,
   never a credential, and capped at the server's 4000-char limit. */
let missionData = null, missionSeen = false, missionBusy = false;
/* car 2 task board (0.5.45 Lane I): the selected mission's DETAIL pane.
   `missionDetailId` is the selection (null = list view, unchanged),
   `missionDetail` the last honest GET /api/mission?id= payload, and
   `missionDetailErr` the verbatim failure (404/network) — never a guess. */
let missionDetailId = null, missionDetail = null, missionDetailErr = null;

function missionTrunc(s, n) {
  const str = String(s == null ? "" : s);
  return str.length > n ? str.slice(0, n) + "…" : str;
}

function missionStateLabel(st) {
  return t("mission.st." + st, String(st == null ? "" : st));
}

async function refreshMission() {
  try {
    const d = await fetch("/api/mission").then(r => r.json());
    if (d && typeof d === "object") { missionData = d; missionSeen = true; }
    else throw new Error("bad payload");
  } catch (e) {
    // keep the last honest snapshot after the first success (setup parity)
    if (!missionSeen) missionData = null;
  }
  renderMission();
  // an OPEN detail rides the same poll cadence — refreshed in place (the
  // loading state only ever shows before the first successful fetch)
  if (missionDetailId) await missionFetchDetail();
}

/* one GET /api/mission?id= round trip for the current selection; a failure
   replaces the pane content with the server's own words (404 detail /
   error / HTTP code / exception text) — the board never invents rows. */
async function missionFetchDetail() {
  const mid = missionDetailId;
  if (!mid) return;
  try {
    const res = await fetch("/api/mission?id=" + encodeURIComponent(mid));
    const body = await res.json().catch(() => null);
    if (missionDetailId !== mid) return;          // the user switched away
    const m = (body && typeof body === "object" && body.mission
      && typeof body.mission === "object") ? body.mission : null;
    if (!res.ok || !m) {
      const err = (body && ((Array.isArray(body.details) && body.details.length
        && body.details.join("; ")) || body.error)) || ("HTTP " + res.status);
      missionDetailErr = String(err);
      missionDetail = null;
    } else {
      missionDetail = m;
      missionDetailErr = null;
    }
  } catch (e) {
    missionDetailErr = String(e).slice(0, 140);
    missionDetail = null;
  }
  renderMission();
}

async function missionOpen(mid) {
  missionDetailId = String(mid || "");
  missionDetail = null;
  missionDetailErr = null;
  renderMission();                            // loading state, no claim yet
  await missionFetchDetail();
}

function missionBack() {
  missionDetailId = null;
  missionDetail = null;
  missionDetailErr = null;
  renderMission();
}

/* localized relative time for `last_report_at` (epoch seconds): compact
   units (m/h/d) travel inside the template so every locale reads "N unit
   ago" naturally. */
function missionAgo(ts) {
  const n = Number(ts);
  if (!Number.isFinite(n) || n <= 0) return t("mission.never", "never");
  const s = Math.max(0, Date.now() / 1000 - n);
  if (s < 90) return t("mission.agoNow", "just now");
  const v = s < 3600 ? Math.round(s / 60) + "m"
    : s < 86400 ? Math.round(s / 3600) + "h"
    : Math.round(s / 86400) + "d";
  return t("mission.ago", "{v} ago").replace("{v}", v);
}

/* milestone-level status is NOT in the API payload (Lane H returns
   id/title/subtasks only) — derive it deterministically from the subtask
   rows so the badge never claims more than the server said: a gap blocks
   the read, then any blocked, then any running, then all-done. */
function missionMsStatus(m) {
  const subs = (m && Array.isArray(m.subtasks)) ? m.subtasks : [];
  if (!subs.length) return "pending";
  if (subs.some(s => s && s.status === "degraded")) return "degraded";
  if (subs.some(s => s && s.status === "blocked")) return "blocked";
  if (subs.some(s => s && s.status === "running")) return "running";
  if (subs.every(s => s && s.status === "done")) return "done";
  return "pending";
}

const MISSION_SYM = { done: "✓", running: "▸", degraded: "⊘",
                      blocked: "⛔", pending: "○" };

function missionStateChip(st) {
  const tone = (st === "running" || st === "done") ? "ok"
    : (st === "degraded") ? "warn"
    : (st === "sealed" || st === "paused_approve") ? "bad" : "";
  return actChip(missionStateLabel(st), tone);
}

/* one budget segment: used/max with a warning colour at >=80% and red at
   the limit — numbers are the server's own (budget vs budget_used). */
function missionBudSeg(label, used, max, fmt) {
  const u = Number(used), m = Number(max);
  const uu = Number.isFinite(u) ? u : 0;
  const mm = Number.isFinite(m) ? m : 0;
  const pct = mm > 0 ? uu / mm : 0;
  const cls = pct >= 1 ? " over" : pct >= 0.8 ? " warn" : "";
  const txt = t(label.k, label.f)
    .replace("{u}", fmt(uu)).replace("{m}", fmt(mm));
  return `<span class="md-seg${cls}">${escapeHtml(txt)}</span>`;
}

/* ------------------- car 3 (0.5.46 Lane K2): constraints + approvals ---
   The three A-face start constraints travel in GET ?id= detail rows as
   `deadline` / `redlines` / `deliverable` (null = unset, never invented).
   The deadline renders as a RELATIVE time with a red past-deadline line —
   the server validated "future" at start, time keeps running. The
   approvals block is badge + deep links ONLY: approval happens in the
   EXISTING Web3 panel behind the Bearer gate, never here. */
function missionSpan(sec) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  if (s < 60) return s + "s";
  if (s < 3600) return Math.round(s / 60) + "m";
  if (s < 86400) {
    const h = Math.floor(s / 3600), m = Math.round((s % 3600) / 60);
    return m ? h + "h " + m + "m" : h + "h";
  }
  const d = Math.floor(s / 86400), h2 = Math.round((s % 86400) / 3600);
  return h2 ? d + "d " + h2 + "h" : d + "d";
}

function missionConstraintsHtml(m) {
  const parts = [];
  if (m.deadline) {
    const raw = String(m.deadline);
    const ts = Date.parse(raw);
    let inner, over = false;
    if (Number.isNaN(ts)) {           // an odd stored value shows verbatim
      inner = t("mission.deadlineLbl", "DEADLINE") + ": " + raw;
    } else if (ts <= Date.now()) {
      over = true;
      inner = "\u23f0 " + t("mission.deadlineOver", "deadline {ago}")
        .replace("{ago}", missionAgo(ts / 1000));
    } else {
      inner = "\u23f0 " + t("mission.deadlineIn", "deadline in {v}")
        .replace("{v}", missionSpan((ts - Date.now()) / 1000));
    }
    parts.push(`<div class="md-cs${over ? " over" : ""}">${escapeHtml(inner)}</div>`);
  }
  if (m.redlines) {
    parts.push(`<div class="md-cs"><span class="md-cs-l">` +
      `${escapeHtml(t("mission.redlinesLbl", "RED LINES"))}</span>` +
      `${escapeHtml(String(m.redlines))}</div>`);
  }
  if (m.deliverable) {
    parts.push(`<div class="md-cs"><span class="md-cs-l">` +
      `${escapeHtml(t("mission.deliverableLbl", "DELIVERABLE"))}</span>` +
      `${escapeHtml(String(m.deliverable))}</div>`);
  }
  return parts.join("");
}

function missionApprovalsHtml(m) {
  const appr = Array.isArray(m.approvals) ? m.approvals : [];
  if (m.state !== "paused_approve" && !appr.length) return "";
  let rows;
  if (appr.length) {
    rows = appr.map(a => {
      const ids = (a && Array.isArray(a.plans)) ? a.plans : [];
      const links = ids.map(pid =>
        `<a class="md-planlink" href="#" data-plan-link="` +
        `${escapeHtml(String(pid))}" title="` +
        `${escapeHtml(t("mission.apprOpen", "open in the Web3 panel"))}">` +
        `${escapeHtml(String(pid))}</a>`).join(" ");
      const lab = t("mission.apprTask", "task {t} · {n} plan(s) waiting")
        .replace("{t}", String((a && a.task) || "?"))
        .replace("{n}", String(ids.length));
      return `<div class="md-appr"><span class="md-appr-t">` +
        `${escapeHtml(lab)}</span> ${links}</div>`;
    }).join("");
  } else {
    rows = `<div class="stat-note">${escapeHtml(
      t("mission.apprEmpty", "approval queue empty"))}</div>`;
  }
  return `<div class="md-sec">${escapeHtml(
      t("mission.approvals", "APPROVALS"))}</div>` + rows +
    `<div class="stat-note">${escapeHtml(t("mission.approveHint",
      "approve in the Web3 panel — the mission resumes on its own, " +
      "nothing to do here"))}</div>`;
}

/* deep link into the EXISTING Web3 panel: switch view (the actFix/orch
   posture), let the approval queue load, then scroll + pulse the plan card
   that carries this id. No second decision surface, no fetch of our own. */
function missionGoPlan(pid) {
  const id = String(pid || "").replace(/["\\]/g, "");
  if (!id) return;
  setView("exchange", true);
  const focus = () => {
    const el = document.querySelector('#exPlans [data-plan="' + id + '"]');
    if (!el || typeof el.scrollIntoView !== "function") return false;
    el.scrollIntoView({ block: "center" });
    el.classList.add("plan-focus");
    setTimeout(() => el.classList.remove("plan-focus"), 2400);
    return true;
  };
  if (focus()) return;
  let tries = 0;                       // the list may still be loading
  const iv = setInterval(() => {
    tries += 1;
    if (focus() || tries >= 24) clearInterval(iv);
  }, 150);
}

function renderMissionDetail() {
  const box = document.getElementById("missionDetail");
  if (!box) return;
  if (!missionDetailId) { box.hidden = true; box.innerHTML = ""; return; }
  box.hidden = false;
  const back = `<span class="btn md-back" id="missionDetailBack" role="button"` +
    ` tabindex="0">${escapeHtml(t("mission.back", "← back to list"))}</span>`;
  if (missionDetailErr) {
    box.innerHTML = `<div class="md-head">${back}</div>` +
      `<div class="stat-note" role="alert">${escapeHtml(
        t("mission.err", "mission request failed: {e}")
          .replace("{e}", missionDetailErr))}</div>`;
    return;
  }
  if (!missionDetail) {                 // first fetch in flight: no claim
    box.innerHTML = `<div class="md-head">${back}</div>` +
      `<div class="stat-note">…</div>`;
    return;
  }
  const m = missionDetail;
  const prog = (m.progress && typeof m.progress === "object") ? m.progress : {};
  const meta = [String(m.id || ""), String(m.reporting || ""),
    t("mission.tasks", "tasks {d} of {t}")
      .replace("{d}", String(prog.done == null ? 0 : prog.done))
      .replace("{t}", String(prog.total == null ? 0 : prog.total))]
    .map(escapeHtml).join(" · ");
  const deg = Number(prog.degraded || 0);
  const degChip = deg > 0
    ? ` ${actChip(t("mission.st.degraded", "degraded") + " " + deg, "warn")}` : "";
  const lastRep = m.last_report_at
    ? t("mission.lastReport", "last report {ago}")
        .replace("{ago}", missionAgo(m.last_report_at))
    : t("mission.lastReport", "last report {ago}")
        .replace("{ago}", t("mission.never", "never"));

  /* car 3: the three constraints + the approval queue (badge + deep links) */
  const csHtml = missionConstraintsHtml(m);
  const apprHtml = missionApprovalsHtml(m);

  /* budget + usage: the resolved guard values (frozen at start) vs honest
     counters — >=80% amber, >=100% red (missionBudSeg paints it). */
  const b = (m.budget && typeof m.budget === "object") ? m.budget : {};
  const bu = (m.budget_used && typeof m.budget_used === "object")
    ? m.budget_used : {};
  const oneDec = v => String(Math.round(Number(v) * 10) / 10);
  const budHtml = `<div class="md-bud">` +
    missionBudSeg({ k: "mission.buSlices", f: "slices {u} of {m}" },
      bu.slices, b.max_slices, v => String(Math.round(v))) +
    missionBudSeg({ k: "mission.buWall", f: "wall {u} of {m}h" },
      bu.wall_hours, b.max_wall_hours, oneDec) +
    missionBudSeg({ k: "mission.buCalls", f: "calls {u} of {m}" },
      bu.daily_calls, b.max_daily_model_calls, v => String(Math.round(v))) +
    `</div>`;

  /* milestones + subtask check-states: symbols only, statuses projected
     exactly as the server sent them (in_progress -> running upstream). */
  const plan = (m.plan && typeof m.plan === "object") ? m.plan : null;
  let planHtml;
  if (!plan || !Array.isArray(plan.milestones) || !plan.milestones.length) {
    planHtml = `<div class="stat-note">${escapeHtml(
      t("mission.noPlan", "no plan yet — this mission has not been planned"))}</div>`;
  } else {
    const items = plan.milestones.map(ms => {
      const title = String((ms && (ms.title || ms.text)) || "");
      const stt = missionMsStatus(ms);
      const subs = (ms && Array.isArray(ms.subtasks)) ? ms.subtasks : [];
      const subHtml = subs.map(s => {
        const ss = String((s && s.status) || "pending");
        const sym = MISSION_SYM[ss] || MISSION_SYM.pending;
        return `<div class="md-sub s-${escapeHtml(ss)}">` +
          `<span class="md-sym" aria-hidden="true">${sym}</span>` +
          `<span>${escapeHtml(String((s && s.text) || ""))}</span>` +
          `<span class="md-sub-st">${escapeHtml(
            t("mission.st." + ss, ss))}</span></div>`;
      }).join("");
      return `<div class="md-ms">` +
        `<div class="md-ms-head">${missionStateChip(stt)}` +
        `<span class="md-ms-title">${escapeHtml(title)}</span></div>` +
        subHtml + `</div>`;
    }).join("");
    planHtml = `<div class="md-sec">${escapeHtml(
      t("mission.milestones", "MILESTONES"))}</div>${items}`;
  }

  /* method-exhaustion summary: marked/total in a native <details>, blockers
     listed verbatim when present (both scrubbed server-side). */
  const methods = (plan && Array.isArray(plan.methods)) ? plan.methods : [];
  const blockers = (plan && Array.isArray(plan.blockers)) ? plan.blockers : [];
  let methHtml = "";
  if (methods.length) {
    const mk = methods.filter(x => x && x.marked).length;
    const rowsM = methods.map(x =>
      `<div class="md-meth${x && x.marked ? " on" : ""}">` +
      `<span aria-hidden="true">${x && x.marked ? "✓" : "○"}</span> ` +
      `${escapeHtml(missionTrunc(String((x && x.text) || ""), 160))}</div>`).join("");
    methHtml = `<details class="md-methods"><summary>${escapeHtml(
      t("mission.methods", "methods {m} of {t} marked")
        .replace("{m}", String(mk)).replace("{t}", String(methods.length)))}` +
      `</summary>${rowsM}`;
    if (blockers.length) {
      methHtml += `<div class="md-sec">${escapeHtml(
        t("mission.blockers", "blockers"))}</div>` +
        blockers.map(x => `<div class="md-meth">${escapeHtml(
          missionTrunc(String(x), 160))}</div>`).join("");
    }
    methHtml += `</details>`;
  }

  /* event tail (≤20, scrubbed upstream): kind + text, escaped, scrollable */
  const events = Array.isArray(m.events) ? m.events : [];
  const evHtml = events.length
    ? `<div class="md-events">` + events.map(ev => {
        const e = (ev && typeof ev === "object") ? ev : {};
        return `<div class="md-ev"><span class="md-ev-kind">${escapeHtml(
          String(e.kind || ""))}</span>${escapeHtml(String(e.text || ""))}</div>`;
      }).join("") + `</div>`
    : `<div class="stat-note">${escapeHtml(
        t("mission.noEvents", "no events yet"))}</div>`;

  box.innerHTML =
    `<div class="md-head">${back}${missionStateChip(String(m.state || ""))}` +
    `<span class="stat-note md-meta">${meta}${degChip}</span></div>` +
    `<div class="md-goal">${escapeHtml(missionTrunc(m.goal, 400))}</div>` +
    `<div class="stat-note">${escapeHtml(lastRep)}</div>` +
    csHtml + apprHtml +
    budHtml + planHtml + methHtml +
    `<div class="md-sec">${escapeHtml(t("mission.events", "EVENT TAIL"))}</div>` +
    evHtml;
}

function renderMission() {
  renderMissionDetail();               // the pane follows its own state
  const stateEl = document.getElementById("missionState");
  const recentEl = document.getElementById("missionRecent");
  const sel = document.getElementById("missionReporting");
  const startBtn = document.getElementById("missionStartBtn");
  const pauseBtn = document.getElementById("missionPauseBtn");
  const resumeBtn = document.getElementById("missionResumeBtn");
  const stopBtn = document.getElementById("missionStopBtn");
  if (!stateEl) return;

  if (!missionData) {
    stateEl.hidden = !missionSeen;          // before the first probe: no claim
    if (missionSeen) {
      stateEl.textContent = t("mission.unavail", "mission board unavailable");
    }
    if (recentEl) { recentEl.hidden = true; recentEl.innerHTML = ""; }
    if (startBtn) startBtn.disabled = missionBusy;
    [pauseBtn, resumeBtn, stopBtn].forEach(b => { if (b) b.disabled = true; });
    return;
  }

  const active = missionData.active || null;
  // the select shows the STORED tier — never a local guess
  if (sel && typeof missionData.reporting === "string" && sel.value !== missionData.reporting
      && document.activeElement !== sel) {
    sel.value = missionData.reporting;
  }

  if (!active) {
    stateEl.hidden = false;
    stateEl.textContent = t("mission.idle", "no active mission — idle");
  } else {
    const prog = (active.progress && typeof active.progress === "object")
      ? active.progress : {};
    const goal = missionTrunc(active.goal, 120);
    const meta = [
      String(active.id || ""),
      missionStateLabel(active.state),
      t("mission.tasks", "tasks {d} of {t}")
        .replace("{d}", String(prog.done == null ? 0 : prog.done))
        .replace("{t}", String(prog.total == null ? 0 : prog.total)),
      String(active.reporting || missionData.reporting || ""),
    ].map(escapeHtml).join(" · ");
    stateEl.hidden = false;
    // the ACTIVE line opens its own detail too (the board's primary target);
    // car 3: a paused_approve row also carries the red "approval pending"
    // badge — the detail pane holds the plan deep links behind it
    const actBadge = active.state === "paused_approve"
      ? " " + actChip(t("mission.awaitBadge", "approval pending"), "bad")
      : "";
    stateEl.innerHTML = `<div class="md-open" role="button" tabindex="0"` +
      ` data-mid="${escapeHtml(String(active.id || ""))}">` +
      `<div>${meta}${actBadge}</div>` +
      `<div style="opacity:.85;">${escapeHtml(goal)}</div></div>`;
  }

  // recent tail: a compact honest table, never invented rows
  if (recentEl) {
    const rows = Array.isArray(missionData.recent) ? missionData.recent : [];
    if (!rows.length) {
      recentEl.hidden = true;
      recentEl.innerHTML = "";
    } else {
      recentEl.hidden = false;
      recentEl.innerHTML = rows.map(r => {
        const row = (r && typeof r === "object") ? r : {};
        const mid = String(row.id || "");
        const meta = [mid, missionStateLabel(row.state)]
          .map(escapeHtml).join(" · ");
        const rowBadge = row.state === "paused_approve"
          ? " " + actChip(t("mission.awaitBadge", "approval pending"), "bad")
          : "";
        const sel = (mid && mid === missionDetailId) ? " is-sel" : "";
        return `<div class="ctl-row mission-row${sel}" role="button" tabindex="0"` +
          ` data-mid="${escapeHtml(mid)}">` +
          `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
          `${escapeHtml(missionTrunc(row.goal, 90))}</label>` +
          `<span class="stat-note" style="margin-top:0;">${meta}${rowBadge}</span></div>`;
      }).join("");
    }
  }

  if (startBtn) startBtn.disabled = missionBusy || !!active;
  // car 2: pause is legal from running AND degraded (Lane H edge)
  if (pauseBtn) pauseBtn.disabled = missionBusy || !active ||
    (active.state !== "running" && active.state !== "degraded");
  if (resumeBtn) resumeBtn.disabled = missionBusy || !active || active.state !== "paused_user";
  if (stopBtn) stopBtn.disabled = missionBusy || !active;
}

async function missionAction(action) {
  const msg = document.getElementById("missionMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("save.needToken", "token required"); }
    return;
  }
  const payload = { action: action };
  if (action === "start") {
    const goalEl = document.getElementById("missionGoal");
    const goal = goalEl ? goalEl.value.trim() : "";
    if (!goal) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = t("mission.needGoal",
          "goal required — describe what to accomplish"); }
      return;
    }
    payload.goal = goal;
    const sel = document.getElementById("missionReporting");
    if (sel) payload.reporting = sel.value;
    // car 2 budget override: only the FILLED fields travel — blank means
    // "use the settings defaults" (the server merges over settings anyway).
    // A non-numeric entry in a number input yields "" (skipped); an
    // out-of-range NUMBER is sent and the SERVER refuses it 400 — its
    // detail renders verbatim below, never a local guess.
    const bget = id => {
      const el = document.getElementById(id);
      const v = el ? String(el.value || "").trim() : "";
      if (v === "") return null;
      const n = Number(v);
      return Number.isFinite(n) ? n : null;
    };
    const budget = {};
    const bs = bget("missionBudgetSlices");
    if (bs !== null) budget.max_slices = bs;
    const bw = bget("missionBudgetWall");
    if (bw !== null) budget.max_wall_hours = bw;
    const bc = bget("missionBudgetCalls");
    if (bc !== null) budget.max_daily_model_calls = bc;
    if (Object.keys(budget).length) payload.budget = budget;
    // car 3 constraints: only FILLED fields travel (blank = unset); the
    // datetime-local value becomes an ISO8601 instant — the server owns
    // every rule (future / <=500 / <=200) and its 400 detail renders
    // verbatim below, never a local guess
    const dlEl = document.getElementById("missionDeadline");
    if (dlEl && dlEl.value) {
      const when = new Date(dlEl.value);
      if (!Number.isNaN(when.getTime())) payload.deadline = when.toISOString();
    }
    const rlEl = document.getElementById("missionRedlines");
    const rl = rlEl ? String(rlEl.value || "").trim() : "";
    if (rl) payload.redlines = rl;
    const dvEl = document.getElementById("missionDeliverable");
    const dv = dvEl ? String(dvEl.value || "").trim() : "";
    if (dv) payload.deliverable = dv;
  } else {
    const active = missionData && missionData.active;
    if (!active || !active.id) return;
    payload.id = String(active.id);
    if (action === "stop" && !window.confirm(t("mission.stopConfirm",
        "Stop mission {id}? It will be sealed with evidence.")
        .replace("{id}", payload.id))) return;
  }
  missionBusy = true;
  renderMission();
  if (msg) { msg.className = "save-state"; msg.textContent = "…"; }
  try {
    const res = await fetch("/api/mission", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = badTokenText(); }
      return;
    }
    if (!res.ok) {
      const det = (Array.isArray(body.details) && body.details.length)
        ? body.details.join("; ") : null;
      const err = det || body.error || ("HTTP " + res.status);
      if (msg) { msg.className = "save-state err";
        msg.textContent = t("mission.err", "mission request failed: {e}")
          .replace("{e}", String(err)); }
      return;
    }
    if (msg) {
      msg.className = "save-state";
      if (action === "stop") {
        // car A-1: the console cannot reach a chat; the final report is
        // queued for the service leg. Say where it goes — or that it can
        // only be written to the log.
        const r = (body && body.report) || {};
        msg.textContent = r.destination === "none"
          ? t("mission.stopNoDest",
              "stopped — final report stays in the log (no chat target)")
          : t("mission.stopQueued",
              "stopped — final report is on its way to the chat");
      } else {
        msg.textContent = action === "start"
          ? t("mission.started", "mission started ✓")
          : t("save.ok", "saved ✓");
      }
    }
    beep(880, 0.06);
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("mission.err", "mission request failed: {e}")
        .replace("{e}", String(e).slice(0, 120)); }
  }
  missionBusy = false;
  await refreshMission();
}

/* tier select -> its own settings partition (live, no SAVE button) */
async function missionTierWrite(value) {
  const msg = document.getElementById("missionMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("save.needToken", "token required"); }
    return;
  }
  if (msg) { msg.className = "save-state"; msg.textContent = "…"; }
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ mission: { reporting: value } }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = badTokenText(); }
    } else if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      if (msg) { msg.className = "save-state err";
        msg.textContent = details.length ? details.join("; ")
          : (body.error || "error"); }
    } else {
      if (msg) { msg.className = "save-state";
        msg.textContent = t("save.ok", "saved ✓"); }
    }
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = String(e).slice(0, 120); }
  }
  await refreshMission();
}

/* car 3 (0.5.46 Lane K2): the reporter settings next to the tier select —
   quiet window ("" or HH:MM-HH:MM, may cross midnight) + min_interval
   (0..86400, 0 = tier default). Same write posture as missionTierWrite:
   Bearer POST /api/settings {mission:{...}} on `change`, server 400 detail
   VERBATIM in #missionMsg (it names the grammar, never a value), and the
   stored values re-prefill from the write response so the form can never
   drift from what the server actually holds. */
async function missionCfgWrite() {
  const msg = document.getElementById("missionMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("save.needToken", "token required"); }
    return;
  }
  const qEl = document.getElementById("missionQuietHours");
  const iEl = document.getElementById("missionMinInterval");
  const quiet = qEl ? String(qEl.value || "").trim() : "";
  const rawI = iEl ? String(iEl.value || "").trim() : "";
  let mi = 0;
  if (rawI !== "") {
    const n = Number(rawI);
    mi = Number.isFinite(n) ? n : rawI;   // a non-number still travels: the
  }                                       // server refuses it 400, honestly
  if (msg) { msg.className = "save-state"; msg.textContent = "…"; }
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ mission: { quiet_hours: quiet,
                                        min_interval: mi } }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = badTokenText(); }
      return;
    }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      if (msg) { msg.className = "save-state err";
        msg.textContent = details.length ? details.join("; ")
          : (body.error || "error"); }
      return;
    }
    if (body.settings && typeof body.settings === "object") {
      settings.mission = body.settings.mission || settings.mission;
      missionPrefillCfg();
    }
    if (msg) { msg.className = "save-state";
      msg.textContent = t("save.ok", "saved ✓"); }
    beep(880, 0.06);
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = String(e).slice(0, 120); }
  }
}

/* form <- GET /api/settings mission partition (always present: the server
   keeps DEFAULT_SETTINGS resident). Never fight the caret: an element the
   user is editing keeps its local value. */
function missionPrefillCfg() {
  const m = (settings && settings.mission
    && typeof settings.mission === "object") ? settings.mission : {};
  const q = document.getElementById("missionQuietHours");
  if (q && document.activeElement !== q) {
    q.value = m.quiet_hours == null ? "" : String(m.quiet_hours);
  }
  const i = document.getElementById("missionMinInterval");
  if (i && document.activeElement !== i) {
    const v = Number(m.min_interval);
    i.value = Number.isFinite(v) ? String(v) : "0";
  }
}

/* ============================ Car P-A2: CONVERSATION card ================
   Which way the dog answers (text / voice / both) per channel and input
   kind, plus the persona that sounds (docs/design/conversation_mode_design.md
   §2.5 + voice_cast_design.md). The whole matrix is ONE settings block
   (`mycore.conversation`), so every control writes the block on `change`
   through the SAME Bearer POST /api/settings path the mission card uses:
   the server's 400 detail renders verbatim in #convMsg (it names the field
   and the shape, never a value), and the write response re-prefills the form
   so it can never drift from what the server holds.

   The cast and tone OPTION lists are filled from GET /api/voice (`casts`),
   so the persona table lives in exactly one place (mycore.voicecast). Before
   that fetch lands, a stored value that has no option yet is APPENDED rather
   than silently dropped — the form shows the truth, not an empty select. */
let voiceInfo = null;     // GET /api/voice payload (null = never loaded)
let convCasts = [];       // [{id, gender, tones}] — the persona catalog

function convSetSelect(id, value) {
  const el = document.getElementById(id);
  if (!el || document.activeElement === el) return;
  if (value === undefined || value === null || value === "") return;
  const want = String(value);
  if (!Array.prototype.some.call(el.options, o => o.value === want)) {
    const opt = document.createElement("option");
    opt.value = want;
    opt.textContent = want;
    el.appendChild(opt);
  }
  el.value = want;
}

function convSetNumber(id, value, fallback) {
  const el = document.getElementById(id);
  if (!el || document.activeElement === el) return;
  const n = Number(value);
  el.value = Number.isFinite(n) ? String(n) : String(fallback);
}

/* tone options follow the SELECTED cast (a persona only offers its own
   tones); the catalog is the only source, and the current value is kept when
   the list has not arrived yet. */
function convToneOptions() {
  const castEl = document.getElementById("convCast");
  const toneEl = document.getElementById("convTone");
  if (!toneEl) return;
  const cast = castEl ? String(castEl.value || "") : "";
  const row = convCasts.find(c => c.id === cast);
  let tones = (row && Array.isArray(row.tones)) ? row.tones.slice() : [];
  if (!tones.length && cast === "custom" && voiceInfo
      && Array.isArray(voiceInfo.custom_tones)) {
    tones = voiceInfo.custom_tones.slice();   // the union the grammar accepts
  }
  if (!tones.length && voiceInfo && voiceInfo.cast === cast
      && Array.isArray(voiceInfo.tones)) {
    tones = voiceInfo.tones.slice();
  }
  const keep = String(toneEl.value || "");
  if (!tones.length && keep) tones = [keep];
  if (!tones.length) return;              // nothing honest to offer yet
  toneEl.textContent = "";
  tones.forEach(tn => {
    const opt = document.createElement("option");
    opt.value = String(tn);
    opt.textContent = String(tn);
    toneEl.appendChild(opt);
  });
  toneEl.value = tones.indexOf(keep) >= 0 ? keep : tones[0];
}

function renderConvEngine() {
  const el = document.getElementById("convEngine");
  if (!el) return;
  const v = (voiceInfo && typeof voiceInfo === "object") ? voiceInfo : null;
  if (!v) { el.textContent = ""; return; }
  const probed = (v.probe && Number(v.probe.voices)) || 0;
  el.textContent = v.available
    ? t("conv.engineOk", "engine: edge-tts present · {n} voices probed")
        .replace("{n}", String(probed))
    : t("conv.engineAbsent",
        "engine: edge-tts is not installed on this machine — PREVIEW will "
        + "answer with the server's honest error class");
}

async function loadVoiceInfo() {
  try {
    const res = await fetch("/api/voice");
    const d = res.ok ? await res.json() : null;
    if (!d || typeof d !== "object") return false;
    voiceInfo = d;
    if (Array.isArray(d.casts) && d.casts.length) convCasts = d.casts;
  } catch (e) {
    return false;            // keep the last render
  }
  convToneOptions();
  renderConvEngine();
  return true;
}

/* Car HUB-19: the desktop window's layout, chosen from the console.

   The four words are the server's closed set (`web/server.py DESKTOP_MODES`),
   and the value written here is the SAME `desktop.mode` the window's own
   layout buttons write — one fact, two doors. Nothing is inferred: a stored
   word outside the set leaves the shipped default in place instead of showing
   a layout nobody picked. */
const DESK_MODES = ["presence", "cockpit", "deck", "studio"];

function deskPrefill() {
  const sel = document.getElementById("deskMode");
  if (!sel) return;
  const block = (settings && settings.desktop && typeof settings.desktop === "object")
    ? settings.desktop : {};
  const mode = DESK_MODES.includes(block.mode) ? block.mode : "presence";
  sel.value = mode;
}

async function deskWrite() {
  const sel = document.getElementById("deskMode");
  const note = document.getElementById("deskModeMsg");
  if (!sel) return;
  const say = (kind, text) => {
    if (!note) return;
    note.className = kind === "err" ? "save-state err" : "save-state";
    note.textContent = String(text || "");
  };
  const mode = String(sel.value || "");
  const prev = (settings && settings.desktop) ? settings.desktop.mode : "presence";
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    say("err", t("save.needToken", "token required"));
    sel.value = DESK_MODES.includes(prev) ? prev : "presence";
    return;
  }
  say("ok", "…");
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ desktop: { mode } }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) {
      say("err", badTokenText());
      sel.value = DESK_MODES.includes(prev) ? prev : "presence";
      return;
    }
    if (!res.ok) {
      // A refusal names the field; the select must not keep a word the store
      // does not hold (the window would open somewhere nobody chose).
      const details = Array.isArray(body.details) ? body.details : [];
      say("err", details.length ? details.join("; ") : (body.error || "error"));
      sel.value = DESK_MODES.includes(prev) ? prev : "presence";
      return;
    }
    const back = (body.settings && body.settings.desktop) || {};
    settings.desktop = Object.assign({}, settings.desktop || {}, back);
    deskPrefill();
    say("ok", t("save.ok", "saved ✓"));
    beep(880, 0.06);
  } catch (e) {
    say("err", String(e).slice(0, 120));
  }
}

function convPrefill() {
  const mc = (settings && settings.mycore && typeof settings.mycore === "object")
    ? settings.mycore : {};
  const cv = (mc.conversation && typeof mc.conversation === "object")
    ? mc.conversation : {};
  const chan = name => ((cv[name] && typeof cv[name] === "object") ? cv[name] : {});
  // The shipped matrix (mycore.conversation.DEFAULT_SETTINGS): typed stays
  // text, voice gets a voice note back, 300 chars, auto language. A server
  // whose read model omitted a field must not silently flip a select to its
  // first <option> — that would display a policy nobody chose.
  convSetSelect("convConsoleTyped", chan("console").typed || "text");
  convSetSelect("convConsoleVoice", chan("console").voice || "voice");
  convSetSelect("convTgTyped", chan("tg").typed || "text");
  convSetSelect("convTgVoice", chan("tg").voice || "voice");
  convSetSelect("convDesktopTyped", chan("desktop").typed || "text");
  convSetSelect("convDesktopVoice", chan("desktop").voice || "voice");
  convSetNumber("convMaxChars", cv.max_voice_chars, 300);
  convSetSelect("convVoiceLang", cv.voice_lang || "auto");
  convSetSelect("convCast", cv.cast || "warm-female");
  convToneOptions();
  convSetSelect("convTone", cv.tone || "warm");
  renderConvEngine();
  loadVoiceInfo();           // idempotent: fills the catalog + the badge
}

function convNote(kind, text) {
  const el = document.getElementById("convMsg");
  if (!el) return;
  el.className = kind === "err" ? "save-state err" : "save-state";
  el.textContent = String(text || "");
}

async function convWrite() {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    convNote("err", t("save.needToken", "token required"));
    return;
  }
  const val = id => {
    const el = document.getElementById(id);
    return el ? String(el.value || "").trim() : "";
  };
  const rawMax = val("convMaxChars");
  // a non-number still travels: the server refuses it 400, honestly
  const maxChars = rawMax === "" ? 300 : Number(rawMax);
  // Car P-A2: the partition is written WHOLE (parse_config applies only the
  // keys it is sent), so the stored block is the base — a card that cannot
  // show `custom`/`cast_style` must never reset them to their defaults.
  const cur = (settings && settings.mycore
    && settings.mycore.conversation
    && typeof settings.mycore.conversation === "object")
    ? settings.mycore.conversation : {};
  const conv = Object.assign({}, cur, {
    console: { typed: val("convConsoleTyped"), voice: val("convConsoleVoice") },
    tg: { typed: val("convTgTyped"), voice: val("convTgVoice") },
    desktop: { typed: val("convDesktopTyped"), voice: val("convDesktopVoice") },
    max_voice_chars: maxChars,
    voice_lang: val("convVoiceLang"),
    cast: val("convCast")
  });
  const tone = val("convTone");
  if (tone) conv.tone = tone;     // an empty tone is refused by the server;
  convNote("ok", "…");            // never send a lie the form does not hold
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ mycore: { conversation: conv } }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) { convNote("err", badTokenText()); return; }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      convNote("err", details.length ? details.join("; ")
        : (body.error || "error"));
      return;
    }
    if (body.settings && typeof body.settings === "object") {
      settings.mycore = Object.assign({}, settings.mycore || {},
        body.settings.mycore || {});
      convPrefill();
    }
    convNote("ok", t("save.ok", "saved ✓"));
    beep(880, 0.06);
  } catch (e) {
    convNote("err", String(e).slice(0, 120));
  }
}

/* PREVIEW speaks a fixed sample through the SAME synthesis path a reply
   uses (POST /api/say, which resolves the cast/tone from the settings this
   card just wrote), and plays the returned mp3. A failure shows the
   server's own `class` verbatim — never a cheerful substitute. */
async function convPreview() {
  const audio = document.getElementById("convAudio");
  const langSel = document.getElementById("convVoiceLang");
  const want = langSel ? String(langSel.value || "auto") : "auto";
  const lang = want === "auto"
    ? (String((settings && settings.language) || "en") === "zh" ? "zh" : "en")
    : want;
  convNote("ok", "…");
  try {
    const res = await fetch("/api/say", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ text: t("conv.sample",
        "This is how I sound. I can answer out loud when you ask me to."),
        lang }),
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({}));
      convNote("err", String(body.class || body.error
        || ("synthesis failed (" + res.status + ")")).slice(0, 160));
      return;
    }
    const blob = await res.blob();
    if (!audio || !blob.size) {
      convNote("err", "empty audio");
      return;
    }
    audio.src = URL.createObjectURL(blob);
    audio.hidden = false;
    try { await audio.play(); } catch (e) { /* autoplay policy: the player stays */ }
    convNote("ok", t("conv.played", "preview played ✓"));
    beep(880, 0.06);
  } catch (e) {
    convNote("err", String(e).slice(0, 120));
  }
}

/* REFRESH re-probes the engine's voice list (the only part of the cast that
   touches the network) and repaints the honest badge. */
async function convProbe() {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { convNote("err", t("save.needToken", "token required")); return; }
  convNote("ok", "…");
  try {
    const res = await fetch("/api/voice/probe", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: "{}",
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { convNote("err", badTokenText()); return; }
    if (!res.ok) {
      convNote("err", String(body.error || "probe failed").slice(0, 160));
      return;
    }
    await loadVoiceInfo();
    convNote("ok", t("conv.probed", "voice list refreshed ✓"));
  } catch (e) {
    convNote("err", String(e).slice(0, 120));
  }
}

/* ============================= Car P-A2: PROACTIVE card =================
   The one observation budget (docs/design/proactive_service_design.md §3.7).
   The form writes `mycore.proactive` on `change` (the server owns every
   bound, its 400 detail renders verbatim in #proMsg); the read-only counters
   and the tag board come from GET /api/proactive, i.e. the SAME module the
   gate uses — never a second computation of the cap. */
let proData = null;       // GET /api/proactive payload (null = never loaded)

function proNote(kind, text) {
  const el = document.getElementById("proMsg");
  if (!el) return;
  el.className = kind === "err" ? "save-state err" : "save-state";
  el.textContent = String(text || "");
}

function proPrefill() {
  const mc = (settings && settings.mycore && typeof settings.mycore === "object")
    ? settings.mycore : {};
  const pa = (mc.proactive && typeof mc.proactive === "object")
    ? mc.proactive : {};
  const tog = document.getElementById("proEnabled");
  if (tog) tog.setAttribute("aria-pressed",
                            pa.enabled === true ? "true" : "false");
  convSetNumber("proDailyCap", pa.daily_cap, 12);
  convSetNumber("proMinInterval", pa.min_interval_s, 0);
  convSetSelect("proMode", pa.mode || "digest");
  convSetSelect("proChannel", pa.channel || "tg");
  const q = document.getElementById("proQuietHours");
  if (q && document.activeElement !== q) {
    q.value = pa.quiet_hours == null ? "" : String(pa.quiet_hours);
  }
}

async function proWrite() {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { proNote("err", t("save.needToken", "token required")); return; }
  const val = id => {
    const el = document.getElementById(id);
    return el ? String(el.value || "").trim() : "";
  };
  const num = (id, fallback) => {
    const raw = val(id);
    if (raw === "") return fallback;
    const n = Number(raw);
    return Number.isFinite(n) ? n : raw;   // a non-number travels: 400
  };
  const tog = document.getElementById("proEnabled");
  // Car P-A2: a settings partition is written WHOLE — mycore.proactive.parse
  // config starts from the shipped defaults and applies only the keys it is
  // sent, so a block that omits `tags`/`mute_tags` would silently EMPTY the
  // tag board (owner intent, not a default). The stored block is therefore
  // the base and the card overrides exactly the fields it owns; an unknown
  // key the server refuses stays a refusal, never a silent drop.
  const cur = (settings && settings.mycore
    && settings.mycore.proactive
    && typeof settings.mycore.proactive === "object")
    ? settings.mycore.proactive : {};
  const block = Object.assign({}, cur, {
    enabled: !!(tog && tog.getAttribute("aria-pressed") === "true"),
    quiet_hours: val("proQuietHours"),
    daily_cap: num("proDailyCap", 12),
    min_interval_s: num("proMinInterval", 0),
    mode: val("proMode"),
    channel: val("proChannel")
  });
  proNote("ok", "…");
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ mycore: { proactive: block } }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) { proNote("err", badTokenText()); return; }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      proNote("err", details.length ? details.join("; ")
        : (body.error || "error"));
      return;
    }
    if (body.settings && typeof body.settings === "object") {
      settings.mycore = Object.assign({}, settings.mycore || {},
        body.settings.mycore || {});
      proPrefill();
    }
    await refreshProactive();
    proNote("ok", t("save.ok", "saved ✓"));
    beep(880, 0.06);
  } catch (e) {
    proNote("err", String(e).slice(0, 120));
  }
}

/* MUTE / UNMUTE one tag. The server owns the two lists (dedup + order) and
   answers with the latest muted set, so the board is repainted from the
   WRITE, never from a local guess. */
async function proTagAction(tag, action) {
  const slug = String(tag || "").trim();
  if (!slug) return;
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { proNote("err", t("save.needToken", "token required")); return; }
  proNote("ok", "…");
  try {
    const res = await fetch("/api/proactive", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action, tag: slug }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { proNote("err", badTokenText()); return; }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      proNote("err", details.length ? details.join("; ")
        : (body.error || "error"));
      return;
    }
    await refreshProactive();
    proNote("ok", t("pro.savedTag", "tag list updated ✓"));
    beep(880, 0.06);
  } catch (e) {
    proNote("err", String(e).slice(0, 120));
  }
}

function renderProactiveBoard() {
  const box = document.getElementById("proTagBoard");
  if (!box) return;
  const cfg = (proData && proData.config && typeof proData.config === "object")
    ? proData.config : {};
  const allowed = Array.isArray(cfg.tags) ? cfg.tags.map(String) : [];
  const muted = Array.isArray(cfg.mute_tags) ? cfg.mute_tags.map(String) : [];
  const rows = [];
  allowed.forEach(t => rows.push({ tag: t, muted: false }));
  muted.forEach(t => {
    const hit = rows.find(r => r.tag === t);
    if (hit) hit.muted = true;
    else rows.push({ tag: t, muted: true });
  });
  if (!rows.length) {
    box.textContent = "";
    const empty = document.createElement("div");
    empty.className = "stat-note";
    empty.textContent = t("pro.noTags",
      "no interest tag yet — add one below to keep it out of the push");
    box.appendChild(empty);
    return;
  }
  box.textContent = "";
  rows.forEach(row => {
    const line = document.createElement("div");
    line.className = "ctl-row";
    const label = document.createElement("span");
    label.className = "sniff-ro";
    label.textContent = row.tag;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "btn";
    btn.dataset.proTag = row.tag;
    btn.dataset.proAction = row.muted ? "more" : "mute";
    btn.setAttribute("aria-pressed", row.muted ? "true" : "false");
    btn.setAttribute("aria-label",
      (row.muted ? t("pro.unmute", "UNMUTE") : t("pro.mute", "MUTE"))
      + " " + row.tag);
    btn.textContent = row.muted ? t("pro.unmute", "UNMUTE")
                               : t("pro.mute", "MUTE");
    line.appendChild(label);
    line.appendChild(btn);
    box.appendChild(line);
  });
}

function renderProactive() {
  const d = proData;
  if (!d || typeof d !== "object") return;
  const budget = (d.budget && typeof d.budget === "object") ? d.budget : null;
  // No budget block = the read model could not be computed. Dash, never 0/0:
  // a zero the gate does not enforce would read as "the dog is out of budget".
  if (!budget || budget.cap === undefined) {
    ["proBudget", "proBudgetToday", "proStreak", "proNext",
     "proCheckin"].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.textContent = "–";
    });
    return;
  }
  const used = Number(budget.used) || 0;
  const cap = Number(budget.cap) || 0;
  const badge = document.getElementById("proBudget");
  if (badge) badge.textContent = used + "/" + cap;
  const today = document.getElementById("proBudgetToday");
  if (today) {
    today.textContent = t("pro.todayVal", "{used} of {cap} used · {day}")
      .replace("{used}", String(used)).replace("{cap}", String(cap))
      .replace("{day}", String(budget.day || "–"));
  }
  const streak = document.getElementById("proStreak");
  if (streak) {
    streak.textContent = t("pro.streakVal",
      "{n} unacknowledged · effective cap {cap}")
      .replace("{n}", String(Number(budget.streak) || 0))
      .replace("{cap}", String(cap));
  }
  const ci = (d.checkin && typeof d.checkin === "object") ? d.checkin : {};
  const ciEl = document.getElementById("proCheckin");
  if (ciEl) {
    const outcome = String(ci.outcome || "");
    if (!outcome) ciEl.textContent = t("pro.checkinNever", "not run yet");
    else if (outcome === "sent") ciEl.textContent = t("pro.checkinSent",
      "spoke today");
    else if (outcome === "nothing") ciEl.textContent = t("pro.checkinNothing",
      "nothing worth saying");
    else ciEl.textContent = t("pro.checkinHeld", "held ({reason})")
      .replace("{reason}", String(ci.reason || "–"));
  }
  const next = document.getElementById("proNext");
  if (next) {
    const s = budget.next_eligible_s;
    if (budget.quiet) next.textContent = t("pro.nextQuiet", "quiet window");
    else if (s === 0) next.textContent = t("pro.nextNow", "open now");
    else if (typeof s === "number" && s > 0) {
      next.textContent = t("pro.nextIn", "in {m}m")
        .replace("{m}", String(Math.max(1, Math.round(s / 60))));
    } else next.textContent = t("pro.nextNone",
      "no slot left in this window");
  }
  renderProactiveBoard();
}

async function refreshProactive() {
  try {
    const res = await fetch("/api/proactive");
    const d = res.ok ? await res.json() : null;
    if (!d || typeof d !== "object") return false;
    proData = d;
  } catch (e) {
    return false;            // keep the last render
  }
  renderProactive();
  return true;
}

/* ================================= HABITS card (car N-B) ==================
   The local action counter behind the adaptive menu (design
   docs/design/adaptive_menu_design.md 2.3/2.7). Two halves, deliberately
   split exactly like the PROACTIVE card:

     READ   `top (7d)` + the counted-id badge come from GET /api/menu, which
            is the SAME module the dispatcher counts through, so the card can
            never print a habit the file does not hold;
     WRITE  the three switches and the three bounds go through the ONE
            settings route (`mycore.menu`), the whole block at a time, so a
            sibling field can never be dropped by a partial patch.

   CLEAR HISTORY is the only destructive verb: POST /api/menu {action:clear},
   Bearer-gated, and it deletes the counter file (design N12). The card then
   repaints from the read model — never from a local guess. Nothing here can
   display what the owner said: the payload has ids and counts only. */
let habData = null;          // GET /api/menu payload (null = never loaded)

function habNote(kind, text) {
  const el = document.getElementById("habMsg");
  if (!el) return;
  el.className = kind === "err" ? "save-state err" : "save-state";
  el.textContent = String(text || "");
}

function habSetToggle(id, on) {
  const el = document.getElementById(id);
  if (el) el.setAttribute("aria-pressed", on === true ? "true" : "false");
}

/* Prefill from the STORED block (settings), never from the read model: the
   read model's `config` is the same object after a round trip, but the form
   must keep what the owner typed while a write is in flight. */
function habPrefill() {
  const mc = (settings && settings.mycore && typeof settings.mycore === "object")
    ? settings.mycore : {};
  const cfg = (mc.menu && typeof mc.menu === "object") ? mc.menu : {};
  habSetToggle("habRecord", cfg.record !== false);
  habSetToggle("habAutoAdd", cfg.auto_add === true);
  habSetToggle("habAutoRank", cfg.auto_rank !== false);
  convSetNumber("habThreshold", cfg.threshold, 5);
  convSetNumber("habMax", cfg.max_shortcuts, 6);
  convSetNumber("habIdle", cfg.idle_days, 30);
}

async function habWrite() {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { habNote("err", t("save.needToken", "token required")); return; }
  const val = id => {
    const el = document.getElementById(id);
    return el ? String(el.value || "").trim() : "";
  };
  const num = (id, fallback) => {
    const raw = val(id);
    if (raw === "") return fallback;
    const n = Number(raw);
    return Number.isFinite(n) ? n : raw;   // a non-number travels: 400
  };
  const pressed = id => {
    const el = document.getElementById(id);
    return !!(el && el.getAttribute("aria-pressed") === "true");
  };
  // A settings partition is written WHOLE (mycore.menu.parse_config starts
  // from the shipped defaults), so the stored block is the base and this
  // card overrides exactly the six fields it owns.
  const cur = (settings && settings.mycore && settings.mycore.menu
    && typeof settings.mycore.menu === "object") ? settings.mycore.menu : {};
  const block = Object.assign({}, cur, {
    record: pressed("habRecord"),
    auto_add: pressed("habAutoAdd"),
    auto_rank: pressed("habAutoRank"),
    threshold: num("habThreshold", 5),
    max_shortcuts: num("habMax", 6),
    idle_days: num("habIdle", 30)
  });
  habNote("ok", "…");
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ mycore: { menu: block } }),
    });
    let body = {};
    try { body = await res.json(); } catch (e) { body = {}; }
    if (res.status === 401) { habNote("err", badTokenText()); return; }
    if (!res.ok) {
      const details = Array.isArray(body.details) ? body.details : [];
      habNote("err", details.length ? details.join("; ")
        : (body.error || "error"));
      return;
    }
    if (body.settings && typeof body.settings === "object") {
      settings.mycore = Object.assign({}, settings.mycore || {},
        body.settings.mycore || {});
      habPrefill();
    }
    await refreshMenu();
    await refreshTokenecon();
    habNote("ok", t("save.ok", "saved ✓"));
    beep(880, 0.06);
  } catch (e) {
    habNote("err", String(e).slice(0, 120));
  }
}

/* The `top (7d)` list: ids and counts, in the module's own ranking (count
   descending, ties by the most recent use). An empty history says so in the
   pack's own words rather than rendering a blank box. */
function renderHabits() {
  const d = habData;
  if (!d || typeof d !== "object") return;
  const badge = document.getElementById("habCount");
  if (badge) {
    const n = Number(d.counted);
    badge.textContent = Number.isFinite(n) ? String(n) : "–";
  }
  const box = document.getElementById("habTop");
  if (!box) return;
  box.textContent = "";
  const rows = Array.isArray(d.top) ? d.top : [];
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "stat-note";
    empty.textContent = t("habits.topEmpty", "nothing counted yet");
    box.appendChild(empty);
  } else {
    rows.forEach(row => {
      if (!row || typeof row !== "object") return;
      const line = document.createElement("div");
      line.className = "ctl-row";
      line.setAttribute("data-hab-top", String(row.action || ""));
      const label = document.createElement("span");
      label.className = "sniff-ro";
      label.textContent = String(row.action || "");
      const count = document.createElement("span");
      count.className = "chat-badge";
      count.textContent = String(Number(row.n) || 0);
      line.appendChild(label);
      line.appendChild(count);
      box.appendChild(line);
    });
  }
  const note = document.getElementById("habShort");
  if (note) {
    const n = Array.isArray(d.shortcuts) ? d.shortcuts.length : 0;
    note.textContent = n
      ? t("habits.shortcutsN", "{n} shortcut(s) derived")
        .replace("{n}", String(n))
      : t("habits.shortcutsNone", "no shortcut yet");
  }
  renderHabShortcuts(d);
  renderHabPropose(d);
  renderHabPreview(d);
}

/* Car N-C: the derived shortcuts, one row each — `Image ×12 [DELETE]`.
   Every row is a button-ized name that RUNS nothing here (the bot owns the
   running); DELETE is the only verb and it posts, then repaints from the
   answer's own read model. Templates are a closed set, so a payload that
   names anything else is simply not rendered. */
function renderHabShortcuts(d) {
  const box = document.getElementById("habShortcuts");
  if (!box) return;
  box.textContent = "";
  const rows = Array.isArray(d.shortcuts) ? d.shortcuts : [];
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "stat-note";
    empty.textContent = t("habits.shortcutsEmpty", "none yet");
    box.appendChild(empty);
    return;
  }
  rows.forEach(row => {
    if (!row || typeof row !== "object") return;
    const tpl = String(row.template || "");
    if (!tpl) return;
    /* The closed vocabulary is enforced on BOTH sides: a template with no
       pack label does not exist for this build, so it is not rendered. */
    const name = tHas("menu.btn." + tpl) ? t("menu.btn." + tpl) : "";
    if (!name) return;
    const line = document.createElement("div");
    line.className = "ctl-row";
    line.setAttribute("data-hab-short", tpl);
    const label = document.createElement("span");
    label.className = "sniff-ro";
    label.textContent = name;
    const count = document.createElement("span");
    count.className = "chat-badge";
    count.textContent = "\u00d7" + String(Number(row.n) || 0);
    const del = document.createElement("button");
    del.className = "btn";
    del.type = "button";
    del.setAttribute("data-hab-del", tpl);
    del.setAttribute("aria-label",
      t("habits.delete", "DELETE") + " " + label.textContent);
    del.textContent = t("habits.delete", "DELETE");
    line.appendChild(label);
    line.appendChild(count);
    line.appendChild(del);
    box.appendChild(line);
  });
}

/* The propose line exists only while the acting switch is OFF (design 2.5:
   propose-don't-act). With it on, the shortcuts are real and the line would
   be noise. */
function renderHabPropose(d) {
  const el = document.getElementById("habPropose");
  if (!el) return;
  const cfg = (d && typeof d.config === "object" && d.config) || {};
  const props = Array.isArray(d.proposals) ? d.proposals : [];
  if (cfg.auto_add === true || !props.length) {
    el.textContent = "";
    el.removeAttribute("data-hab-propose");
    return;
  }
  const top = props[0] || {};
  const name = tHas("menu.btn." + String(top.template || ""))
    ? t("menu.btn." + String(top.template || "")) : "";
  if (!name) {
    el.textContent = "";
    el.removeAttribute("data-hab-propose");
    return;
  }
  el.setAttribute("data-hab-propose", String(top.template || ""));
  el.textContent = t("habits.propose",
    "You reach for {name} a lot ({n} in 7 days) — add it as a shortcut?")
    .replace("{name}", name).replace("{n}", String(Number(top.n) || 0))
    + " \u00b7 " + t("habits.proposeHint",
                     "turn on `auto shortcuts` and the dog adds it by itself");
}

/* PREVIEW MENU: the inline FREQUENT page, drawn read-only from the read
   model — pack keys only, no callback_data, nothing tappable. It is a
   picture of what the bot would send, which is why it cannot drift: both
   sides read `menu.btn.<template>`. */
function renderHabPreview(d) {
  const box = document.getElementById("habPreviewBox");
  if (!box || box.hidden) return;
  box.textContent = "";
  const prev = (d && typeof d.preview === "object" && d.preview) || {};
  const rows = Array.isArray(prev.rows) ? prev.rows : [];
  const title = document.createElement("div");
  title.className = "stat-note";
  title.textContent = t("habits.previewTitle",
                        "Inline menu preview (read-only)");
  box.appendChild(title);
  const page = document.createElement("div");
  page.className = "stat-note";
  page.setAttribute("data-hab-preview-title", String(prev.title_key || ""));
  page.textContent = tHas(String(prev.title_key || ""))
    ? t(String(prev.title_key)) : "";
  box.appendChild(page);
  if (!rows.length) {
    const empty = document.createElement("div");
    empty.className = "stat-note";
    empty.textContent = t("habits.previewEmpty", "nothing to preview yet");
    box.appendChild(empty);
    return;
  }
  rows.forEach(row => {
    const key = String((row || {}).text_key || "");
    if (!key) return;
    const text = tHas(key) ? t(key) : "";
    if (!text) return;
    const line = document.createElement("div");
    line.className = "ctl-row";
    line.setAttribute("data-hab-preview-row", String(row.template || ""));
    const chip = document.createElement("span");
    chip.className = "sniff-ro";
    chip.textContent = text;
    line.appendChild(chip);
    box.appendChild(line);
  });
  const back = document.createElement("div");
  back.className = "stat-note";
  back.textContent = tHas(String(prev.back_key || ""))
    ? t(String(prev.back_key)) : "";
  box.appendChild(back);
}

async function habDelete(template) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { habNote("err", t("save.needToken", "token required")); return; }
  habNote("ok", "\u2026");
  try {
    const res = await fetch("/api/menu", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "delete", shortcut: template }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { habNote("err", badTokenText()); return; }
    if (!res.ok) {
      habNote("err", String(body.error || "error").slice(0, 120));
      return;
    }
    await refreshMenu();
    await refreshTokenecon();
    habNote("ok", t("habits.deleted", "shortcut removed") + " \u00b7 "
      + t("habits.suppressed", "held back until you reach for it twice as often"));
    beep(660, 0.06);
  } catch (e) {
    habNote("err", String(e).slice(0, 120));
  }
}

function habPreviewToggle() {
  const box = document.getElementById("habPreviewBox");
  const btn = document.getElementById("habPreview");
  if (!box) return;
  box.hidden = !box.hidden;
  if (btn) btn.setAttribute("aria-expanded", box.hidden ? "false" : "true");
  if (!box.hidden) renderHabPreview(habData || {});
}

/* Car A-5 (token economy): the SAVINGS board. Counters come from the same
   process that answered (GET /api/capabilities.economy) — kind names and
   counts only, never a question and never a reply. An unreadable block keeps
   the dash instead of inventing a saving. */
async function refreshTokenecon() {
  let d = null;
  try {
    const res = await fetch("/api/capabilities");
    d = res.ok ? await res.json() : null;
  } catch (e) {
    return false;            // keep the last paint
  }
  const eco = (d && typeof d === "object" && d.economy
    && typeof d.economy === "object") ? d.economy : null;
  const answers = document.getElementById("teAnswers");
  const calls = document.getElementById("teCalls");
  const kinds = document.getElementById("teKinds");
  if (!eco) {
    [answers, calls, kinds].forEach(el => { if (el) el.textContent = "–"; });
    return false;
  }
  const stats = (eco.stats && typeof eco.stats === "object") ? eco.stats : {};
  const n = v => Number(v) || 0;
  if (answers) answers.textContent = String(n(stats.answers));
  if (calls) calls.textContent = String(n(stats.saved_calls));
  if (kinds) {
    const byKind = (stats.by_kind && typeof stats.by_kind === "object")
      ? stats.by_kind : {};
    const rows = Object.entries(byKind).filter(([, v]) => n(v) > 0)
      .map(([k, v]) => `${k} ${n(v)}`);
    kinds.textContent = rows.length ? rows.join(" · ")
      : t("te.none", "nothing answered yet");
  }
  return true;
}

async function refreshMenu() {
  try {
    const res = await fetch("/api/menu");
    const d = res.ok ? await res.json() : null;
    if (!d || typeof d !== "object") return false;
    habData = d;
  } catch (e) {
    return false;            // keep the last render
  }
  renderHabits();
  return true;
}

/* CLEAR HISTORY: the one destructive verb on the card. Bearer-gated, and
   the answer is the new (empty) truth — the board is repainted from the
   read model, never blanked locally-first. */
async function habClear() {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { habNote("err", t("save.needToken", "token required")); return; }
  habNote("ok", "…");
  try {
    const res = await fetch("/api/menu", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "clear" }),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { habNote("err", badTokenText()); return; }
    if (!res.ok) {
      habNote("err", String(body.error || "error").slice(0, 120));
      return;
    }
    await refreshMenu();
    await refreshTokenecon();
    habNote("ok", t("habits.cleared", "history deleted"));
    beep(660, 0.06);
  } catch (e) {
    habNote("err", String(e).slice(0, 120));
  }
}

/* ------------------------------------------- orchestration card (0.5.45) --
   READ-ONLY summary of what a mission can draw on (Lane I / design C):
   tools / enabled channels / web3 surface / credential slots / skills.
   Every value comes from an existing catalog fetch (refreshCaps /
   loadChanStatus / loadCreds) — NO second switchboard is built here; each
   row is a DEEP LINK to the control that already owns that setting.
   Shape discipline (actChip posture): a source whose payload shape does
   not match simply omits its row — never an invented value. */
function orchLink(kind, label, value) {
  return `<button type="button" class="ctl-row orch-row" data-orch="${escapeHtml(kind)}"` +
    ` title="${escapeHtml(t("orch.open", "open the control that owns this"))}">` +
    `<label>${escapeHtml(label)}</label>` +
    `<span class="stat-note orch-val">${escapeHtml(value)}</span></button>`;
}

function renderOrch() {
  const list = document.getElementById("orchList");
  if (!list) return;
  const c = (capsData && typeof capsData === "object") ? capsData : null;
  if (!c) {
    // before the first catalog fetch: no claim; after it failed: honest note
    list.innerHTML = capsSeen ? `<div class="stat-note">${escapeHtml(
      t("orch.unavail", "orchestration data unavailable"))}</div>` : "";
    return;
  }
  const rows = [];
  // tools: the live registry count (tools_off already applied server-side)
  if (Array.isArray(c.tools)) {
    rows.push(orchLink("tools", t("orch.tools", "available tools"),
      String(c.tools.length)));
  }
  // channels: enabled count from the capabilities block; the /api/channels
  // rows (when loaded) are the fallback source for the same number
  const capChan = (c.channels && typeof c.channels === "object") ? c.channels : null;
  let enabledN = null;
  if (capChan && Array.isArray(capChan.enabled)) enabledN = capChan.enabled.length;
  else if (Array.isArray(chanStatusRows) && chanStatusRows.length) {
    enabledN = chanStatusRows.filter(r => r && r.enabled).length;
  }
  if (enabledN !== null) {
    rows.push(orchLink("chan", t("orch.chan", "channels enabled"),
      String(enabledN)));
  }
  // web3 surface: read-only vs orderable-behind-the-approval-gate — from
  // the exchange block of the capability catalog (W2 truth)
  const ex = (c.exchange && typeof c.exchange === "object") ? c.exchange : null;
  if (ex && typeof ex.read_only === "boolean") {
    const orderable = Array.isArray(ex.orderable) ? ex.orderable.length : 0;
    const val = (orderable > 0)
      ? t("orch.w3Order", "orderable ({n}) · approval gate")
          .replace("{n}", String(orderable))
      : t("orch.w3ro", "read-only");
    rows.push(orchLink("web3", t("orch.web3", "web3 surface"), val));
  }
  // credential slots: set count over the writable catalog (33) — the
  // presence-only rows from GET /api/secrets (never a value)
  const cr = (credsData && Array.isArray(credsData.slots)) ? credsData : null;
  if (cr) {
    const writable = cr.slots.filter(s => s && s.writable !== false);
    const setN = writable.filter(s => s.set).length;
    rows.push(orchLink("slots", t("orch.slots", "credential slots set"),
      `${setN}/${writable.length}`));
  }
  // skills (car 5, 0.5.48): the remote catalog's per-skill availability —
  // available X / Y plus an expandable one-line-per-skill breakdown. The
  // payload comes from GET /api/skills/remote and is shape-checked; a
  // server without the computed fields (or a failed fetch) hides this block
  // and the honest capabilities count below keeps the row.
  const remote = remoteSkillRows();
  if (remote) {
    const total = remote.length;
    const avail = remote.filter(s => s.available).length;
    rows.push(orchLink("skills", t("orch.skills", "skills installed"),
      t("orch.skillsAvail", "available {a} of {n}")
        .replace("{a}", String(avail)).replace("{n}", String(total))));
    rows.push(orchSkillsDetail(remote));
  } else if (Array.isArray(c.skills)) {
    rows.push(orchLink("skills", t("orch.skills", "skills installed"),
      String(c.skills.length)));
  }
  list.innerHTML = rows.join("");
}

/* car 5 (0.5.48): GET /api/skills/remote — the availability projection.
   Shape discipline (actChip posture): every row must carry the seven catalog
   fields plus a boolean `available` and a string `missing[]`; anything else
   means the payload predates this car and the availability block simply does
   not render — never an invented number. */
let skillsRemoteData = null;

function remoteSkillRows() {
  const d = skillsRemoteData;
  if (!d || typeof d !== "object" || !Array.isArray(d.skills)) return null;
  const bad = d.skills.some(s => !s || typeof s !== "object"
    || typeof s.available !== "boolean" || !Array.isArray(s.missing)
    || s.missing.some(m => typeof m !== "string"));
  return bad ? null : d.skills;
}

async function loadSkillsRemote() {
  try {
    const tok = localStorage.getItem(TOKEN_KEY) || "";
    const res = await fetch("/api/skills/remote", {
      headers: { "Authorization": "Bearer " + tok } });
    if (!res.ok) throw new Error("http " + res.status);
    const d = await res.json();
    skillsRemoteData = (d && typeof d === "object" && Array.isArray(d.skills))
      ? d : null;
  } catch (e) {
    skillsRemoteData = null;        // fail-soft: the row falls back, honestly
  }
  renderOrch();
  renderSkillCatalog();         // car H: the catalog pane follows the ladder
}

/* the expandable breakdown under the skills row: one line per catalog skill
   ("name — available ✓" / "missing ✗"), with the missing requirement names
   on a small grey secondary line — troubleshooting material, never a label. */
function orchSkillsDetail(rows) {
  const lines = rows.map(s => {
    const name = String(s.name || s.slug || "");
    const state = s.available
      ? t("orch.skOk", "available ✓")
      : t("orch.skNo", "missing ✗");
    const miss = (s.available || !s.missing.length) ? "" :
      `<div class="stat-note orch-skill-miss">` +
      `${escapeHtml(t("orch.skMissing", "missing: {m}")
        .replace("{m}", s.missing.join(", ")))}</div>`;
    return `<div class="orch-skill" data-skill="${escapeHtml(String(s.slug || ""))}">` +
      `<div class="ctl-row"><label>${escapeHtml(name)}</label>` +
      `<span class="stat-note orch-skill-state">${escapeHtml(state)}</span></div>${miss}</div>`;
  }).join("");
  return `<details class="orch-skills" id="orchSkills">` +
    `<summary>${escapeHtml(
      t("orch.skillsDetail", "Skill availability (remote catalog)"))}</summary>` +
    lines + `</details>`;
}

/* deep link: existing navigation only (setView + actFocusEl, the actFix
   posture) — never a second switchboard. Unknown kinds are a no-op. */
function orchGo(kind) {
  const focusSettings = sel => {
    setView("settings", true);
    requestAnimationFrame(() => {
      const el = document.querySelector(sel);
      if (el) actFocusEl(el);
    });
  };
  if (kind === "tools") focusSettings("#toolsOffRow");
  else if (kind === "chan") focusSettings("#chanList");
  else if (kind === "slots") focusSettings("#credList");
  else if (kind === "web3") setView("exchange", true);
  else if (kind === "skills") setView("skills", true);
}

/* --------------------------------------------------------------- polling -- */
let statusTimer = null, usageTimer = null, missionTimer = null, controlTimer = null;
let proTimer = null;         // P-A2: the PROACTIVE card's own cadence
let habTimer = null;         // N-B: the HABITS board's own cadence
let fedTimer = null;         // car F (F3): the FRIENDS card's own cadence

async function refreshStatus() {
  try {
    statusData = await fetch("/api/status").then(r => r.json());
    renderStatus();
    renderWriteTarget();        // batch 4-5: keep the amber write target current
    document.getElementById("ts").textContent = statusData.time_utc || "";
    // stream lines rendered before status arrived still carry placeholders
    // (e.g. the boot event's {v}) — repaint them now that version is known
    refreshEventTexts();
    renderOvState();           // round C (P4): the sentence follows the data
    renderOvTech();            // round C (P4): so do the technical rows
  } catch (e) {
    document.getElementById("ts").textContent = t("tool.statusErr", "status error");
  }
}

async function refreshUsage() {
  try {
    usageData = await fetch("/api/usage").then(r => r.json());
    renderUsage();
  } catch (e) { /* keep last */ }
}

async function refreshEvents() {
  try {
    window.__events = await fetch("/api/events").then(r => r.json());
    renderEventsWindow();
  } catch (e) { /* keep last */ }
}

async function refreshVersion() {
  try {
    versionData = await fetch("/api/version").then(r => r.json());
    renderVersion();
  } catch (e) { /* keep last */ }
}

function scheduleRefresh() {
  const ms = Math.max(5, parseInt(settings.refresh_sec, 10) || 10) * 1000;
  clearInterval(statusTimer);
  statusTimer = setInterval(refreshStatus, ms);
  // mission board rides the SAME user-configured cadence as the status panel
  clearInterval(missionTimer);
  missionTimer = setInterval(refreshMission, ms);
  // car 7 (D11): the leash row (tail + guardrails) follows the same cadence
  clearInterval(controlTimer);
  controlTimer = setInterval(refreshControl, ms);
  // P-A2: the proactive budget rides the same cadence as the sense board it
  // belongs to (one local read; the counters change server-side)
  clearInterval(proTimer);
  proTimer = setInterval(() => {
    const view = document.querySelector(".view.is-active");
    if (view && view.dataset.view === "sniff") refreshProactive();
  }, ms);
  // N-B: the HABITS counters ride the same cadence (the dispatcher writes
  // the file server-side, so a poll is what keeps the board honest)
  habTimer = setInterval(() => {
    const view = document.querySelector(".view.is-active");
    if (view && view.dataset.view === "sniff") { refreshMenu(); refreshTokenecon(); }
  }, ms);
  // Car F (F3): the FRIENDS card's read model is loopback and cheap, but the
  // facts it carries (is the listener up, how many rows) move on a human
  // timescale — so it is polled ONLY while Settings is on screen, and never
  // faster than every 20s whatever the status cadence is.
  clearInterval(fedTimer);
  fedTimer = setInterval(() => {
    const view = document.querySelector(".view.is-active");
    if (view && view.dataset.view === "settings") refreshFederation();
  }, Math.max(20000, ms));
}

function tickClock() {
  document.getElementById("clock").textContent =
    new Date().toLocaleTimeString("en-GB");
  refreshTools();
  exTick();            // W2: plan expiry countdowns tick with the clock
}

function escapeHtml(s) {
  return String(s).replace(/[&<>"']/g, c =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

/* car 7 (D11): the leash gate's refusal body -> one localized line.
   The server sends {error: code, details: [en], params: {...}}; the packs
   carry gate.paused / gate.budgetUsd / gate.budgetTokens with {used}/{limit}
   slots, so the numbers stay exact while the sentence translates. Any other
   error keeps the server's verbatim detail (the standing contract). */
function gateDetail(body) {
  const code = body && body.error;
  const key = code === "paused" ? "gate.paused"
    : code === "budget_usd" ? "gate.budgetUsd"
    : code === "budget_tokens" ? "gate.budgetTokens"
    : code === "budget_chat" ? "gate.budgetChat" : "";
  const fallback = (body && body.details && body.details[0])
    || (body && body.error) || "error";
  if (!key) return fallback + "";
  const p = (body && typeof body.params === "object" && body.params) || {};
  let out = t(key, fallback);
  if (code === "budget_usd") {
    out = out.replace("{used}", Number(p.used || 0).toFixed(2))
             .replace("{limit}", Number(p.limit || 0).toFixed(2));
  } else if (code === "budget_tokens") {
    out = out.replace("{used}", Number(p.used || 0).toLocaleString("en-US"))
             .replace("{limit}", Number(p.limit || 0).toLocaleString("en-US"));
  } else if (code === "budget_chat") {
    const money = p.unit === "usd";
    const n = v => money ? Number(v || 0).toFixed(2)
                         : Number(v || 0).toLocaleString("en-US");
    out = out.replace("{used}", n(p.used)).replace("{limit}", n(p.limit))
             .replace("{unit}", money ? "USD" : "tokens");
  }
  return out;
}

/* localized "<panel>: <state>" advisory reason line (server sends raw ids) */
function reasonHtml(r) {
  const m = String(r).match(/^([a-z0-9_]+):\s*(.+)$/i);
  if (!m) return escapeHtml(r);
  return escapeHtml(t("panel." + m[1], m[1]) + ": " + t("state." + m[2], m[2]));
}
function reasonLi(r) { return `<li>&gt; ${reasonHtml(r)}</li>`; }

/* ------------------------------------------------------------ community -- */
/* Product GitHub Discussions panel (delta4): the SERVER reads the repo's
   discussions through GET /api/discussions (600s cache, one
   outbound fetch at a time), carrying the Access token when the console
   has one so the server's fresh-window throttle exempts it (E-car P2-5);
   this side only renders the payload:
     - available:false  -> one honest note with the server's category reason
                           mapped through comm.reason.* (never a URL, never a
                           token); the header link to GitHub stays usable;
     - available:true   -> cards with category / title / author / replies /
                           relative time, a category filter built FROM the
                           data, and an honest empty state when there is
                           nothing to show.
   Lazy: the first fetch happens when the view opens (setView), a manual
   REFRESH sends ?fresh=1 to bust the server cache. All copy is t(key, fb). */
let commData = null;   // /api/discussions payload (null = never loaded)
let commCat = "";      // active category filter ("" = all categories)
let commCats = null;   // composer categories payload (null = never loaded)
let commScope = "";    // car F: category slug currently SERVER-scoped into
                       // commData ("" = full list); the client-side filter
                       // below still applies on top of it
let commThread = null; // discussion number whose thread is open (null = none)
let commThreadData = null;  // {number, replies[]} for the open thread
let hallData = null;   // car F: ?category=task-hall payload (null = never loaded)

// The product repository's task board is a fixed pair (owner ask #18); the
// VIEW ALL button scopes by slug directly, the dropdown reaches it through
// the GraphQL category list once it is loaded.
const TASK_HALL_NAME = "Task Hall";
const TASK_HALL_SLUG = "task-hall";

function commReasonText(reason) {
  const word = /^[a-z_]+$/.test(String(reason || "")) ? reason : "unknown";
  return t("comm.reason." + word,
    t("comm.reason.unknown",
      "discussions could not be loaded right now"));
}

/* one shared header builder for the community READ faces: the server's
   fresh-window throttle exempts a valid Bearer (E-car P2-5), so the panel
   carries the Access token when it has one — otherwise a second thread
   open (or a reply that just busted the cache) inside the same window would
   come back as an honest `throttled` empty instead of the rows. No token =
   no header = the same anonymous contract as before. */
function commAuthHeaders() {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  return token ? { "Authorization": "Bearer " + token } : {};
}

/* one shared fetch for every POST face: Bearer token from the Access card,
   the server's {error, reason, detail} ladder mapped to honest copy. Never
   echoes the token — only the reason word reaches the status line. */
async function commPost(path, payload) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) return { ok: false, reason: "need_token" };
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (res.ok && body && body.ok !== false) return { ok: true, body };
    return { ok: false,
             reason: /^[a-z_]+$/.test(String(body.reason || ""))
               ? body.reason : "upstream_error",
             detail: String(body.detail || body.error || "") };
  } catch (e) {
    return { ok: false, reason: "network",
             detail: String(e && e.message ? e.message : e).slice(0, 120) };
  }
}

function commErrorText(res) {
  if (res.reason === "need_token") {
    return t("comm.needToken",
      "access token required — set it in Settings, Access");
  }
  if (res.reason === "busy" || res.reason === "rate_limited") {
    const s = (res.body && res.body.retry_s) || 0;
    const base = commReasonText(res.reason);
    return s ? base.replace("{s}", String(s)) : base;
  }
  if (res.detail && res.reason !== "no_token" && res.reason !== "no_scope") {
    return commReasonText(res.reason) + " (" + res.detail + ")";
  }
  return commReasonText(res.reason);
}

function commRelTime(iso) {
  const ts = Date.parse(iso || "");
  if (!Number.isFinite(ts)) return "";
  const s = (Date.now() - ts) / 1000;
  if (s < 60) return t("comm.justNow", "just now");
  if (s < 3600) return t("comm.agoM", "{n}m ago")
    .replace("{n}", String(Math.floor(s / 60)));
  if (s < 86400) return t("comm.agoH", "{n}h ago")
    .replace("{n}", String(Math.floor(s / 3600)));
  if (s < 86400 * 30) return t("comm.agoD", "{n}d ago")
    .replace("{n}", String(Math.floor(s / 86400)));
  return new Date(ts).toLocaleDateString();
}

async function refreshCommunity(fresh, slug) {
  const scope = slug !== undefined ? slug : commScope;
  const list = document.getElementById("commList");
  if (list && !commData) {
    list.innerHTML = `<div class="stat-note">${escapeHtml(
      t("comm.loading", "loading discussions\u2026"))}</div>`;
  }
  try {
    // car F: ?category=<slug> is filtered SERVER-side (GitHub ignores the
    // upstream param, the console filters locally) — one cache serves both
    // the full list and every category view.
    const qs = [];
    if (scope) qs.push("category=" + encodeURIComponent(scope));
    if (fresh) qs.push("fresh=1");
    const r = await fetch("/api/discussions" + (qs.length ? "?" + qs.join("&") : ""),
                          { headers: commAuthHeaders() });
    const d = r.ok ? await r.json() : null;
    commData = (d && typeof d.available === "boolean") ? d
      : { available: false, discussions: [], checked_at: "",
          reason: "unknown" };
  } catch (e) {
    commData = { available: false, discussions: [], checked_at: "",
                 reason: "unknown" };
  }
  commScope = scope;
  renderCommunity();
  // car F: the dropdown union (rows ∪ GraphQL categories) needs the
  // category list — fetched once per view session (server caches 600s).
  // Without the slot this answers no_token silently; the data-built list
  // below still works (owner ask #1: selectable categories at zero posts).
  if (!commCats) {
    commLoadCategories(false).then(() => {
      if (commData) { renderCommunity(); renderHall(); }
    });
  }
}

/* car F (owner ask #18): the task-hall board card — its own
   ?category=task-hall read, honest states only: unavailable -> the reason
   word, zero rows -> "category missing" (knowable only from the GraphQL
   list) vs "no tasks yet", populated -> count + newest title. */
async function refreshHall(fresh) {
  try {
    const r = await fetch("/api/discussions?category=" + TASK_HALL_SLUG +
                          (fresh ? "&fresh=1" : ""),
                          { headers: commAuthHeaders() });
    const d = await r.json().catch(() => null);
    hallData = (d && typeof d.available === "boolean") ? d
      : { available: false, discussions: [], checked_at: "",
          reason: "unknown" };
  } catch (e) {
    hallData = { available: false, discussions: [], checked_at: "",
                 reason: "network" };
  }
  renderHall();
}

function renderHall() {
  const card = document.getElementById("commHall");
  const badge = document.getElementById("hallBadge");
  const sum = document.getElementById("hallSummary");
  if (!card || !sum) return;
  if (!hallData) { card.hidden = true; return; }   // never a fake empty state
  card.hidden = false;
  if (!hallData.available) {
    if (badge) badge.textContent = "\u2013";
    sum.textContent = commReasonText(hallData.reason);
    return;
  }
  const rows = Array.isArray(hallData.discussions) ? hallData.discussions : [];
  if (badge) badge.textContent = String(rows.length);
  if (!rows.length) {
    // "category not created" is only provable from the GraphQL list (slot);
    // without it the honest statement is the empty board.
    const noCat = commCats && commCats.available
      && Array.isArray(commCats.categories)
      && !commCats.categories.some(c => String(c.slug || c.id) === TASK_HALL_SLUG);
    sum.textContent = noCat
      ? t("comm.hall.noCat", "the task-hall category has not been created yet")
      : t("comm.hall.empty", "no tasks yet — be the first");
    return;
  }
  // newest = highest discussion number (creation order, not fetch order)
  const latest = rows.reduce((a, b) =>
    (Number(b.number) || 0) > (Number(a.number) || 0) ? b : a);
  sum.textContent = t("comm.hall.count", "{n} posts")
      .replace("{n}", String(rows.length)) + " · " +
    t("comm.hall.latest", "latest: {t}")
      .replace("{t}", String(latest.title || ""));
}

/* car F: VIEW ALL — server-scope the list to the task board by slug (the
   card's payload is reused; zero extra upstream reads) and keep the filter
   selection in sync. */
async function commViewAll() {
  commCat = TASK_HALL_NAME;
  if (hallData && typeof hallData.available === "boolean") {
    commData = hallData;
    commScope = TASK_HALL_SLUG;
    renderCommunity();
  } else {
    await refreshCommunity(false, TASK_HALL_SLUG);
  }
}

function commSlugFor(name) {
  if (commCats && commCats.available && Array.isArray(commCats.categories)) {
    const hit = commCats.categories.find(c => String(c.name) === name);
    if (hit) return String(hit.slug || "");
  }
  return "";
}

function renderCommunity() {
  const list = document.getElementById("commList");
  const badge = document.getElementById("commBadge");
  const note = document.getElementById("commNote");
  const sel = document.getElementById("commCat");
  const checked = document.getElementById("commChecked");
  if (!list || !commData) return;            // not loaded yet: leave as-is

  if (!commData.available) {
    if (badge) badge.textContent = "\u2013";
    if (note) note.textContent = "";
    if (sel) { sel.innerHTML = ""; sel.disabled = true; }
    if (checked) checked.hidden = true;
    list.innerHTML = `<div class="gal-empty">${escapeHtml(
      commReasonText(commData.reason))}</div>`;
    return;
  }

  const rows = Array.isArray(commData.discussions) ? commData.discussions : [];
  if (badge) badge.textContent = String(rows.length);
  if (sel) sel.disabled = false;

  // category filter: built FROM the data (never seeded), plus the GraphQL
  // category list once it is loaded (car F: a category with zero posts is
  // still selectable and renders its honest empty state); selection survives
  // a refresh while it still exists, otherwise it resets to "all".
  const cats = [];
  rows.forEach(r => {
    const c = String(r.category || "");
    if (c && cats.indexOf(c) < 0) cats.push(c);
  });
  if (commCats && commCats.available && Array.isArray(commCats.categories)) {
    commCats.categories.forEach(c => {
      const n = String(c.name || "");
      if (n && cats.indexOf(n) < 0) cats.push(n);
    });
  }
  if (commCat && cats.indexOf(commCat) < 0) commCat = "";
  if (sel) {
    const want = [""].concat(cats);
    const have = Array.prototype.map.call(sel.options, o => o.value);
    if (want.join("\u0000") !== have.join("\u0000")) {
      sel.innerHTML = `<option value="">${escapeHtml(
        t("comm.all", "All categories"))}</option>` +
        cats.map(c => `<option value="${escapeHtml(c)}">${escapeHtml(c)}</option>`).join("");
    }
    sel.value = commCat;
  }

  const shown = commCat
    ? rows.filter(r => String(r.category || "") === commCat) : rows;
  if (!shown.length) {
    // 0.5.54: the empty state carries an IN-APP entry (the audit's top
    // community pain point) — the external link stays in the header.
    list.innerHTML = `<div class="gal-empty">${escapeHtml(commCat
      ? t("comm.noCat", "no discussion in this category yet")
      : t("comm.empty", "no discussions yet \u2014 start the first one"))}</div>` +
      (commCat ? "" : `<div class="comm-actions"><button class="btn primary" ` +
        `id="commStart" type="button">${escapeHtml(
          t("comm.start", "START A DISCUSSION"))}</button></div>`);
    const start = document.getElementById("commStart");
    if (start) start.addEventListener("click", () => commOpenComposer());
  } else {
    list.innerHTML = shown.map(r => {
      const title = String(r.title || "");
      const url = String(r.url || "");
      // link only to the canonical github.com form the server passed through
      const head = /^https:\/\/github\.com\//.test(url)
        ? `<a class="comm-title" href="${escapeHtml(url)}" target="_blank" ` +
          `rel="noopener">${escapeHtml(title)}</a>`
        : `<span class="comm-title">${escapeHtml(title)}</span>`;
      const n = Number(r.comments) || 0;
      const replies = n === 1
        ? t("comm.reply", "{n} reply").replace("{n}", "1")
        : t("comm.replies", "{n} replies").replace("{n}", String(n));
      const bits = [
        String(r.category || ""),
        t("comm.by", "by {a}").replace("{a}", String(r.author || "\u2014")),
        replies,
        commRelTime(r.updated_at),
      ].filter(Boolean);
      const num = Number(r.number);
      const canOpen = Number.isInteger(num) && num > 0;
      const openBtn = canOpen
        ? `<button class="btn comm-open" type="button" data-num="${num}">` +
          escapeHtml(Number(commThread) === num
            ? t("comm.hideThread", "HIDE THREAD")
            : t("comm.showThread", "REPLIES")) + `</button>`
        : "";
      const thread = (canOpen && Number(commThread) === num)
        ? commThreadHtml(num) : "";
      return `<div class="ctl-row comm-row"><div class="comm-main">` +
        head + `<div class="stat-note comm-meta">${escapeHtml(bits.join(" \u00b7 "))}</div>` +
        `<div class="comm-actions">${openBtn}</div>${thread}` +
        `</div></div>`;
    }).join("");
  }

  if (checked) {
    const when = commRelTime(commData.checked_at);
    checked.textContent = when
      ? t("comm.checked", "checked {t}").replace("{t}", when) : "";
    checked.hidden = !checked.textContent;
  }
}

/* ------------------------------------------------- in-app posting (0.5.54) --
   The composer and the per-thread reply box are the console's WRITE faces:
   both POST through the Bearer token the owner typed in Access, both map the
   server's reason words to pack copy, and both say exactly what is missing
   (no token / no Discussions scope) instead of showing a dead form. */
function commComposerEl() { return document.getElementById("commComposer"); }

function commSetPostMsg(text, isErr) {
  const el = document.getElementById("commPostMsg");
  if (!el) return;
  el.className = "save-state" + (isErr ? " err" : "");
  el.textContent = text || "";
}

async function commLoadCategories(force) {
  if (!force && commCats && commCats.available) return commCats;
  try {
    const r = await fetch("/api/discussions/categories" + (force ? "?fresh=1" : ""));
    const d = await r.json();
    commCats = (d && typeof d.available === "boolean") ? d
      : { available: false, categories: [], reason: "unknown" };
  } catch (e) {
    commCats = { available: false, categories: [], reason: "network" };
  }
  return commCats;
}

async function commOpenComposer(preselect) {
  const card = commComposerEl();
  if (!card) return;
  card.hidden = false;
  commSetPostMsg("", false);
  const hint = document.getElementById("commSetupHint");
  const sel = document.getElementById("commNewCat");
  if (sel) { sel.innerHTML = ""; sel.disabled = true; }
  if (hint) { hint.hidden = false;
    hint.textContent = t("comm.loadingCats", "loading categories\u2026"); }
  const payload = await commLoadCategories(true);
  if (!payload.available) {
    // no_token / no_scope are SETUP states: the copy names the fix, and the
    // composer stays visible (never a silent no-op button).
    if (hint) hint.textContent = payload.reason === "no_token"
      ? t("comm.hint.no_token",
          "posting needs the community GitHub token — set AIDOG_COMMUNITY_PAT " +
          "in Settings, Credentials, then try again")
      : commReasonText(payload.reason);
    if (sel) sel.disabled = true;
    return;
  }
  const cats = Array.isArray(payload.categories) ? payload.categories : [];
  const preFound = preselect
    && cats.some(c => String(c.slug || c.id) === preselect);
  if (sel) {
    sel.innerHTML = cats.map(c =>
      `<option value="${escapeHtml(c.slug || c.id)}">${escapeHtml(c.name || c.slug)}</option>`
    ).join("");
    sel.disabled = cats.length === 0;
    // car F: NEW TASK preselects the task board when the category exists;
    // a missing category is an honest hint, never a silent first-option.
    if (preFound) sel.value = String(preselect);
  }
  if (hint) {
    if (preselect && !preFound) {
      hint.hidden = false;
      hint.textContent = t("comm.hall.noCat",
        "the task-hall category has not been created yet");
    } else {
      hint.hidden = cats.length > 0;
      if (!cats.length) {
        hint.textContent = t("comm.hint.noCats",
          "no discussion categories available yet");
      }
    }
  }
}

function commCloseComposer() {
  const card = commComposerEl();
  if (card) card.hidden = true;
  commSetPostMsg("", false);
  const title = document.getElementById("commTitle");
  const body = document.getElementById("commBody");
  if (title) title.value = "";
  if (body) body.value = "";
}

async function commSubmitPost() {
  const title = (document.getElementById("commTitle") || {}).value || "";
  const body = (document.getElementById("commBody") || {}).value || "";
  const sel = document.getElementById("commNewCat");
  const category = sel ? sel.value : "";
  if (!title.trim() || !body.trim()) {
    commSetPostMsg(t("comm.needFields", "title and message are required"), true);
    return;
  }
  if (!category) {
    commSetPostMsg(t("comm.needCat", "pick a category first"), true);
    return;
  }
  commSetPostMsg(t("comm.posting", "posting\u2026"), false);
  const res = await commPost("/api/discussions/create",
    { title: title.trim(), body: body.trim(), category });
  if (!res.ok) {
    commSetPostMsg(commErrorText(res), true);
    if (res.reason === "no_token" || res.reason === "no_scope") {
      const hint = document.getElementById("commSetupHint");
      if (hint) { hint.hidden = false;
        hint.textContent = commErrorText(res); }
    }
    return;
  }
  commSetPostMsg(t("comm.posted", "posted \u2014 opening the discussion"), false);
  const url = res.body && /^https:\/\/github\.com\//.test(String(res.body.url || ""))
    ? String(res.body.url) : "";
  commCloseComposer();
  commCats = null;              // a fresh list on the next open
  await refreshCommunity(true); // the new row is in the server's fresh read
  refreshHall(false);           // car F: the card follows the fresh cache too
  if (url) window.open(url, "_blank", "noopener");
}

function commThreadHtml(num) {
  const rows = (commThreadData && Number(commThreadData.number) === Number(num)
    && Array.isArray(commThreadData.replies)) ? commThreadData.replies : null;
  let inner;
  if (!rows) {
    inner = `<div class="stat-note">${escapeHtml(
      t("comm.threadLoading", "loading replies\u2026"))}</div>`;
  } else if (!rows.length) {
    inner = `<div class="stat-note">${escapeHtml(
      t("comm.noReplies", "no replies yet \u2014 start the conversation"))}</div>`;
  } else {
    inner = rows.map(r => {
      const bits = [
        t("comm.by", "by {a}").replace("{a}", String(r.author || "\u2014")),
        commRelTime(r.created_at),
      ].filter(Boolean);
      return `<div class="comm-reply">${escapeHtml(String(r.body || ""))}` +
        `<div class="stat-note comm-meta">${escapeHtml(bits.join(" \u00b7 "))}</div></div>`;
    }).join("");
  }
  return `<div class="comm-thread" data-thread="${num}">${inner}` +
    `<div class="ctl-row"><textarea rows="3" maxlength="2000" ` +
    `id="commReplyBody${num}" data-i18n-ph="comm.replyPh" ` +
    `placeholder="write a reply (markdown)"></textarea></div>` +
    `<div class="comm-actions">` +
    `<button class="btn primary comm-send" type="button" data-num="${num}">` +
    escapeHtml(t("comm.sendReply", "REPLY")) + `</button>` +
    `<span class="save-state" id="commReplyMsg${num}" role="status"></span>` +
    `</div></div>`;
}

async function commOpenThread(num) {
  const box = document.getElementById("commReplyMsg" + num);
  commThreadData = null;
  try {
    const r = await fetch(`/api/discussions/replies?number=${num}&fresh=1`,
                          { headers: commAuthHeaders() });
    const d = await r.json();
    commThreadData = (d && d.available === true)
      ? { number: num, replies: Array.isArray(d.replies) ? d.replies : [] }
      : { number: num, replies: [], reason: d && d.reason };
    if (d && d.available === false && box) {
      box.className = "save-state err";
      box.textContent = commReasonText(d.reason);
    }
  } catch (e) {
    commThreadData = { number: num, replies: [], reason: "network" };
  }
  renderCommunity();
}

async function commSendReply(num) {
  const input = document.getElementById("commReplyBody" + num);
  const box = document.getElementById("commReplyMsg" + num);
  const body = input ? input.value : "";
  if (!box) return;
  if (!body.trim()) {
    box.className = "save-state err";
    box.textContent = t("comm.needBody", "write a reply first");
    return;
  }
  box.className = "save-state";
  box.textContent = t("comm.sending", "sending\u2026");
  const res = await commPost("/api/discussions/comment",
    { number: Number(num), body: body.trim() });
  if (!res.ok) {
    box.className = "save-state err";
    box.textContent = commErrorText(res);
    return;
  }
  if (input) input.value = "";
  await commOpenThread(num);   // the new comment is in the fresh read
  //  the thread re-render replaced the status node — re-query it and confirm
  //  AFTER the refresh, so "replied" survives instead of flashing away
  const fresh = document.getElementById("commReplyMsg" + num);
  if (fresh) {
    fresh.className = "save-state";
    fresh.textContent = t("comm.replied", "replied");
  }
}

/* wire the write faces once (they live in static markup, never re-created) */
(function wireCommunityWrites() {
  const on = (id, ev, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener(ev, fn);
  };
  on("commNew", "click", () => commOpenComposer());
  on("commCancel", "click", () => commCloseComposer());
  on("commPost", "click", () => commSubmitPost());
  // car F: the task-hall card's two buttons
  on("hallNew", "click", () => commOpenComposer(TASK_HALL_SLUG));
  on("hallView", "click", () => commViewAll());
  // delegate: REPLIES toggle, thread REPLY button — both ride the list
  const list = document.getElementById("commList");
  if (list) list.addEventListener("click", async e => {
    const open = e.target.closest(".comm-open");
    if (open) {
      const num = Number(open.dataset.num);
      if (Number(commThread) === num) {
        commThread = null; commThreadData = null; renderCommunity();
      } else {
        commThread = num; await commOpenThread(num);
      }
      return;
    }
    const send = e.target.closest(".comm-send");
    if (send) await commSendReply(Number(send.dataset.num));
  });
})();

/* ---------------------------------------------------------------- views -- */
/* All ten views live in the same document; the inactive ones are hidden with
   CSS, so every poller keeps writing into real DOM and ids stay stable.
   ?view=<name> deep-links the active view (default: overview). */
const VIEWS = ["overview", "chat", "skills", "pipeline", "exchange", "evolution",
               "stream", "community", "sniff", "help", "settings"];
const QS_VIEW = (params.get("view") || "").toLowerCase();
let currentView = VIEWS.includes(QS_VIEW) ? QS_VIEW : "overview";

/* ============================ Wave 6 delta2: X12/X13/X15/X16/X17 ==========
   Five parity faces, one lane:
     X17 gallery  — GET /api/artifacts lists generated images (Stream view),
                     each thumb opens the SAME single-image route
                     (/api/media/<name>); an empty dir says so honestly.
     X13 sessions — GET /api/sessions list/search/export in the CHAT view:
                     ?q= runs real FTS5 full-text search and the panel SAYS
                     which method ran (full-text vs the labelled substring
                     fallback), rows carry id/time/size/summary only, exports
                     download the server's own JSON/MD verbatim. Read-only.
     X12 prune    — the settings switch renders its state + the one-shot disk
                     advisory on the same panel (server owns every number).
     X15 effort   — settings round-trip lives in initSettingsPanels /
                     mycoreExtraPayload (opt-in, default = unchanged wire).
     X16 vision   — an attached image is resized client-side to <=1024px JPEG
                     and rides ONE chat turn; the server persists an honest
                     '[image]' marker and never base64 bytes.
   All copy is t(key, fallback): the 0.5.53 i18n completion lane added every
   pack entry (795 keys per pack), so both locales render translated text. */
let artData = null;      // X17 gallery payload (null = never loaded)
let sessData = null;     // X13 sessions payload (null = never loaded)
let sessQuery = "";      // the query the current session list was read with
let sessOffset = 0;      // the page start the current list was read at
const SESS_PAGE_SIZE = 20;   // rows per page (server slices the same order)
let pendingImage = null; // X16 {name, dataUrl} waiting for the next turn

function fmtBytes(n) {
  const v = Number(n) || 0;
  if (v < 1024) return v + " B";
  if (v < 1048576) return (v / 1024).toFixed(1) + " KB";
  return (v / 1048576).toFixed(1) + " MB";
}

/* ------------------------------------------------- X17 artifacts gallery -- */
async function refreshArtifacts() {
  try {
    const r = await fetch("/api/artifacts");
    const d = r.ok ? await r.json() : null;
    artData = (d && Array.isArray(d.images)) ? d : null;
  } catch (e) { artData = null; }
  renderArtifacts();
}

function renderArtifacts() {
  const box = document.getElementById("artList");
  const badge = document.getElementById("artBadge");
  if (!box) return;
  if (!artData) {                       // failed/absent read: honest, no fake
    box.innerHTML = `<div class="stat-note">${escapeHtml(
      t("art.unavailable", "artifacts unavailable"))}</div>`;
    if (badge) badge.textContent = "–";
    return;
  }
  const rows = artData.images || [];
  if (badge) badge.textContent = String(artData.count ?? rows.length);
  if (!rows.length) {
    box.innerHTML = `<div class="stat-note">${escapeHtml(
      t("art.empty", "no generated images yet — try IMAGE TRIAL in Chat"))}</div>`;
    return;
  }
  box.innerHTML = rows.map(im => {
    const url = "/api/media/" + encodeURIComponent(im.name);
    const when = im.when ? new Date(im.when * 1000).toLocaleString() : "";
    return `<div class="ctl-row art-row">` +
      `<a href="${url}" target="_blank" rel="noopener" ` +
      `title="${escapeHtml(t("art.open", "open full size"))}">` +
      `<img class="art-thumb" src="${url}" alt="${escapeHtml(im.name)}" ` +
      `loading="lazy"></a>` +
      `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
      `${escapeHtml(im.name)}</label>` +
      `<span class="stat-note" style="margin-top:0;">` +
      `${escapeHtml(when)} · ${fmtBytes(im.size)}</span></div>`;
  }).join("") + (artData.truncated
    ? `<div class="stat-note">${rows.length} of ${artData.count} shown ` +
      `(newest first)</div>` : "");
}

/* ----------------------------------------------------- fleet board -------- */
// Independent snapshots: sign-off records authorization, the ledger records
// terminal clone results. A plan id or state cannot establish execution.
let fleetData, fleetPlansData;   // undefined = loading, null = unavailable
let fleetRefresh = null;

async function readFleetSnapshot(url, key) {
  try {
    const res = await fetch(url, { cache: "no-store" });
    const doc = res.ok ? await res.json() : null;
    return doc && !doc.note && Array.isArray(doc[key]) ? doc : null;
  } catch (e) { return null; }
}

function refreshFleet() {
  if (fleetRefresh) return fleetRefresh;
  fleetRefresh = Promise.all([
    readFleetSnapshot("/api/fleet", "fleets").then(doc => {
      fleetData = doc;
      renderFleet();
    }),
    readFleetSnapshot("/api/fleet/plans", "plans").then(doc => {
      fleetPlansData = doc;
      renderFleetApprovals();
    }),
  ]).finally(() => { fleetRefresh = null; });
  return fleetRefresh;
}

function fleetNote(text) {
  return `<p class="stat-note">${escapeHtml(text)}</p>`;
}

function fleetText(value) {
  return typeof value === "string" && value ? escapeHtml(value)
    : escapeHtml(t("fleet.unknown", "Unknown"));
}

function fleetTime(ts) {
  if (typeof ts !== "number" || ts <= 0) return "";
  const date = new Date(ts * 1000);
  return Number.isFinite(date.getTime())
    ? `<time datetime="${date.toISOString()}">${escapeHtml(date.toLocaleString(document.documentElement.lang || "en"))}</time>` : "";
}

function fleetCloneCard(c) {
  const stop = c.stop;
  const terminalReasons = {
    aborted: t("fleet.stopAborted", "Aborted"),
    deadline: t("fleet.stopDeadline", "Deadline reached"),
    error: t("fleet.stopError", "Error"),
    model_error: t("fleet.stopModelError", "Model error"),
    max_iters: t("fleet.stopMaxIters", "Iteration limit reached"),
    interrupted: t("fleet.stopInterrupted", "Interrupted by restart"),
  };
  const status = stop === "final" ? t("fleet.done", "Completed")
    : typeof stop === "string" && stop && c.failed === true ? t("fleet.failed", "Failed")
    : t("fleet.unknown", "Unknown");
  const reason = typeof stop === "string" && Object.hasOwn(terminalReasons, stop) ? terminalReasons[stop] : "";
  const usage = c.usage_complete === true && Number.isInteger(c.in_tok) && c.in_tok >= 0
    && Number.isInteger(c.out_tok) && c.out_tok >= 0 ? `${c.in_tok} / ${c.out_tok}`
    : t("fleet.unknown", "Unknown");
  const digest = typeof c.task_digest === "string" && /^[a-f0-9]{12}$/i.test(c.task_digest)
    ? c.task_digest : null;
  return `<li class="fleet-task"><div class="fleet-task-head">` +
    `<strong>${escapeHtml(t("fleet.clone", "Clone"))} ${fleetText(c.clone)}</strong>` +
    `<span class="chip">${escapeHtml(status)}</span></div>` +
    (reason ? `<div class="stat-note">${escapeHtml(reason)}</div>` : "") +
    `<dl class="fleet-facts">` +
    `<dt>${escapeHtml(t("fleet.role", "Role"))}</dt><dd>${fleetText(c.role)}</dd>` +
    `<dt>${escapeHtml(t("fleet.band", "Complexity band"))}</dt><dd>${fleetText(c.band)}</dd>` +
    `<dt>${escapeHtml(t("fleet.digest", "Task digest"))}</dt><dd>${fleetText(digest)}</dd>` +
    `<dt>${escapeHtml(t("fleet.tokens", "Tokens (in / out)"))}</dt><dd>${escapeHtml(usage)}</dd></dl></li>`;
}

function renderFleet() {
  const box = document.getElementById("fleetList");
  const badge = document.getElementById("fleetBadge");
  if (!box) return;
  if (badge) badge.textContent = fleetData ? String(fleetData.fleets.length) : "–";
  if (!fleetData) {
    box.innerHTML = fleetNote(fleetData === null ? t("fleet.historyUnavailable", "Fleet ledger unavailable.")
      : t("fleet.loading", "Loading…"));
    return;
  }
  const fleets = fleetData.fleets;
  if (!fleets.length) {
    box.innerHTML = fleetNote(t("fleet.empty", "No clone runs recorded."));
    return;
  }
  const expanded = new Set(Array.from(box.querySelectorAll("details[open]"), el => el.dataset.fleetId));
  const firstPaint = !box.querySelector("details");
  box.innerHTML = fleets.map((f, i) => {
    if (!f || typeof f !== "object") return "";
    const clones = Array.isArray(f.clones) ? f.clones.filter(c => c && typeof c === "object") : [];
    const count = f.incomplete === true && Number.isInteger(f.expected_clones) && f.expected_clones > clones.length
      ? t("fleet.partial", "{n} of {total} clone runs recorded")
        .replace("{n}", clones.length).replace("{total}", f.expected_clones)
      : t("fleet.recorded", "Recorded clone runs: {n}").replace("{n}", clones.length);
    const id = typeof f.id === "string" ? f.id : "";
    const open = expanded.has(id) || (firstPaint && i === 0);
    return `<details class="fleet-group" data-fleet-id="${escapeHtml(id)}"${open ? " open" : ""}>` +
      `<summary><strong>${escapeHtml(t("fleet.ref", "Fleet"))} ${fleetText(id)}</strong> · ` +
      `${escapeHtml(count)} ${fleetTime(f.ts)}</summary>` +
      `<ul class="fleet-task-grid">${clones.map(fleetCloneCard).join("")}</ul></details>`;
  }).join("");
}

function renderFleetApprovals() {
  const box = document.getElementById("fleetApprovals");
  const go = document.getElementById("fleetGoApprovals");
  if (!box) return;
  const plans = fleetPlansData?.plans.filter(p => p && typeof p === "object");
  if (go) go.hidden = !plans?.some(p => p.status === "pending");
  if (!plans?.length) {
    const message = fleetPlansData === null ? t("fleet.approvalsUnavailable", "Approval records unavailable.")
      : plans ? t("fleet.approvalsEmpty", "No fleet approvals recorded.") : t("fleet.loading", "Loading…");
    box.innerHTML = fleetNote(message);
    return;
  }
  const states = {
    pending: t("fleet.awaitingApproval", "Awaiting approval"),
    approved: t("fplan.stApproved", "approved"),
    rejected: t("fplan.stRejected", "rejected"),
    consumed: t("fplan.stConsumed", "used"),
    cancelled: t("fplan.stCancelled", "cancelled"),
  };
  box.innerHTML = `<ul class="fleet-task-grid">${plans.map(p => {
    const status = typeof p.status === "string" && Object.hasOwn(states, p.status)
      ? states[p.status] : t("fleet.unknown", "Unknown");
    const count = Number.isInteger(p.clones) && p.clones >= 0 ? p.clones : t("fleet.unknown", "Unknown");
    return `<li class="fleet-task"><div class="fleet-task-head">` +
      `<strong>${escapeHtml(t("fleet.planRef", "Plan"))} ${fleetText(p.id)}</strong>` +
      `<span class="chip">${escapeHtml(status)}</span></div>` +
      `<p class="stat-note">${escapeHtml(t("fleet.requested", "Requested clones: {n}").replace("{n}", count))}</p>` +
      `${fleetTime(p.ts)}</li>`;
  }).join("")}</ul>`;
}

const fleetGoApprovals = document.getElementById("fleetGoApprovals");
if (fleetGoApprovals) fleetGoApprovals.addEventListener("click", () => {
  setView("settings", true);
  const card = document.getElementById("fleetPlanCard");
  if (card) {
    // The jump must land on a card the owner can SEE: the shipped Guided
    // default (2026-12-01) keeps this card out of the six-card set, so the
    // filter marks it is-filtered (display:none) and a deep link would flash
    // a highlight on an invisible element. Reveal the target for this visit
    // the way openBackupCard does for the Backup card — the next explicit
    // filter action re-applies the tier rule.
    card.classList.remove("is-filtered");
    card.scrollIntoView({ behavior: "smooth", block: "center" });
    card.classList.add("is-focus");
    setTimeout(() => card.classList.remove("is-focus"), 2400);
  }
});

/* ---------------------------------------------- memory browser (B-11) --- */
let memBrowseData = null;
async function refreshMemoryBrowse(q) {
  const box = document.getElementById("memBrowseList");
  if (box) box.innerHTML = `<div class="stat-note">${escapeHtml(
    t("memory.browseLoading", "loading…"))}</div>`;
  try {
    const url = "/api/memory" + (q ? "?q=" + encodeURIComponent(q) : "");
    const r = await fetch(url);
    const d = r.ok ? await r.json() : null;
    memBrowseData = (d && Array.isArray(d.slots)) ? d : null;
  } catch (e) { memBrowseData = null; }
  renderMemoryBrowse();
}

function renderMemoryBrowse() {
  const box = document.getElementById("memBrowseList");
  const badge = document.getElementById("memBrowseBadge");
  if (!box) return;
  if (!memBrowseData) {
    box.innerHTML = `<div class="stat-note">${escapeHtml(
      t("memory.browseUnavailable", "memory view unavailable"))}</div>`;
    if (badge) badge.textContent = "–";
    return;
  }
  const slots = memBrowseData.slots || [];
  let total = 0;
  const parts = [];
  for (const s of slots) {
    const entries = s.entries || [];
    total += entries.length;
    if (!s.available) {
      parts.push(`<div class="stat-note">${escapeHtml(
        t("memory.browseSlot", "slot") + " " + s.slot + ": " +
        (s.note || "unavailable"))}</div>`);
      continue;
    }
    if (!entries.length) {
      parts.push(`<div class="stat-note">${escapeHtml(
        t("memory.browseSlot", "slot") + " " + s.slot + ": " +
        t("memory.browseNone", "nothing recorded yet"))}</div>`);
      continue;
    }
    parts.push(`<div class="stat-note" style="margin-top:6px;">${escapeHtml(
      t("memory.browseSlot", "slot") + " " + s.slot)}</div>`);
    for (const e of entries) {
      parts.push(memBrowseEntryHtml(e, s.slot));
    }
  }
  if (badge) badge.textContent = String(memBrowseData.entries_total ?? total);
  box.innerHTML = parts.join("") || `<div class="stat-note">${escapeHtml(
    t("memory.browseEmpty", "nothing recorded yet"))}</div>`;
}

/* One browsable entry: the heading, its PROVENANCE (the admission channel
   in plain words + the opaque source id), its REVISION HISTORY (batch 4-3,
   hashes and times only — a forgotten entry's history never reaches this
   list at all), the OUT-OF-BAND marker (a current text no write point ever
   recorded — a direct file edit) and the per-entry FORGET action.
   The action is rendered only for a slot the forget API can address — the
   UI never invents an endpoint and never guesses a slot. */
function memBrowseEntryHtml(entry, groupSlot) {
  const rawTitle = String((entry && entry.title) || "");
  const title = rawTitle || t("memory.browseUntitled", "(untitled)");
  const slot = memForgetSlotFor(entry, groupSlot);
  const body = `<div class="stat-note mem-entry-text">${escapeHtml(
    entry.excerpt || "")}</div>`;
  const hist = memBrowseHistHtml(entry);
  const ext = memBrowseExtHtml(entry);
  // The action needs a REAL heading: the forget API addresses an entry by
  // its heading, so an entry without one (a whole file with no heading)
  // is shown honestly but cannot be addressed from here.
  const action = (slot && rawTitle)
    ? `<div class="ctl-actions mem-entry-actions">` +
      `<button class="btn mem-forget-btn" type="button" ` +
      `title="${escapeHtml(t("memory.forget.btnTitle",
        "Forget this entry — it is silenced, never deleted"))}" ` +
      `data-mem-slot="${escapeHtml(slot)}" ` +
      `data-mem-title="${escapeHtml(rawTitle)}">${escapeHtml(
        t("memory.forget.btn", "FORGET"))}</button>` +
      `<span class="stat-note mem-forget-hint">${escapeHtml(
        t("memory.forget.hint",
          "silences this source — nothing is deleted"))}</span></div>`
    : "";
  return `<details class="mem-entry"><summary>` +
    `<span class="mem-entry-title">${escapeHtml(title)}</span>` +
    `<span class="mem-entry-prov">${memForgetProvHtml(entry)}</span>` +
    `</summary><div class="mem-entry-body">${body}${hist}${ext}${action}</div></details>`;
}

/* The out-of-band marker (batch 4-3, gap 2): a version of this entry the
   product never recorded — the text now in the file arrived through a
   write no write point saw (a direct file edit). Rendered only while the
   API found one; the rows carry the same facts as a revision (when, which
   operation, opaque digest) and never any text — the text is already the
   excerpt above. Suppression is applied server-side before this list
   exists, so a forgotten version never reaches this block. */
function memBrowseExtHtml(entry) {
  const list = (entry && Array.isArray(entry.external)) ? entry.external : [];
  if (!list.length) return "";
  const rows = list.map(h => {
    const when = new Date(Number(h.ts) * 1000).toLocaleString();
    return `<div class="mem-hist-row">${escapeHtml(when)} · ${escapeHtml(
      String(h.op || "external"))} · <code>${escapeHtml(
      String(h.digest || "").slice(0, 12))}</code></div>`;
  }).join("");
  return `<details class="mem-entry-hist mem-entry-ext"><summary>${escapeHtml(
    t("memory.history.external", "written outside the product"))} (${list.length})</summary>` +
    `<div class="mem-hist-list">${rows}</div>` +
    `<div class="stat-note">${escapeHtml(
      t("memory.history.note",
        "hashes and times only — the text stays in the memory files"))}
    </div></details>`;
}

/* The revision history of one entry (batch 4-3): WHEN it changed, WHICH
   operation changed it and the OPAQUE digests of its versions — never the
   text (the API never sends it here), and never a forgotten entry's rows
   (the API filters them out before answering). Rendered only while the
   entry actually has recorded revisions. */
function memBrowseHistHtml(entry) {
  const n = Number((entry && entry.revisions) || 0);
  if (!(n > 0)) return "";
  const rows = (Array.isArray(entry.history) ? entry.history : []).map(h => {
    const when = new Date(Number(h.ts) * 1000).toLocaleString();
    return `<div class="mem-hist-row">${escapeHtml(when)} · ${escapeHtml(
      String(h.op || ""))} · <code>${escapeHtml(
      String(h.digest || "").slice(0, 12))}</code></div>`;
  }).join("");
  const shown = Array.isArray(entry.history) ? entry.history.length : 0;
  const note = (shown < n)
    ? `<div class="stat-note">${escapeHtml(
        t("memory.history.latest", "showing the latest {n} of {m}")
          .replace("{n}", String(shown)).replace("{m}", String(n)))}</div>`
    : "";
  return `<details class="mem-entry-hist"><summary>${escapeHtml(
    t("memory.history.label", "revision history"))} (${n})</summary>` +
    `<div class="mem-hist-list">${rows || escapeHtml(
      t("memory.history.empty", "no visible revisions"))}</div>${note}` +
    `<div class="stat-note">${escapeHtml(
      t("memory.history.note",
        "hashes and times only — the text stays in the memory files"))}
    </div></details>`;
}

const memBrowseBtnEl = document.getElementById("memBrowseBtn");
if (memBrowseBtnEl) memBrowseBtnEl.addEventListener("click", () => {
  const card = document.getElementById("memBrowseCard");
  if (card) card.hidden = !card.hidden;
  if (card && !card.hidden) refreshMemoryBrowse("");
});
const memSearchEl = document.getElementById("memSearch");
if (memSearchEl) memSearchEl.addEventListener("input", () => {
  refreshMemoryBrowse(memSearchEl.value.trim());
});

/* ----------------------------------- owner-facing forget control (UI) ---- *
   The console half of the tombstone ledger (mycore.memforget): a forget
   SILENCES one source, it never deletes text. The contract is the
   server's, not ours — this UI invents no endpoint and guesses no address:
     GET  /api/memory                    the memory read face; every entry
                                         carries its admission channel + id
     GET  /api/memory/forget/preview     READ-ONLY: what a forget WOULD do
     POST /api/memory/forget             Bearer-gated: records the tombstone
     GET  /api/profiling                 the owner-profile read face; every
                                         keyword carries its channel + id
     GET  /api/profiling/forget/preview  READ-ONLY: what a forget WOULD do
     POST /api/profiling/forget          Bearer-gated: records the tombstone
   ONE dialog and ONE preview gate serve both surfaces: the preview is
   fetched and shown BEFORE any write, the confirm button ships disabled
   and is enabled only once the server's preview painted, and the write
   only happens on an explicit confirm. Cancelling writes nothing. No
   credential is ever rendered: the token is read from localStorage at call
   time and stays inside the request header. */
const MEM_FORGET_SLOTS = ["memory", "user", "learned"];
const MEM_FORGET_SLOT_BY_CHANNEL = {
  "curated:memory": "memory",
  "curated:user": "user",
  "learned": "learned",
};

let memForgetState = null;    // the item the confirmation is about
let memForgetBusy = false;     // a write is in flight

/* Which surface the open confirmation is about. The memory entries forget
   by slot+title, the owner profile forgets by source id, a transcript
   MESSAGE forgets by its opaque source id. The KIND decides the endpoint,
   the payload and the copy — one gate, one honest path. */
function forgetKind(st) {
  if (st && st.kind === "profile") return "profile";
  if (st && st.kind === "session") return "session";
  return "memory";
}

/* The locale-pack prefix of the surface the confirmation is about. ONE
   gate, three packs — the copy never comes from the wrong surface. */
function forgetPack(st) {
  const kind = forgetKind(st);
  if (kind === "profile") return "prof.forget.";
  if (kind === "session") return "sess.forget.";
  return "memory.forget.";
}

/* The slot the forget API addresses. The channel is the authority (it is
   the store the entry lives in); the group slot is only the fallback. */
function memForgetSlotFor(entry, groupSlot) {
  const byChannel = MEM_FORGET_SLOT_BY_CHANNEL[
    String((entry && entry.channel) || "")];
  if (byChannel) return byChannel;
  const slot = String(groupSlot || "").toLowerCase();
  return MEM_FORGET_SLOTS.indexOf(slot) >= 0 ? slot : "";
}

/* The channel in plain words — never the raw id alone. */
function memForgetChannelText(channel) {
  const key = String(channel || "");
  if (key === "curated:memory") {
    return t("memory.forget.chanMemory", "Curated memory");
  }
  if (key === "curated:user") {
    return t("memory.forget.chanUser", "User profile");
  }
  if (key === "learned") {
    return t("memory.forget.chanLearned", "Learned memory");
  }
  return t("memory.forget.chanOther", "Curated file");
}

/* The owner profile's channel in plain words — never the raw id alone. */
function profForgetChannelText(channel) {
  const key = String(channel || "");
  if (key === "profile") {
    return t("prof.forget.chanProfile", "Owner profile");
  }
  return t("prof.forget.chanOther", "Derived item");
}

/* The transcript's channel in plain words — one MESSAGE of a session. */
function sessForgetChannelText(channel) {
  const key = String(channel || "");
  if (key === "session") {
    return t("sess.forget.chanSession", "Session transcript");
  }
  return t("sess.forget.chanOther", "Session message");
}

/* The opaque id, shortened for the eye. The full id stays in the title
   attribute — it identifies a source, it does not reveal one. */
function memForgetShortId(id) {
  const raw = String(id || "");
  if (!raw) return "";
  return raw.length > 12 ? raw.slice(0, 12) + "…" : raw;
}

function memForgetProvHtml(entry) {
  const chan = memForgetChannelText(entry && entry.channel);
  const id = String((entry && entry.source_id) || "");
  const short = memForgetShortId(id);
  if (!short) return escapeHtml(chan);
  return escapeHtml(chan) +
    " · <code class=\"mem-src-id\" title=\"" + escapeHtml(id) + "\">" +
    escapeHtml(short) + "</code>";
}

/* A keyword's provenance: the channel in plain words + the short opaque
   source id a forget would address. Same language as the memory view. */
function profForgetProvHtml(entry) {
  const chan = profForgetChannelText(entry && entry.channel);
  const id = String((entry && entry.source_id) || "");
  const short = memForgetShortId(id);
  if (!short) return escapeHtml(chan);
  return escapeHtml(chan) +
    " · <code class=\"mem-src-id\" title=\"" + escapeHtml(id) + "\">" +
    escapeHtml(short) + "</code>";
}

/* A keyword row's own FORGET action. It is rendered only when the server
   handed out an address (the opaque source id) — the UI never invents
   one, so a keyword without an id stays listed and inert. */
function profForgetActionHtml(row) {
  const srcId = String((row && row.source_id) || "");
  if (!srcId) return "";
  const token = String((row && row.token) || "");
  return `<span class="prof-forget-acts">` +
    `<button class="btn tiny prof-forget-btn" type="button" ` +
    `title="${escapeHtml(t("prof.forget.btnTitle",
      "Forget this item — it is silenced, never deleted"))}" ` +
    `data-prof-forget="${escapeHtml(srcId)}" ` +
    `data-prof-token="${escapeHtml(token)}">${escapeHtml(
      t("prof.forget.btn", "FORGET"))}</button>` +
    `<span class="stat-note prof-forget-hint">${escapeHtml(
      t("prof.forget.hint",
        "silences this item — nothing is deleted"))}</span></span>`;
}

/* The status line under a list — honest in both directions. */
function forgetStatus(elId, text, kind) {
  const el = document.getElementById(elId);
  if (!el) return;
  el.textContent = text || "";
  el.className = "stat-note mem-status" + (kind === "err" ? " is-err" : "");
}
function memForgetStatus(text, kind) {
  forgetStatus("memForgetStatus", text, kind);
}
function profForgetStatus(text, kind) {
  forgetStatus("profForgetStatus", text, kind);
}

/* The session panel's own status line (the element the OPEN and the EXPORT
   actions already use) — honest in both directions. */
function sessForgetStatus(text, kind) {
  const el = document.getElementById("sessMsg");
  if (!el) return;
  el.className = "save-state" + (kind === "err" ? " err" : "");
  el.textContent = text || "";
}

/* One affected-surface row: an on/off flag plus WHAT is affected. The
   pack decides the wording; the server decides the truth. */
function forgetAffectRow(pack, key, fallback, value) {
  return `<li class="mem-pv-item"><span class="mem-pv-flag ` +
    (value ? "is-on" : "is-off") + `">${escapeHtml(value
      ? t(pack + "yes", "affected")
      : t(pack + "no", "not affected"))}</span>` +
    `<span class="mem-pv-what">${escapeHtml(t(key, fallback))}</span></li>`;
}
function memForgetAffectRow(key, fallback, value) {
  return forgetAffectRow("memory.forget.", key, fallback, value);
}
function profForgetAffectRow(key, fallback, value) {
  return forgetAffectRow("prof.forget.", key, fallback, value);
}
function sessForgetAffectRow(key, fallback, value) {
  return forgetAffectRow("sess.forget.", key, fallback, value);
}

/* The memory half of the preview body: what a forget WOULD silence. */
function memForgetPreviewRows(st) {
  const rows = [];
  rows.push(`<div class="mem-pv-title">${escapeHtml(st.title || "")}</div>`);
  const p = st.preview;
  if (p) {
    const n = Number(p.entries);
    const counted = Number.isFinite(n) ? n : 0;
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      counted === 1
        ? t("memory.forget.entriesOne",
          "1 entry would be filtered out of what it remembers.")
        : t("memory.forget.entries",
          "{n} entries would be filtered out of what it remembers.")
          .replace("{n}", String(counted)))}</div>`);
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      t("memory.forget.source", "source"))}: ` +
      `${escapeHtml(memForgetChannelText(p.channel))} · ` +
      `<code class="mem-src-id">${escapeHtml(
        memForgetShortId(p.source_id))}</code></div>`);
    rows.push(`<div class="mem-pv-head">${escapeHtml(
      t("memory.forget.affects", "Affected surfaces"))}</div>`);
    const affects = p.affects || {};
    rows.push(`<ul class="mem-pv-list">` +
      memForgetAffectRow("memory.forget.affectInjection",
        "prompt injection — what it reads before answering",
        affects.injection) +
      memForgetAffectRow("memory.forget.affectView",
        "the memory view on this page", affects.memory_view) +
      memForgetAffectRow("memory.forget.affectProfile",
        "the owner profile coverage", affects.profile_coverage) +
      `</ul>`);
    rows.push(`<div class="mem-pv-head">${escapeHtml(
      t("memory.forget.limitsLabel", "What this does not do"))}</div>`);
    rows.push(`<div class="mem-pv-limits">${escapeHtml(
      t("memory.forget.limitsSummary",
        "Nothing is deleted — the original text stays in the file; the "
        + "ledger only silences it."))}</div>`);
    const limits = String(p.limits || "").trim();
    rows.push(`<div class="mem-pv-limits-detail">${escapeHtml(limits
      ? limits
      : t("memory.forget.limitsFallback",
        "The source is removed from active memory only; the original file "
        + "keeps the text."))}</div>`);
  } else if (!st.error) {
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      t("memory.forget.previewLoading",
        "reading what this would change…"))}</div>`);
  }
  return rows;
}

/* The owner-profile half of the preview body: how many derived items
   would be silenced and which surfaces that touches. */
function profForgetPreviewRows(st) {
  const rows = [];
  rows.push(`<div class="mem-pv-title">${escapeHtml(st.token || "")}</div>`);
  const p = st.preview;
  if (p) {
    const n = Number(p.items);
    const counted = Number.isFinite(n) ? n : 0;
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      counted === 1
        ? t("prof.forget.itemsOne", "1 item would be silenced.")
        : t("prof.forget.items", "{n} items would be silenced.")
          .replace("{n}", String(counted)))}</div>`);
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      t("prof.forget.source", "source"))}: ` +
      `${escapeHtml(profForgetChannelText(p.channel))} · ` +
      `<code class="mem-src-id">${escapeHtml(
        memForgetShortId(p.source_id))}</code></div>`);
    rows.push(`<div class="mem-pv-head">${escapeHtml(
      t("prof.forget.affects", "Affected surfaces"))}</div>`);
    const affects = p.affects || {};
    rows.push(`<ul class="mem-pv-list">` +
      profForgetAffectRow("prof.forget.affectProfile",
        "the owner profile (this keyword)", affects.profile) +
      profForgetAffectRow("prof.forget.affectScore",
        "the owner score", affects.score) +
      profForgetAffectRow("prof.forget.affectCoverage",
        "the profile coverage", affects.coverage) +
      `</ul>`);
    rows.push(`<div class="mem-pv-head">${escapeHtml(
      t("prof.forget.limitsLabel", "What this does not do"))}</div>`);
    rows.push(`<div class="mem-pv-limits">${escapeHtml(
      t("prof.forget.limitsSummary",
        "Nothing is deleted — the session text stays where it is; only "
        + "this derived item is silenced."))}</div>`);
    const limits = String(p.limits || "").trim();
    rows.push(`<div class="mem-pv-limits-detail">${escapeHtml(limits
      ? limits
      : t("prof.forget.limitsFallback",
        "The derived item is silenced in the profile only; the original "
        + "session transcript keeps the text."))}</div>`);
  } else if (!st.error) {
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      t("prof.forget.previewLoading",
        "reading what this would change…"))}</div>`);
  }
  return rows;
}

/* The transcript half of the preview body: how many messages that source
   would silence and WHICH surfaces that touches — in plain words, never a
   bare flag. The honest limit is stated here too: the transcript line
   itself stays on disk (D31/D35). */
function sessForgetPreviewRows(st) {
  const rows = [];
  rows.push(`<div class="mem-pv-title">${escapeHtml(
    memForgetShortId(st.sourceId))}</div>`);
  const p = st.preview;
  if (p) {
    const n = Number(p.items);
    const counted = Number.isFinite(n) ? n : 0;
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      counted === 1
        ? t("sess.forget.itemsOne", "1 message would be silenced.")
        : t("sess.forget.items", "{n} messages would be silenced.")
          .replace("{n}", String(counted)))}</div>`);
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      t("sess.forget.source", "source"))}: ` +
      `${escapeHtml(sessForgetChannelText(p.channel))} · ` +
      `<code class="mem-src-id">${escapeHtml(
        memForgetShortId(p.source_id || st.sourceId))}</code></div>`);
    rows.push(`<div class="mem-pv-head">${escapeHtml(
      t("sess.forget.affects", "Affected surfaces"))}</div>`);
    const affects = p.affects || {};
    rows.push(`<ul class="mem-pv-list">` +
      sessForgetAffectRow("sess.forget.affectRecall",
        "recall — what the model remembers from this message",
        affects.recall) +
      sessForgetAffectRow("sess.forget.affectList",
        "the session list on this page", affects.session_list) +
      sessForgetAffectRow("sess.forget.affectProfile",
        "the owner profile", affects.profile) +
      `</ul>`);
    rows.push(`<div class="mem-pv-head">${escapeHtml(
      t("sess.forget.limitsLabel", "What this does not do"))}</div>`);
    rows.push(`<div class="mem-pv-limits">${escapeHtml(
      t("sess.forget.limitsSummary",
        "Nothing is deleted — the transcript line stays on disk; the "
        + "ledger only silences this message."))}</div>`);
    const limits = String(p.limits || "").trim();
    rows.push(`<div class="mem-pv-limits-detail">${escapeHtml(limits
      ? limits
      : t("sess.forget.limitsFallback",
        "The message is silenced in recall, in the session list, in the "
        + "export and in the owner profile; the transcript file keeps the "
        + "line."))}</div>`);
  } else if (!st.error) {
    rows.push(`<div class="mem-pv-line">${escapeHtml(
      t("sess.forget.previewLoading",
        "reading what this would change…"))}</div>`);
  }
  return rows;
}

/* Paint the confirmation from the server's preview. Until the preview has
   arrived the confirm button stays disabled: the owner always sees WHAT
   would change before anything is written. */
function memForgetRender() {
  const st = memForgetState;
  const body = document.getElementById("memForgetPreview");
  if (!body) return;
  const err = document.getElementById("memForgetError");
  const confirmBtn = document.getElementById("memForgetConfirm");
  const cancelBtn = document.getElementById("memForgetCancel");
  const titleEl = document.getElementById("memForgetTitle");
  const subEl = document.querySelector("#memForgetDialog .mem-dialog-sub");
  if (!st) {
    body.innerHTML = "";
    if (err) { err.textContent = ""; err.hidden = true; }
    if (confirmBtn) confirmBtn.disabled = true;
    return;
  }
  const kind = forgetKind(st);
  const isProf = kind === "profile";
  const isSess = kind === "session";
  const pack = forgetPack(st);
  // the dialog's own chrome follows the surface it is about
  if (titleEl) {
    titleEl.textContent = isProf
      ? t("prof.forget.title", "Forget this profile item?")
      : isSess
        ? t("sess.forget.title", "Forget this message?")
        : t("memory.forget.title", "Forget this memory?");
  }
  if (subEl) {
    subEl.textContent = isProf
      ? t("prof.forget.subtitle", "Nothing is written until you confirm.")
      : isSess
        ? t("sess.forget.subtitle", "Nothing is written until you confirm.")
        : t("memory.forget.subtitle", "Nothing is written until you confirm.");
  }
  if (cancelBtn) {
    cancelBtn.textContent = isProf
      ? t("prof.forget.cancel", "CANCEL")
      : isSess
        ? t("sess.forget.cancel", "CANCEL")
        : t("memory.forget.cancel", "CANCEL");
  }
  const rows = isProf ? profForgetPreviewRows(st)
    : isSess ? sessForgetPreviewRows(st)
    : memForgetPreviewRows(st);
  body.innerHTML = rows.join("");
  if (err) {
    err.textContent = st.error || "";
    err.hidden = !st.error;
  }
  if (confirmBtn) {
    confirmBtn.disabled = !st.preview || memForgetBusy;
    confirmBtn.textContent = memForgetBusy
      ? t(pack + "working", "working…")
      : t(pack + "confirm", "CONFIRM FORGET");
  }
}

/* The READ-ONLY preview: what the forget WOULD do. It never writes. */
async function memForgetLoadPreview() {
  const st = memForgetState;
  if (!st) return;
  try {
    const url = forgetKind(st) === "profile"
      ? "/api/profiling/forget/preview?source=" +
        encodeURIComponent(st.sourceId)
      : forgetKind(st) === "session"
        ? "/api/sessions/forget/preview?source=" +
          encodeURIComponent(st.sourceId)
        : "/api/memory/forget/preview?slot=" +
          encodeURIComponent(st.slot) + "&title=" + encodeURIComponent(st.title);
    const res = await fetch(url);
    const body = await res.json().catch(() => null);
    if (memForgetState !== st) return;      // the owner moved on
    if (!res.ok || !body || typeof body !== "object") {
      st.preview = null;
      st.error = forgetPreviewError(st, res.status);
      memForgetRender();
      return;
    }
    st.preview = body;
    st.error = "";
    memForgetRender();
  } catch (e) {
    if (memForgetState !== st) return;
    st.preview = null;
    st.error = t(forgetPack(st) + "network",
      "the console could not be reached — nothing was written");
    memForgetRender();
  }
}

/* A refused preview says WHAT happened — never a fake success. */
function forgetPreviewError(st, status) {
  if (forgetKind(st) === "profile") {
    if (status === 404) {
      return t("prof.forget.previewMissing",
        "that item is no longer there — nothing was written");
    }
    if (status === 400) {
      return t("prof.forget.previewBadSource",
        "that source cannot be forgotten from here");
    }
    return t("prof.forget.previewFailed",
      "the preview could not be loaded — nothing was written");
  }
  if (forgetKind(st) === "session") {
    if (status === 404) {
      return t("sess.forget.previewMissing",
        "that message is no longer available — nothing was written");
    }
    if (status === 400) {
      return t("sess.forget.previewBadSource",
        "that source cannot be forgotten from here");
    }
    return t("sess.forget.previewFailed",
      "the preview could not be loaded — nothing was written");
  }
  if (status === 404) {
    return t("memory.forget.previewMissing",
      "that entry is no longer there — nothing was written");
  }
  if (status === 400) {
    return t("memory.forget.previewBadSlot",
      "that memory slot cannot be forgotten from here");
  }
  return t("memory.forget.previewFailed",
    "the preview could not be loaded — nothing was written");
}

/* One Bearer-gated write, in the product's own shape (the Access card's
   token + an Authorization header). The token is read at call time and
   never rendered: it cannot reach the DOM. */
async function memForgetPost(path, payload) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) return { ok: false, reason: "need_token", body: {} };
  try {
    const res = await fetch(path, {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload),
    });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      return { ok: false, reason: "unauthorized", body };
    }
    if (!res.ok) return { ok: false, reason: "refused", body };
    if (!body || body.ok !== true) return { ok: false, reason: "refused", body };
    return { ok: true, body };
  } catch (e) {
    return { ok: false, reason: "network", body: {} };
  }
}

function memForgetOpen(slot, title) {
  if (!slot || !title) return;
  const dlg = document.getElementById("memForgetDialog");
  if (!dlg) return;
  memForgetState = { kind: "memory", slot: slot, title: title,
                     preview: null, error: "" };
  memForgetStatus("", null);
  memForgetRender();
  if (typeof dlg.showModal === "function") {
    if (!dlg.open) dlg.showModal();
  } else {
    dlg.setAttribute("open", "");
  }
  memForgetLoadPreview();
}

/* The owner profile's own FORGET action: the SAME dialog and the SAME
   preview gate, addressed by the opaque source id the server handed out.
   The UI never invents an address — without one there is no action. */
function profForgetOpen(sourceId, token) {
  if (!sourceId) return;
  const dlg = document.getElementById("memForgetDialog");
  if (!dlg) return;
  memForgetState = { kind: "profile", sourceId: sourceId, token: token || "",
                     preview: null, error: "" };
  profForgetStatus("", null);
  memForgetRender();
  if (typeof dlg.showModal === "function") {
    if (!dlg.open) dlg.showModal();
  } else {
    dlg.setAttribute("open", "");
  }
  memForgetLoadPreview();
}

/* The transcript message's own FORGET action: the SAME dialog and the SAME
   preview gate, addressed by the opaque source id the server handed out
   with the hit. The UI never invents an address — without one there is
   no action. */
function sessForgetOpen(sourceId) {
  const sid = String(sourceId || "");
  if (!sid) return;
  const dlg = document.getElementById("memForgetDialog");
  if (!dlg) return;
  memForgetState = { kind: "session", sourceId: sid,
                     preview: null, error: "" };
  sessForgetStatus("", null);
  memForgetRender();
  if (typeof dlg.showModal === "function") {
    if (!dlg.open) dlg.showModal();
  } else {
    dlg.setAttribute("open", "");
  }
  memForgetLoadPreview();
}

function memForgetClose() {
  const dlg = document.getElementById("memForgetDialog");
  if (!dlg) return;
  if (typeof dlg.close === "function") {
    if (dlg.open) dlg.close();
  } else {
    dlg.removeAttribute("open");
  }
}

/* The write — only ever reached from an explicit CONFIRM, and only after
   the preview has been shown. Nothing is deleted: the server records a
   tombstone and the read paths drop the source from the next request on. */
async function memForgetConfirm() {
  const st = memForgetState;
  if (!st || !st.preview || memForgetBusy) return;
  memForgetBusy = true;
  memForgetRender();
  const kind = forgetKind(st);
  const res = kind === "profile"
    ? await memForgetPost("/api/profiling/forget", { source_id: st.sourceId })
    : kind === "session"
      ? await memForgetPost("/api/sessions/forget",
        { source_id: st.sourceId })
      : await memForgetPost("/api/memory/forget",
        { slot: st.slot, title: st.title, source_id: st.preview.source_id,
          revision: st.preview.revision });
  memForgetBusy = false;
  if (!res.ok) {
    st.error = forgetWriteError(st, res.reason);
    memForgetRender();
    return;                       // no fake success: the dialog stays open
  }
  const body = res.body || {};
  const already = body.already === true;
  if (kind === "profile") {
    memForgetClose();
    memForgetState = null;
    memForgetRender();
    await profForgetDone(st, already);
    return;
  }
  if (kind === "session") {
    memForgetClose();
    memForgetState = null;
    memForgetRender();
    await sessForgetDone(st, already);
    return;
  }
  memForgetClose();
  memForgetState = null;
  memForgetRender();
  memForgetStatus(already
    ? t("memory.forget.already",
      "already forgotten — the ledger was already silencing it. "
      + "Nothing was deleted.")
    : t("memory.forget.done",
      "Forgotten: {title}. Nothing was deleted — the original text stays "
      + "in the file; the ledger only silences it.").replace("{title}", st.title),
    null);
  const search = document.getElementById("memSearch");
  await refreshMemoryBrowse(search ? search.value.trim() : "");
}

/* A refused write says WHAT happened — a missing token, a rejected token,
   a dead network or a plain refusal. Never a fake success. */
function forgetWriteError(st, reason) {
  const pack = forgetPack(st);
  if (reason === "need_token") {
    return t(pack + "needToken",
      "sign in required — set the access token in Settings → Access");
  }
  if (reason === "unauthorized") {
    return t(pack + "unauthorized",
      "sign in required (401) — the access token was rejected");
  }
  if (reason === "network") {
    return t(pack + "network",
      "the console could not be reached — nothing was written");
  }
  return t(pack + "failed",
    "the forget was refused — nothing was written");
}

/* The profile half of a confirmed forget: the view is RE-READ from the
   API (the row list is the server's, never a local guess) and the owner
   gets an honest sentence — nothing was deleted, the session text is
   untouched, only the derived item was silenced. If the re-read fails or
   the item is still listed, the message says THAT instead. */
async function profForgetDone(st, already) {
  const reread = await refreshProfiling();
  if (!reread) {
    profForgetStatus(t("prof.forget.rereadFailed",
      "forgotten — but the profile could not be re-read: press ANALYZE NOW "
      + "to refresh. Nothing was deleted."), null);
    return;
  }
  if (profKeywordListed(st.sourceId)) {
    profForgetStatus(t("prof.forget.stillListed",
      "forgotten — but it is still listed: press ANALYZE NOW to rebuild the "
      + "profile. Nothing was deleted."), null);
    return;
  }
  profForgetStatus(already
    ? t("prof.forget.already",
      "already forgotten — it was already silenced. Nothing was deleted.")
    : t("prof.forget.done",
      "Forgotten: {token}. Nothing was deleted — the session text is "
      + "untouched; only this derived item is silenced.")
      .replace("{token}", st.token || ""), null);
}

/* Is this source still listed by the server? The answer is the server's
   own, never a local guess. */
function profKeywordListed(sourceId) {
  const id = String(sourceId || "");
  if (!id) return false;
  const rows = (ownProfileData && Array.isArray(ownProfileData.keywords))
    ? ownProfileData.keywords : [];
  return rows.some(r => String((r && r.source_id) || "") === id);
}

/* The transcript half of a confirmed forget: the session list is RE-READ
   from the API (the hit list is the server's, never a local guess) and
   the owner gets an honest sentence — nothing was deleted, the transcript
   line stays on disk. If the re-read fails, or the message is still
   listed, the message says THAT instead. */
async function sessForgetDone(st, already) {
  const reread = await refreshSessions(sessQuery, sessOffset);
  if (!reread) {
    sessForgetStatus(t("sess.forget.rereadFailed",
      "forgotten — but the session list could not be re-read: press "
      + "SEARCH again to refresh. Nothing was deleted."), null);
    return;
  }
  if (sessSourceListed(st.sourceId)) {
    sessForgetStatus(t("sess.forget.stillListed",
      "forgotten — but the message is still listed: press SEARCH again to "
      + "refresh. Nothing was deleted."), null);
    return;
  }
  sessForgetStatus(already
    ? t("sess.forget.already",
      "already forgotten — it was already silenced. Nothing was deleted.")
    : t("sess.forget.done",
      "Forgotten: {id}. Nothing was deleted — the transcript line stays on "
      + "disk; the message is silenced in recall, in the session list, in "
      + "the export and in the owner profile.")
      .replace("{id}", memForgetShortId(st.sourceId)), null);
}

/* Is this transcript message still listed by the server? The answer is
   the server's own, never a local guess. */
function sessSourceListed(sourceId) {
  const id = String(sourceId || "");
  if (!id) return false;
  const rows = (sessData && Array.isArray(sessData.sessions))
    ? sessData.sessions : [];
  return rows.some(r => (Array.isArray(r && r.hit_sources) ? r.hit_sources : [])
    .some(h => String((h && h.source_id) || "") === id));
}

const memBrowseListEl = document.getElementById("memBrowseList");
if (memBrowseListEl) memBrowseListEl.addEventListener("click", (ev) => {
  const btn = ev.target && ev.target.closest
    ? ev.target.closest(".mem-forget-btn") : null;
  if (!btn) return;
  ev.preventDefault();
  ev.stopPropagation();
  memForgetOpen(btn.getAttribute("data-mem-slot") || "",
                btn.getAttribute("data-mem-title") || "");
});

/* The owner profile's keyword rows carry their own FORGET action. It
   opens the SAME confirmation (one dialog, one preview gate) addressed by
   the opaque source id the server handed out with the row. */
const profKeywordsEl = document.getElementById("profKeywords");
if (profKeywordsEl) profKeywordsEl.addEventListener("click", (ev) => {
  const btn = ev.target && ev.target.closest
    ? ev.target.closest(".prof-forget-btn") : null;
  if (!btn) return;
  ev.preventDefault();
  ev.stopPropagation();
  profForgetOpen(btn.getAttribute("data-prof-forget") || "",
                  btn.getAttribute("data-prof-token") || "");
});

const memForgetDialogEl = document.getElementById("memForgetDialog");
if (memForgetDialogEl) {
  const confirmBtn = document.getElementById("memForgetConfirm");
  const cancelBtn = document.getElementById("memForgetCancel");
  if (confirmBtn) confirmBtn.addEventListener("click", memForgetConfirm);
  if (cancelBtn) cancelBtn.addEventListener("click", () => {
    memForgetClose();              // cancelling writes NOTHING
    memForgetState = null;
    memForgetRender();
  });
  memForgetDialogEl.addEventListener("cancel", () => {
    memForgetState = null;
    memForgetRender();
  });
}

/* --------------------------------------------------- X13 sessions panel --- */
async function refreshSessions(q, offset) {
  const start = Number(offset);
  const at = Number.isFinite(start) && start > 0 ? Math.floor(start) : 0;
  const list = document.getElementById("sessList");
  if (list) {
    list.innerHTML = `<div class="stat-note">${escapeHtml(
      t("sess.loading", "loading…"))}</div>`;
  }
  sessQuery = String(q || "");
  sessOffset = at;
  try {
    // ONE ordering sliced server-side: count = the full total, offset = the
    // page start the server actually used, truncated = anything follows.
    const url = "/api/sessions?limit=" + SESS_PAGE_SIZE + "&offset=" + at +
      (q ? "&q=" + encodeURIComponent(q) : "");
    const r = await fetch(url);
    const d = r.ok ? await r.json() : null;
    sessData = (d && Array.isArray(d.sessions)) ? d : null;
    if (sessData && Number.isFinite(Number(sessData.offset)))
      sessOffset = Number(sessData.offset);
  } catch (e) { sessData = null; }
  renderSessions(q);
  return sessData;      // the server's answer, or null when it failed
}

/* One search hit's own FORGET action. The address is the opaque source id
   the server handed out WITH the hit — the UI never invents one, so a hit
   without an id stays listed and inert. */
function sessForgetHitHtml(srcId, label) {
  const id = String(srcId || "");
  if (!id) return "";
  return `<span class="sess-hit">` +
    `<code class="mem-src-id" title="${escapeHtml(id)}">` +
    `${escapeHtml(memForgetShortId(id))}</code>` +
    `<button class="btn tiny sess-forget-btn" type="button" ` +
    `title="${escapeHtml(t("sess.forget.btnTitle",
      "Forget this message — it is silenced, never deleted"))}" ` +
    `aria-label="${escapeHtml(t("sess.forget.btnTitle",
      "Forget this message — it is silenced, never deleted") + " " + label)}" ` +
    `data-sess-forget="${escapeHtml(id)}">${escapeHtml(
      t("sess.forget.btn", "FORGET"))}</button></span>`;
}

/* The hits of one session row: every visible hit carries its own FORGET
   action, so the owner can silence ONE message and recognise it by the
   opaque id the server printed. The list is bounded by the server; when
   the bound bites the panel says so instead of pretending it is complete. */
function sessForgetHitsHtml(s) {
  const sources = Array.isArray(s && s.hit_sources) ? s.hit_sources : [];
  if (!sources.length) return "";
  const rows = sources.map(h => sessForgetHitHtml(
    h && h.source_id, String((s && s.id) || ""))).join("");
  const more = s.hit_sources_truncated
    ? `<div class="stat-note sess-hits-more">${escapeHtml(
      t("sess.forget.moreHits",
        "only the first hits are listed — narrow the search to address the "
        + "rest"))}</div>` : "";
  const n = Number(s.hits);
  const counted = Number.isFinite(n) ? n : sources.length;
  return `<details class="sess-hits"><summary>` +
    `${escapeHtml(t("sess.forget.hitsLabel",
      "{n} matching message(s) — forget one?").replace("{n}",
        String(counted)))}</summary>` +
    `<div class="sess-hit-list">${rows}</div>${more}</details>`;
}

/* Batch 4 item 1 — the cross-session, cross-slot recall that rides along
   with ?q= (mycore.recall): ONE bounded list over every transcript AND the
   memory slots, ranked by the server (BM25 + recency), already filtered
   against the live suppression ledger. This only renders what the server
   gave it: no FORGET action of its own (the session rows above already
   address the same messages by their opaque id), no invented hit, and the
   method the search actually ran. */
function sessRecallHtml() {
  const doc = sessData && sessData.messages;
  if (!doc) return "";
  if (doc.suppression === "unavailable") {
    return `<div class="stat-note sess-recall">${escapeHtml(
      t("sess.recall.withheld",
        "cross-session matches withheld: the suppression ledger "
        + "is unavailable"))}</div>`;
  }
  const hits = Array.isArray(doc.hits) ? doc.hits : [];
  if (!hits.length) return "";
  const rows = hits.map(h => {
    const where = h.kind === "memory"
      ? [String(h.slot || ""), String(h.heading || "")]
          .filter(Boolean).join(" · ")
      : [String(h.session || ""), String(h.role || "")]
          .filter(Boolean).join(" · ");
    const when = h.when ? new Date(h.when * 1000).toLocaleString() : "";
    const head = [where, when].filter(Boolean).join(" · ");
    return `<div class="sess-recall-row">` +
      (head ? `<div class="stat-note">${escapeHtml(head)}</div>` : "") +
      `<div style="overflow-wrap:anywhere;">${escapeHtml(
        String(h.text || ""))}</div></div>`;
  }).join("");
  const method = (doc.fallback || doc.method !== "fts5")
    ? t("sess.methodSub", "substring fallback")
    : t("sess.methodFts", "full-text (fts5)");
  const more = doc.truncated
    ? `<div class="stat-note">${escapeHtml(
      t("sess.recall.more", "only the first {n} matches are shown — "
      + "narrow the search").replace("{n}",
        String(doc.limit || hits.length)))}</div>`
    : "";
  return `<div class="sess-recall"><div class="stat-note">${escapeHtml(
    t("sess.recall.title", "matches across all sessions and memory")
    + " (" + method + ", " + hits.length + ")")}</div>${rows}${more}</div>`;
}

/* The page footer: which slice of the ONE ordering this list is, plus the
   two jumps that move it. Hidden when the whole list fits on one page, so a
   short list carries no dead chrome; the total and the offset are the
   server's own numbers — the client never guesses at either. */
function renderSessPager(pager, rows) {
  if (!pager) return;
  const total = Number(sessData && sessData.count);
  const shown = Array.isArray(rows) ? rows.length : 0;
  const rawOff = Number(sessData && sessData.offset);
  if (!Number.isFinite(total) || total <= SESS_PAGE_SIZE || !shown) {
    pager.hidden = true;
    return;
  }
  const start = Number.isFinite(rawOff) && rawOff > 0 ? rawOff : 0;
  const info = document.getElementById("sessPageInfo");
  const prev = document.getElementById("sessPrev");
  const next = document.getElementById("sessNext");
  if (info) {
    info.textContent = t("sess.pager.info", "{from}–{to} of {total}")
      .replace("{from}", String(start + 1))
      .replace("{to}", String(start + shown))
      .replace("{total}", String(total));
  }
  if (prev) prev.disabled = start <= 0;
  if (next) next.disabled = start + shown >= total;
  pager.hidden = false;
}

function renderSessions(q) {
  const list = document.getElementById("sessList");
  const badge = document.getElementById("sessBadge");
  const pruneEl = document.getElementById("sessPrune");
  const pager = document.getElementById("sessPager");
  if (!list) return;
  if (!sessData) {
    if (badge) badge.textContent = "–";
    list.innerHTML = `<div class="stat-note">${escapeHtml(
      t("sess.unavailable", "sessions unavailable"))}</div>`;
    if (pruneEl) pruneEl.hidden = true;
    if (pager) pager.hidden = true;
    return;
  }
  const rows = sessData.sessions || [];
  if (badge) badge.textContent = String(sessData.count ?? rows.length);
  if (!rows.length) {
    // honest branch on how the SERVER ran the search: real FTS5 vs the
    // labelled substring fallback (search is absent without ?q=).
    const sm = sessData.search;
    const label = !sm ? t("sess.methodFts", "full-text (fts5)")
      : (sm.fallback || sm.method !== "fts5"
        ? t("sess.methodSub", "substring fallback")
        : t("sess.methodFts", "full-text (fts5)"));
    list.innerHTML = `<div class="stat-note">${escapeHtml(q
      ? t("sess.noMatch", "no session matches") + " (" + label + ")"
      : t("sess.empty", "no sessions yet"))}</div>`;
  } else {
    list.innerHTML = rows.map(s => {
      const sid = String(s.id || "");
      // Car B-4: WHICH terminal owns the row, and how many of its own turns
      // it holds. A console row says "console" once (its id already does).
      const term = String(s.terminal || "other");
      const termLabel = term === "console" ? ""
        : t("sess.terminal." + term, term);
      const turnsTxt = (s.turns == null) ? ""
        : (s.turns === 1 ? t("sess.turns.one", "1 turn")
          : t("sess.turns", "{n} turns").replace("{n}", s.turns));
      const bits = [termLabel, sid,
        s.when ? new Date(s.when * 1000).toLocaleString() : "",
        fmtBytes(s.size), turnsTxt];
      const hits = (s.hits != null) ? ` · ${s.hits} hit(s)` : "";
      const partial = s.partial ? " · " + t("sess.partial", "partial scan") : "";
      const exp = fmt => `<button class="btn" type="button" ` +
        `data-sess-exp="${escapeHtml(sid)}" data-sess-fmt="${fmt}" ` +
        `aria-label="${escapeHtml("export session " + sid + " as " + fmt)}" ` +
        `style="padding:2px 9px;font-size:var(--fs-sub);">${fmt.toUpperCase()}</button>`;
      // X20: make THIS row the live chat session (the server answers an
      // honest no-op when it already is one). Car B-4: only a CONSOLE row may
      // be opened — opening another terminal's row would MOVE its thread here.
      // A foreign row offers CONTINUE HERE instead: it copies the latest
      // turns and leaves the original where it is.
      const own = term === "console";
      const open = own
        ? `<button class="btn" type="button" ` +
          `data-sess-open="${escapeHtml(sid)}" ` +
          `aria-label="${escapeHtml("open session " + sid + " as the live chat session")}" ` +
          `style="padding:2px 9px;font-size:var(--fs-sub);">${t("sess.openBtn", "OPEN")}</button>`
        : `<button class="btn" type="button" ` +
          `data-sess-cont="${escapeHtml(sid)}" ` +
          `title="${escapeHtml(t("sess.contTitle", "Copy this conversation's latest turns into this chat — the original stays where it is"))}" ` +
          `aria-label="${escapeHtml("continue session " + sid + " here (copy)")}" ` +
          `style="padding:2px 9px;font-size:var(--fs-sub);">${t("sess.contBtn", "CONTINUE HERE")}</button>`;
      return `<div class="sess-row"><div class="ctl-row">` +
        `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
        `${escapeHtml(bits.filter(Boolean).join(" · "))}` +
        `${escapeHtml(hits + partial)}</label>` +
        `<span class="stat-note" style="margin-top:0;overflow-wrap:anywhere;">` +
        `${escapeHtml(s.summary || "")}</span>` +
        open + exp("json") + exp("md") + `</div>` +
        sessForgetHitsHtml(s) + `</div>`;
    }).join("");
    if (sessData.search) {
      const m = sessData.search;
      // which method actually ran — never a baked-in "no index" claim
      const label = (m.fallback || m.method !== "fts5")
        ? t("sess.methodSub", "substring fallback")
        : t("sess.methodFts", "full-text (fts5)");
      const why = (m.fallback && m.reason) ? ` (${m.reason})` : "";
      list.innerHTML += `<div class="stat-note">${escapeHtml(
        t("sess.matchNote", "match: ") + label + why +
        (m.case_insensitive ? ", case-insensitive" : "") +
        " · " + sessData.count + " session(s)")}</div>`;
    }
  }
  // Batch 4 item 1: the message-level recall for THIS query — rendered
  // even when no session row matched (a memory-only hit still matters).
  const recallHtml = sessRecallHtml();
  if (recallHtml) list.innerHTML += recallHtml;
  renderSessPager(pager, rows);
  // X12: prune state + the one-shot advisory, server-owned wording
  const pr = sessData.prune;
  if (pruneEl) {
    if (!pr) { pruneEl.hidden = true; return; }
    const bits = [pr.enabled
      ? t("sess.pruneOn", "session auto-prune: on · keep {n} day{s}")
          .replace("{n}", pr.days).replace("{s}", pr.days === 1 ? "" : "s")
      : t("sess.pruneOff", "session auto-prune: off (Settings → Model)")];
    if (pr.enabled && pr.ran_at) {
      bits.push(t("sess.pruneRun", "last run {t} · removed {n} · freed {b}")
        .replace("{t}", new Date(pr.ran_at * 1000).toLocaleString())
        .replace("{n}", pr.removed).replace("{b}", fmtBytes(pr.freed)));
    }
    if (pr.errors) {
      bits.push(t("sess.pruneErr", "{n} file error(s)").replace("{n}", pr.errors));
    }
    let txt = bits.join(" · ");
    if (pr.advisory) txt += " — " + pr.advisory;
    pruneEl.textContent = txt;
    pruneEl.className = pr.advisory ? "stat-note warn" : "stat-note";
    pruneEl.hidden = false;
  }
}

/* X20 live session switch: OPEN a listed session as the live chat session.
   The server does the crash-safe rotation (old live -> archive/, target ->
   live); on success the transcript and the X14 context line repaint from the
   NEW live file, and the list refetches (the opened row is gone — it became
   the live session). */
async function chatReload() {
  chatHistGen++;                       // the live transcript is being replaced
  const log = document.getElementById("chatLog");
  if (log) {
    log.innerHTML = `<div class="chat-empty" id="chatEmpty">` +
      `${escapeHtml(t("chat.empty", "no messages yet"))}</div>`;
  }
  const meta = document.getElementById("chatMeta");
  if (meta) meta.textContent = "";
  await loadChatHistory();          // history + context ride one fetch
}

async function sessionResume(id) {
  const msg = document.getElementById("sessMsg");
  const say = (kind, text) => {
    if (msg) { msg.className = "save-state " + kind; msg.textContent = text; }
  };
  if (chatBusy) {                   // never swap the file under a live turn
    say("err", t("chat.qBusy", "wait for the current turn"));
    return;
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    say("err", t("chat.needToken", "access token required (set it in Settings)"));
    return;
  }
  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "resume", id }) });
    const body = await r.json().catch(() => ({}));
    if (r.status === 401) {
      say("err", t("chat.badToken", "401 · unauthorized")); return;
    }
    if (!r.ok) {
      say("err", String((body.details || [body.error || "error"])[0] || ""));
      return;
    }
    if (body.resumed === false) {           // honest server no-op
      say("", t("sess.live", "already the live session"));
      return;
    }
    await chatReload();
    const q = ((document.getElementById("sessSearch") || {}).value || "").trim();
    refreshSessions(q, sessOffset);        // the opened row is now live
    say("", t("sess.opened", "session opened ✓"));
    chatNote("ok", t("sess.opened", "session opened ✓"));
  } catch (e) {
    say("err", t("cron.fail", "request failed — ") +
      String((e && e.message) || e).slice(0, 80));
  }
}

/* Car B-4: CONTINUE HERE — copy another terminal's latest turns into the
   LIVE console session. The server owns every rule (which rows, the caps,
   the forget filter, the receipt row); this client only reloads what the
   server wrote, so the owner sees exactly what the model sees. Nothing is
   moved and nothing is deleted: the source conversation stays listed. */
async function sessionContinue(id) {
  const msg = document.getElementById("sessMsg");
  const say = (kind, text) => {
    if (msg) { msg.className = "save-state " + kind; msg.textContent = text; }
  };
  if (chatBusy) {                   // never append under a live turn
    say("err", t("chat.qBusy", "wait for the current turn"));
    return;
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    say("err", t("chat.needToken", "access token required (set it in Settings)"));
    return;
  }
  try {
    const r = await fetch("/api/chat", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ action: "continue", id }) });
    const body = await r.json().catch(() => ({}));
    if (r.status === 401) {
      say("err", t("chat.badToken", "401 · unauthorized")); return;
    }
    if (!r.ok) {
      say("err", String((body.details || [body.error || "error"])[0] || ""));
      return;
    }
    if (body.bridged === false) {   // honest server no-op
      say("", body.note || t("sess.continued", "continued ✓"));
      chatNote("ok", String(body.note || t("sess.continued", "continued ✓")));
      return;
    }
    await chatReload();             // history + context repaint from the file
    const q = ((document.getElementById("sessSearch") || {}).value || "").trim();
    refreshSessions(q, sessOffset); // the source row must still be there
    say("", t("sess.continued", "continued ✓"));
    chatNote("ok", t("sess.continued", "continued ✓"));
  } catch (e) {
    say("err", t("cron.fail", "request failed — ") +
      String((e && e.message) || e).slice(0, 80));
  }
}

async function sessionExport(id, fmt) {
  const msg = document.getElementById("sessMsg");
  try {
    const r = await fetch("/api/sessions?id=" + encodeURIComponent(id) +
                          "&format=" + encodeURIComponent(fmt));
    if (!r.ok) {
      const body = await r.json().catch(() => ({}));
      if (msg) {
        msg.className = "save-state err";
        msg.textContent = String(
          (body.details || [body.error || "error"])[0] || "");
      }
      return;
    }
    const blob = await r.blob();
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = id.split("/").pop() + (fmt === "md" ? ".md" : ".json");
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    if (msg) {
      msg.className = "save-state";
      msg.textContent = t("sess.exported", "exported ✓");
    }
  } catch (e) {
    if (msg) {
      msg.className = "save-state err";
      msg.textContent = t("cron.fail", "request failed — ") +
        String((e && e.message) || e).slice(0, 80);
    }
  }
}

/* ------------------------------------------------------ X16 vision input -- */
async function chatImgPrepare(file) {
  const dataUrl = await new Promise((res, rej) => {
    const fr = new FileReader();
    fr.onload = () => res(fr.result);
    fr.onerror = () => rej(new Error("read failed"));
    fr.readAsDataURL(file);
  });
  const img = await new Promise((res, rej) => {
    const im = new Image();
    im.onload = () => res(im);
    im.onerror = () => rej(new Error("decode failed"));
    im.src = dataUrl;
  });
  const maxDim = 1024;                  // bounded before it ever hits the wire
  let w = img.naturalWidth || img.width || 1;
  let h = img.naturalHeight || img.height || 1;
  const scale = Math.min(1, maxDim / Math.max(w, h));
  w = Math.max(1, Math.round(w * scale));
  h = Math.max(1, Math.round(h * scale));
  const cv = document.createElement("canvas");
  cv.width = w; cv.height = h;
  const ctx = cv.getContext("2d");
  if (!ctx) throw new Error("no 2d context");
  ctx.drawImage(img, 0, 0, w, h);
  return { name: String(file.name || "image").slice(0, 120),
           dataUrl: cv.toDataURL("image/jpeg", 0.85) };
}

function chatImgNote(text, warn) {
  /* X16/X21: ONE chip element for every intake path. `warn` colours the note
     (honest hint), otherwise it is the ready state. */
  const el = document.getElementById("chatImgNote");
  if (!el) return;
  el.hidden = false;
  el.className = warn ? "stat-note warn" : "stat-note";
  el.textContent = text;
}

async function chatImgSet(file, inputEl) {
  /* X21: the single preparation pipeline shared by the file input, a
     clipboard paste and a drag-and-drop: image/* SINGLE file -> FileReader ->
     canvas thumbnail (≤1024px JPEG) -> one-shot `pendingImage` chip that
     rides the next message (X16 contract, unchanged). Anything else answers
     honestly and leaves the composer TEXT untouched — a rejected paste never
     clears what the user was typing. `inputEl` (the file input, when that is
     the source) is reset on a read failure so the same file can be retried. */
  if (!file) {
    pendingImage = null;
    const noteEl = document.getElementById("chatImgNote");
    if (noteEl) noteEl.hidden = true;
    return false;
  }
  if (!String(file.type || "").startsWith("image/")) {
    // non-image file (paste/drop bypasses the input's accept list)
    chatImgNote(t("chat.imgOnly", "only images can be attached"), true);
    return false;
  }
  try {
    pendingImage = await chatImgPrepare(file);
    chatImgNote(t("chat.imgReady", "image ready: ") + pendingImage.name +
      t("chat.imgRides", " — goes with your next message"), false);
    return true;
  } catch (e) {
    pendingImage = null;
    if (inputEl) inputEl.value = "";
    chatImgNote(t("chat.imgBad",
      "could not read that image — pick a PNG/JPEG/WEBP"), true);
    return false;
  }
}

function chatImgFiles(dt) {
  /* X21: files out of a DataTransfer (paste clipboardData / drop
     dataTransfer), via .files first and the item list as fallback. */
  if (!dt) return [];
  if (dt.files && dt.files.length) return Array.from(dt.files);
  const out = [];
  for (const it of Array.from(dt.items || [])) {
    if (it.kind === "file") {
      const f = it.getAsFile();
      if (f) out.push(f);
    }
  }
  return out;
}

async function chatImgIntake(dt) {
  const files = chatImgFiles(dt);
  if (files.length === 1) return chatImgSet(files[0], null);
  chatImgNote(files.length
    ? t("chat.imgOne", "only one image can be attached at a time")
    : t("chat.imgOnly", "only images can be attached"), true);
  return false;
}

/* --- wiring (every listener guarded: an absent element is a no-op) --- */
const sessGoEl = document.getElementById("sessGo");
if (sessGoEl) sessGoEl.addEventListener("click", () => {
  const q = ((document.getElementById("sessSearch") || {}).value || "").trim();
  refreshSessions(q);
});
const sessSearchEl = document.getElementById("sessSearch");
if (sessSearchEl) sessSearchEl.addEventListener("keydown", e => {
  if (e.key === "Enter") {
    e.preventDefault();
    refreshSessions(String(sessSearchEl.value || "").trim());
  }
});
const sessAllEl = document.getElementById("sessAll");
if (sessAllEl) sessAllEl.addEventListener("click", () => {
  const box = document.getElementById("sessSearch");
  if (box) box.value = "";
  refreshSessions("");          // LIST always restarts at page 1
});
// Paging: PREV/NEXT move the SAME query one page at a time (SESS_PAGE_SIZE
// rows). Each guard reads the server's own total, so an out-of-range jump
// is a no-op rather than an empty page.
const sessPrevEl = document.getElementById("sessPrev");
if (sessPrevEl) sessPrevEl.addEventListener("click", () => {
  if (sessOffset <= 0) return;
  refreshSessions(sessQuery, Math.max(0, sessOffset - SESS_PAGE_SIZE));
});
const sessNextEl = document.getElementById("sessNext");
if (sessNextEl) sessNextEl.addEventListener("click", () => {
  const total = Number(sessData && sessData.count) || 0;
  const next = sessOffset + SESS_PAGE_SIZE;
  if (next >= total) return;
  refreshSessions(sessQuery, next);
});
const sessListEl = document.getElementById("sessList");
if (sessListEl) sessListEl.addEventListener("click", e => {
  if (!e.target || !e.target.closest) return;
  const f = e.target.closest("[data-sess-forget]");      // per-hit FORGET
  if (f) {
    e.preventDefault();
    e.stopPropagation();
    sessForgetOpen(f.getAttribute("data-sess-forget") || "");
    return;
  }
  const o = e.target.closest("[data-sess-open]");       // X20 resume
  if (o) { sessionResume(o.getAttribute("data-sess-open")); return; }
  const c = e.target.closest("[data-sess-cont]");       // car B-4: copy
  if (c) { sessionContinue(c.getAttribute("data-sess-cont")); return; }
  const b = e.target.closest("[data-sess-exp]");
  if (b) sessionExport(b.getAttribute("data-sess-exp"),
                       b.getAttribute("data-sess-fmt"));
});
const chatImgEl = document.getElementById("chatImg");
if (chatImgEl) chatImgEl.addEventListener("change", () => {
  // X16 intake (file picker) — same chatImgSet pipeline as paste/drop (X21)
  const file = chatImgEl.files && chatImgEl.files[0];
  chatImgSet(file, chatImgEl);
});

/* X21 paste: image files from the clipboard enter the SAME pipeline; a text
   paste is left completely alone (no preventDefault, composer untouched). */
const chatInputEl = document.getElementById("chatInput");
if (chatInputEl) chatInputEl.addEventListener("paste", e => {
  const dt = e.clipboardData || (typeof window !== "undefined"
    ? window.clipboardData : null);
  const files = chatImgFiles(dt);
  if (!files.length) return;              // ordinary text paste — default
  e.preventDefault();                     // a file must never corrupt text
  chatImgIntake(dt);
});

/* X21 drag-and-drop over the CHAT card: Files-only drag is accepted, the
   drop feeds the same pipeline; anything else falls through to the browser. */
const chatDropZone = document.querySelector("#view-chat .card.chat");
if (chatDropZone) {
  const filesOver = e => !!(e && e.dataTransfer &&
    Array.from(e.dataTransfer.types || []).indexOf("Files") >= 0);
  chatDropZone.addEventListener("dragover", e => {
    if (!filesOver(e)) return;
    e.preventDefault();
    try { e.dataTransfer.dropEffect = "copy"; } catch (err) { /* read-only */ }
  });
  chatDropZone.addEventListener("drop", e => {
    if (!filesOver(e)) return;
    e.preventDefault();
    chatImgIntake(e.dataTransfer);
  });
}

/* ------------------------------------------------------------- SNIFF ---- */
/* SENSE board (SNIFF car): sources / rules / findings / controls, the fourth
   sidebar segment. Read-only towards the outside world: GET renders local
   state, POST runs ONE read-only sweep or marks a finding acknowledged —
   mycore.sniff carries no actuation path at all (the core suite asserts the
   absence). Config edits ride the same validated settings merge every other
   panel uses, always as the FULL partition (the rule grammar validates a
   patch against the sources carried in the same document, and lists are
   replaced wholesale by the server merge).
   Two reads: GET /api/sniff = the honest board (statuses, findings),
   GET /api/settings mycore.sniff = the stored source configs (url, slot
   NAME, entity patterns) which the board deliberately does not echo. */
let sniffData = null;   // GET /api/sniff payload (null = never loaded)
let sniffCfg = null;    // mycore.sniff partition as stored (null = not loaded)

function sniffCfgBlock() {
  return (sniffCfg && typeof sniffCfg === "object") ? sniffCfg : {};
}

function sniffCfgList(key) {
  const val = sniffCfgBlock()[key];
  return Array.isArray(val) ? val : [];
}

function sniffNote(kind, text) {
  const el = document.getElementById("sniffMsg");
  if (!el) return;
  el.className = "stat-note sniff-note " + kind;
  el.textContent = text;
}

/* age of a reading, honestly: null = never read yet, not "0s" */
function sniffAge(sec) {
  const n = Number(sec);
  if (!Number.isFinite(n) || n <= 0) return t("sniff.noRead", "no reading yet");
  if (n < 90) return Math.round(n) + "s";
  if (n < 5400) return Math.round(n / 60) + "m";
  if (n < 172800) return Math.round(n / 3600) + "h";
  return Math.round(n / 86400) + "d";
}

function sniffBadge(value) {
  const v = String(value || "pending");
  return `<span class="sniff-badge ${escapeHtml(v)}">` +
         `${escapeHtml(t("sniff.status." + v, v))}</span>`;
}

async function refreshSniff() {
  try {
    sniffData = await fetch("/api/sniff").then(r => r.json());
  } catch (e) { /* keep the last render */ }
  if (!sniffCfg) await sniffCfgRefresh();
  renderSniff();
}

/* the stored partition: refreshed before every write so an edit made in the
   Settings view (or a hand-edited file) is never clobbered by a stale copy */
async function sniffCfgRefresh() {
  try {
    const doc = await fetch("/api/settings").then(r => r.json());
    settings = Object.assign(settings, doc);
    sniffCfg = ((settings.mycore || {}).sniff) || {};
  } catch (e) { sniffCfg = sniffCfg || {}; }
  return sniffCfg;
}

function renderSniff() {
  if (!sniffData) return;
  const d = sniffData;

  // onboarding strip: expanded while no source exists yet; a header click
  // sticks (dataset.touched) so a configured board never re-flips it
  const howto = document.getElementById("sniffHowto");
  if (howto && howto.dataset.touched !== "1") {
    howto.classList.toggle("is-open", sniffCfgList("sources").length === 0);
    const head0 = document.getElementById("sniffHowtoHead");
    if (head0) head0.setAttribute("aria-expanded",
      howto.classList.contains("is-open") ? "true" : "false");
  }

  // --- sources -----------------------------------------------------------
  const srcs = Array.isArray(d.sources) ? d.sources : [];
  const cfgSrc = {};
  sniffCfgList("sources").forEach(s => {
    if (s && typeof s === "object" && s.id) cfgSrc[s.id] = s;
  });
  const srcCount = document.getElementById("sniffSrcCount");
  if (srcCount) srcCount.textContent = String(srcs.length);
  const srcBox = document.getElementById("sniffSources");
  if (srcBox) {
    srcBox.innerHTML = srcs.length ? srcs.map(s => {
      const id = String(s.id || "");
      const cfg = cfgSrc[id] || {};
      const cap = Number(cfg.rate_cap_per_min) || 0;
      const err = s.error
        ? `<div class="sniff-err">${escapeHtml(String(s.error))}</div>` : "";
      const meta = `${t("sniff.reads", "reads")} ${Number(s.reads) || 0}` +
        ` · ${t("sniff.lastRead", "last read")} ${escapeHtml(sniffAge(s.age_s))}` +
        (cap ? ` · ${t("sniff.cap", "cap {n}/min").replace("{n}", cap)}` : "");
      const on = cfg.enabled !== false;
      return `<div class="sniff-row">
        <div class="sniff-row-main">
          <span class="sniff-id">${escapeHtml(id)}</span>
          <span class="sniff-kind">${escapeHtml(String(s.kind || ""))}</span>
          ${sniffBadge(s.status)}
          <span class="sniff-meta">${escapeHtml(meta)}</span>
        </div>${err}
        <div class="sniff-row-acts">
          <button class="btn tiny" type="button" data-sniff-toggle="${escapeHtml(id)}">${
            escapeHtml(on ? t("sniff.disable", "disable")
                          : t("sniff.enable", "enable"))}</button>
          <button class="btn tiny" type="button" data-sniff-drop="${escapeHtml(id)}">${
            escapeHtml(t("sniff.remove", "remove"))}</button>
        </div></div>`;
    }).join("")
      : `<div class="sniff-empty">${escapeHtml(
          t("sniff.srcEmpty", "no sources yet — add one to start smelling"))}</div>`;
  }

  // --- rules -------------------------------------------------------------
  const rules = Array.isArray(d.rules) ? d.rules : [];
  const ruleErrs = (d.rule_errors && typeof d.rule_errors === "object")
    ? d.rule_errors : {};
  const ruleCount = document.getElementById("sniffRuleCount");
  if (ruleCount) ruleCount.textContent = String(rules.length);
  const ruleBox = document.getElementById("sniffRules");
  if (ruleBox) {
    const errRows = Object.keys(ruleErrs).map(id =>
      `<div class="sniff-row sniff-row-err">
         <span class="sniff-id">${escapeHtml(id)}</span>
         <span class="sniff-meta">${escapeHtml(t("sniff.ruleErr", "invalid rule"))}: ${
           escapeHtml(String(ruleErrs[id]))}</span></div>`).join("");
    ruleBox.innerHTML = (rules.length || errRows)
      ? rules.map(r => `<div class="sniff-row">
          <div class="sniff-row-main">
            <span class="sniff-id">${escapeHtml(String(r.id || ""))}</span>
            <span class="sniff-kind">${escapeHtml(String(r.source || ""))}</span>
            <span class="sniff-badge sev-${escapeHtml(String(r.severity || "info"))}">${
              escapeHtml(String(r.severity || "info"))}</span>
            ${r.speak ? `<span class="sniff-speak">${escapeHtml(
              t("sniff.speak", "reports"))}</span>` : ""}
            <button class="btn tiny" type="button" data-sniff-rule="${
              escapeHtml(String(r.id || ""))}">${escapeHtml(
              t("sniff.remove", "remove"))}</button>
          </div>
          <div class="sniff-when"><code>${escapeHtml(String(r.when || ""))}</code></div>
        </div>`).join("") + errRows
      : `<div class="sniff-empty">${escapeHtml(
          t("sniff.ruleEmpty", "no rules yet — a rule turns a reading into a finding"))}</div>`;
  }

  // --- findings -----------------------------------------------------------
  const finds = Array.isArray(d.findings) ? d.findings : [];
  const findCount = document.getElementById("sniffFindCount");
  if (findCount) {
    const total = Number(d.findings_total);
    findCount.textContent = String(Number.isFinite(total) ? total : finds.length);
  }
  const findBox = document.getElementById("sniffFindings");
  if (findBox) {
    findBox.innerHTML = finds.length ? finds.map(f => {
      const sig = String(f.signature || "");
      const sev = String(f.severity || "info");
      const cnt = Number(f.count) || 1;
      const acked = f.ack === true;
      const seen = t("sniff.seen", "seen {n}× · last {a}")
        .replace("{n}", String(cnt)).replace("{a}", escapeHtml(sniffAge(
          (Number(d.last_swept) || 0) - (Number(f.last_seen) || 0))));
      const payload = (f.payload && typeof f.payload === "object")
        ? Object.keys(f.payload).slice(0, 6).map(k =>
            `${k}=${escapeHtml(String(f.payload[k]))}`).join(" ") : "";
      return `<div class="sniff-row">
        <div class="sniff-row-main">
          <span class="sniff-badge sev-${escapeHtml(sev)}">${escapeHtml(sev)}</span>
          <span class="sniff-sum">${escapeHtml(String(f.summary || ""))}</span>
          <span class="sniff-meta">${escapeHtml(
            `${f.source || ""} · ${f.rule || ""}`)}</span>
        </div>
        <div class="sniff-row-sub">${escapeHtml(
          String(f.trigger || ""))}${payload ? " · " + payload : ""}</div>
        <div class="sniff-row-acts">
          <span class="sniff-meta">${seen}</span>
          ${acked ? `<span class="sniff-acked">${escapeHtml(
              t("sniff.acked", "acknowledged"))}</span>`
            : `<button class="btn tiny" type="button" data-sniff-ack="${
                escapeHtml(sig)}">${escapeHtml(t("sniff.ack", "ACK"))}</button>`}
        </div></div>`;
    }).join("")
      : `<div class="sniff-empty">${escapeHtml(
          t("sniff.findEmpty", "nothing to report yet — silence is the default"))}</div>`;
  }

  // --- controls -----------------------------------------------------------
  const dig = document.getElementById("sniffDigest");
  if (dig && document.activeElement !== dig) dig.value = String(d.digest_cap ?? 5);
  const iv = document.getElementById("sniffInterval");
  if (iv) iv.textContent = `${Number(d.interval_s) || 0}s`;
  const qh = document.getElementById("sniffQuiet");
  if (qh) qh.textContent = d.quiet_hours
    ? String(d.quiet_hours) : t("sniff.quietOff", "off");
  const pz = document.getElementById("sniffPause");
  if (pz) {
    const paused = d.pause === true;
    pz.setAttribute("aria-pressed", String(paused));
    pz.classList.toggle("primary", !paused);
    pz.textContent = paused
      ? t("sniff.resume", "RESUME") : t("sniff.pause", "PAUSE");
  }
  const note = document.getElementById("sniffSweepNote");
  if (note) {
    const last = Number(d.last_swept) || 0;
    note.hidden = !last;
    if (last) note.textContent = t("sniff.lastSweep", "last sweep {a} ago")
      .replace("{a}", sniffAge((Date.now() / 1000) - last));
  }
}

async function sniffPost(payload) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { sniffNote("err", t("save.needToken", "token required")); return null; }
  try {
    const res = await fetch("/api/sniff", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      sniffNote("err", badTokenText()); return null;
    }
    if (!res.ok) {
      const details = (body.details || [body.error || "error"])
        .map(x => String(x)).join("; ");
      sniffNote("err", details.slice(0, 140)); return null;
    }
    return body;
  } catch (e) {
    sniffNote("err", String(e).slice(0, 80)); return null;
  }
}

/* every config write sends the WHOLE partition (see the header note) */
async function sniffCfgWrite(mutate, okText) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { sniffNote("err", t("save.needToken", "token required")); return false; }
  await sniffCfgRefresh();
  const block = {
    enabled: sniffCfgBlock().enabled !== false,
    pause: sniffCfgBlock().pause === true,
    interval_s: Number(sniffCfgBlock().interval_s) || 300,
    quiet_hours: String(sniffCfgBlock().quiet_hours || ""),
    digest_cap: Number(sniffCfgBlock().digest_cap) || 5,
    sources: JSON.parse(JSON.stringify(sniffCfgList("sources"))),
    rules: JSON.parse(JSON.stringify(sniffCfgList("rules"))) };
  try { mutate(block); } catch (e) {
    sniffNote("err", String(e).slice(0, 80)); return false;
  }
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ mycore: { sniff: block } }) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      sniffNote("err", badTokenText()); return false;
    }
    if (!res.ok) {
      const details = (body.details || [body.error || "error"])
        .map(x => String(x)).join("; ");
      sniffNote("err", details.slice(0, 160)); return false;
    }
    await sniffCfgRefresh();
    await refreshSniff();
    if (okText) sniffNote("ok", okText);
    return true;
  } catch (e) {
    sniffNote("err", String(e).slice(0, 80)); return false;
  }
}

/* --- OWNER ANALYSIS (need-A) -------------------------------------------
   The owner's own words, scored locally. The read model carries every piece
   of evidence with the row, so a claim is never shown without its source:
   the row expands to the dated excerpts the analysis actually saw. */
let ownProfileData = null;   // GET /api/profiling payload (null = never loaded)
const PROF_PAGE = 20;        // rows per page in the bounded keyword list
let profShown = PROF_PAGE;   // grows only when the owner asks for more

function profNote(kind, text) {
  const el = document.getElementById("profNote");
  if (!el) return;
  el.className = "save-state " + kind;
  el.textContent = text;
}

function profTraitLabel(v) {
  return t("prof.trait." + String(v || ""), String(v || "-"));
}
function profTierLabel(v) {
  return t("prof.tier." + String(v || ""), String(v || "-"));
}
function profCoverLabel(v) {
  return t("prof.cover." + String(v || ""), String(v || "-"));
}

function renderProfiling() {
  const d = ownProfileData || {};
  const rows = Array.isArray(d.keywords) ? d.keywords : [];
  const badge = document.getElementById("profKeywordCount");
  if (badge) {
    const total = Number(d.keywords_total);
    badge.textContent = String(Number.isFinite(total) ? total : rows.length);
  }
  const since = document.getElementById("profSince");
  if (since) {
    const s = String(d.since || "");
    since.textContent = t("prof.since", "since") + ": " + (s
      ? s : t("prof.sinceAll", "all retained history"));
  }
  const corpus = document.getElementById("profCorpus");
  if (corpus) {
    const c = d.corpus || {};
    const msgs = Number(c.messages_used) || 0;
    if (!msgs) {
      corpus.hidden = true;
    } else {
      corpus.hidden = false;
      const chan = c.channels || {};
      const chanText = Object.keys(chan).map(k => k + " " + chan[k]).join(" · ");
      let text = t("prof.corpus", "{msgs} owner message(s) · {days} day(s) · {channels}")
        .replace("{msgs}", String(msgs))
        .replace("{days}", String(Number(c.days) || 0))
        .replace("{channels}", chanText || "—");
      const collapsed = Number(c.duplicates_collapsed) || 0;
      if (collapsed) {
        text += " · " + t("prof.collapsed", "{n} repeated message(s) collapsed")
          .replace("{n}", String(collapsed));
      }
      if (d.truncated === true) {
        text += " · " + t("prof.truncated", "corpus truncated");
      }
      if (d.window_changed === true) {
        text += " · " + t("prof.windowChanged",
          "the stored profile covers a different window");
      }
      if (d.reason) text += " · " + String(d.reason);
      corpus.textContent = text;
    }
  }
  const box = document.getElementById("profKeywords");
  if (box) {
    if (!rows.length) {
      const why = (d.reason || "");
      box.innerHTML = `<div class="sniff-empty">${escapeHtml(
        why ? t("prof.noData", "no owner messages since {d}").replace("{d}", why)
            : t("prof.noKeywords", "no keywords yet — press ANALYZE NOW"))}</div>`;
    } else {
      // Round 2 (0.5.128): 100 retained keywords painted 9301px. Render a
      // bounded first page; the trigger states exactly how many remain, so
      // nothing is silently truncated.
      const pageRows = rows.slice(0, profShown);
      let more = "";
      if (rows.length > profShown) {
        const left = rows.length - profShown;
        const n = Math.min(PROF_PAGE, left);
        more = '<button class="btn more" type="button" id="profMoreBtn">' +
          escapeHtml(t("prof.showMore", "Show {n} more ({left} left)")
            .replace("{n}", String(n)).replace("{left}", String(left))) +
          "</button>";
      }
      box.innerHTML = pageRows.map(r => {
        const trait = String(r.trait || "");
        const topic = String(r.topic || "");
        const tier = String(r.tier || "");
        const cover = String(r.coverage || "");
        const weak = r.weak === true;
        const ex = Array.isArray(r.excerpts) ? r.excerpts : [];
        // The evidence stays one click away: every row keeps its full
        // provenance, but the list itself stays scannable.
        const evidence = ex.length ? `<details class="prof-ev-box">
            <summary>${escapeHtml(t("prof.evidence", "evidence") + ": " +
              String(Number(r.tf) || 0) + " · " + String(Number(r.days) || 0) +
              "d · last " + String(r.last_day || "-"))}</summary>
            <ul class="prof-ev">${ex.map(e =>
          `<li><time>${escapeHtml(String(e.day || ""))}</time> ${escapeHtml(
            String(e.text || ""))}</li>`).join("")}</ul></details>` : "";
        return `<div class="prof-row">
          <span class="prof-token">${escapeHtml(String(r.token || ""))}</span>
          <span class="prof-prov">${profForgetProvHtml(r)}</span>
          <span class="prof-badge ${escapeHtml(trait)}">${escapeHtml(
            profTraitLabel(trait))}</span>
          <span class="prof-badge">${escapeHtml(topic || "-")}</span>
          <span class="prof-badge">${escapeHtml(profTierLabel(tier))}</span>
          <span class="prof-badge">${escapeHtml(profCoverLabel(cover))}</span>
          ${weak ? `<span class="prof-badge weak">${escapeHtml(
              t("prof.weak", "weak"))}</span>` : ""}
          ${profForgetActionHtml(r)}
          ${evidence}</div>`;
      }).join("") + more;
      const moreBtn = document.getElementById("profMoreBtn");
      if (moreBtn) {
        moreBtn.addEventListener("click", () => {
          profShown += PROF_PAGE;
          renderProfiling();
        });
      }
    }
  }
  // --- GAPS: the retrieval gaps the loop still has to fill -------------
  const gaps = Array.isArray(d.gaps) ? d.gaps : [];
  const gapBox = document.getElementById("profGaps");
  if (gapBox) {
    gapBox.innerHTML = gaps.length ? gaps.map(r => {
      const token = String(r.token || "");
      const cov = String(r.coverage || "");
      return `<div class="prof-row">
        <span class="prof-token">${escapeHtml(token)}</span>
        <span class="prof-badge ${escapeHtml(cov)}">${escapeHtml(
          profCoverLabel(cov))}</span>
        <span class="sniff-meta">${escapeHtml(String(r.topic || "-") + " · "
          + String(Number(r.tf) || 0) + " · " + String(Number(r.days) || 0) + "d")}</span>
        <span class="prof-row-acts">
          <button class="btn tiny" type="button" data-prof-propose="${
            escapeHtml(token)}">${escapeHtml(
            t("prof.proposals", "proposals"))}</button>
        </span></div>`;
    }).join("")
      : `<div class="sniff-empty">${escapeHtml(
          t("prof.noGaps", "no retrieval gaps"))}</div>`;
  }
  // --- KNOWLEDGE: the accumulated cards ---------------------------------
  const cards = Array.isArray(d.cards) ? d.cards : [];
  const knowBox = document.getElementById("profKnow");
  if (knowBox) {
    knowBox.innerHTML = cards.length ? cards.map(c => {
      const tier = String(c.tier || "L3");
      const day = c.fetched_at ? new Date(Number(c.fetched_at) * 1000)
        .toISOString().slice(0, 10) : "";
      return `<div class="prof-row">
        <span class="prof-token">${escapeHtml(String(c.keyword || ""))}</span>
        <span class="prof-badge">${escapeHtml(profTierLabel(tier))}</span>
        <span class="prof-badge">${escapeHtml(String(c.topic || "-"))}</span>
        <span class="sniff-meta">${escapeHtml(
          String(c.domain || "") + " · " + day)}</span>
        <div class="prof-row-sub">${escapeHtml(String(c.title || ""))}</div>
        <div class="prof-row-sub">${escapeHtml(String(c.excerpt || ""))}</div>
        <span class="prof-row-acts">
          <a class="btn tiny" href="${escapeHtml(String(c.url || "#"))}"
             target="_blank" rel="noopener noreferrer">${escapeHtml(
            t("prof.open", "open"))}</a>
        </span></div>`;
    }).join("")
      : `<div class="sniff-empty">${escapeHtml(
          t("prof.noCards", "no knowledge cards yet"))}</div>`;
  }
  // --- controls ----------------------------------------------------------
  const sc = d.search || {};
  const stog = document.getElementById("profSearchToggle");
  if (stog) {
    const on = sc.enabled === true;
    stog.setAttribute("aria-pressed", String(on));
    stog.classList.toggle("primary", on);
    stog.textContent = on ? t("prof.searchOn", "on")
                           : t("prof.searchOff", "off");
  }
  const ptog = document.getElementById("profPushToggle");
  if (ptog) {
    const auto = d.push_mode === "auto";
    ptog.setAttribute("aria-pressed", String(auto));
    ptog.classList.toggle("primary", auto);
    ptog.textContent = auto ? t("prof.pushAuto", "auto")
                             : t("prof.pushPassive", "passive");
  }
  const dims = document.getElementById("profDims");
  if (dims) {
    const c = d.counts || {};
    const groups = [
      ["prof.trait", c.traits, profTraitLabel],
      ["prof.topic", c.topics, (v) => String(v)],
      ["prof.tier", c.tiers, profTierLabel],
      ["prof.coverage", c.coverage, profCoverLabel],
    ];
    dims.innerHTML = `<div class="prof-dim-cols">${groups.map(([label, map, fn]) => {
      const entries = Object.entries(map || {});
      const body = entries.length ? entries.map(([k, v]) =>
        `<div class="prof-dim-row"><span>${escapeHtml(fn(k))}</span><span>${
          escapeHtml(String(v))}</span></div>`).join("")
        : `<div class="prof-dim-row"><span>—</span><span>0</span></div>`;
      return `<div class="prof-dim-col"><h4>${escapeHtml(
        t(label, label))}</h4>${body}</div>`;
    }).join("")}</div>`;
  }
}

async function refreshProfiling() {
  try {
    const res = await fetch("/api/profiling");
    const d = res.ok ? await res.json() : null;
    if (!d || typeof d !== "object") return false;   // keep the last render
    ownProfileData = d;
    profShown = PROF_PAGE;      // a fresh read starts from the first page
  } catch (e) { return false; }     // keep the last render
  renderProfiling();
  return true;
}

/* every config write sends the WHOLE partition (the settings merge
   replaces a list but never a dict — the search/profiling partitions are
   written whole, so a stale copy can never clobber a sibling key) */
async function profCfgWrite(part, okText) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { profNote("err", t("save.needToken", "token required")); return false; }
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ mycore: part }) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { profNote("err", badTokenText()); return false; }
    if (!res.ok) {
      const details = (body.details || [body.error || "error"])
        .map(x => String(x)).join("; ");
      profNote("err", details.slice(0, 160)); return false;
    }
    await refreshProfiling();
    if (okText) profNote("ok", okText);
    return true;
  } catch (e) {
    profNote("err", String(e).slice(0, 80)); return false;
  }
}

async function profWholePartition(change) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  const block = {
    enabled: true, since: "", top_k: 100, half_life_days: 14,
    interval_s: 3600, topics: [], exclude: ["webhook_e2e*"],
    push_mode: "passive", pinned: [] };
  try {
    const doc = await fetch("/api/settings").then(r => r.json());
    const cur = ((doc.mycore || {}).profiling) || {};
    Object.keys(block).forEach(k => {
      if (cur[k] !== undefined && cur[k] !== null) block[k] = cur[k];
    });
    if (!Array.isArray(block.topics)) block.topics = [];
    if (!Array.isArray(block.pinned)) block.pinned = [];
    if (!Array.isArray(block.exclude)) block.exclude = ["webhook_e2e*"];
  } catch (e) { /* keep the defaults */ }
  Object.assign(block, change || {});
  return block;
}

async function profSearchRun() {
  const body = await profPost({ action: "search" });
  if (!body) return;
  if (body.profiling) {
    ownProfileData = body.profiling; profShown = PROF_PAGE; renderProfiling();
  }
  const rep = body.report || {};
  profNote("ok", t("prof.cardCount", "{n} card(s)")
    .replace("{n}", String(Number(rep.cards_total) || 0)));
}

async function profPropose(keyword) {
  const body = await profPost({ action: "propose", keyword: keyword });
  if (!body) return;
  const list = Array.isArray(body.proposals) ? body.proposals : [];
  if (!list.length) { profNote("err", t("prof.noGaps", "no proposals")); return; }
  // A proposal is a CLICK, not a write: the console shows what would be
  // written and asks the owner to apply it. Nothing was written yet.
  profNote("ok", t("prof.proposed",
    "proposal ready — nothing was written until you click"));
}

async function profPost(payload) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { profNote("err", t("save.needToken", "token required")); return null; }
  try {
    const res = await fetch("/api/profiling", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { profNote("err", badTokenText()); return null; }
    if (!res.ok) {
      const details = (body.details || [body.error || "error"])
        .map(x => String(x)).join("; ");
      profNote("err", details.slice(0, 140)); return null;
    }
    return body;
  } catch (e) {
    profNote("err", String(e).slice(0, 80)); return null;
  }
}

async function profAnalyze() {
  profNote("ok", t("prof.analyzing", "analyzing…"));
  const body = await profPost({ action: "analyze" });
  if (!body) return;
  if (body.profiling) {
    ownProfileData = body.profiling; profShown = PROF_PAGE; renderProfiling();
  }
  const rep = body.report || {};
  profNote("ok", t("prof.corpus", "{msgs} owner message(s) · {days} day(s)")
    .replace("{msgs}", String(Number(rep.messages_used) || 0))
    .replace("{days}", String(Number(rep.days) || 0)));
}

async function sniffSweep() {
  const body = await sniffPost({ action: "sweep" });
  if (!body) return;
  if (body.sniff) { sniffData = body.sniff; renderSniff(); }
  const rep = body.sweep || {};
  if (rep.skipped) {
    sniffNote("ok", t("sniff.skipped", "sweep skipped: {s}")
      .replace("{s}", String(rep.skipped)));
  } else if (rep.error) {
    sniffNote("err", String(rep.error).slice(0, 140));
  } else {
    const n = Number(rep.findings_new) || 0;
    sniffNote("ok", t("sniff.swept", "swept · {n} new finding(s)")
      .replace("{n}", String(n)));
  }
}

async function sniffAck(signature) {
  const body = await sniffPost({ action: "ack", signature });
  if (!body) return;
  if (body.sniff) { sniffData = body.sniff; renderSniff(); }
  sniffNote("ok", t("sniff.acked", "acknowledged"));
}

function sniffSlug(text) {
  const base = String(text || "").toLowerCase()
    .replace(/[^a-z0-9_-]+/g, "-").replace(/^-+|-+$/g, "").slice(0, 24);
  return base || "rule";
}

function sniffNextRuleId(used, seed) {
  const base = sniffSlug(seed);
  if (!used.has(base)) return base;
  let n = 2;
  while (used.has(base + "-" + n)) n += 1;
  return base + "-" + n;
}

function wireSniff() {
  const on = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", fn);
  };
  on("sniffSweep", sniffSweep);
  on("profAnalyze", profAnalyze);
  on("profSearchRun", profSearchRun);
  on("profSearchToggle", async () => {
    const sc = (ownProfileData && ownProfileData.search) || {};
    await profCfgWrite({ search: {
      enabled: !(sc.enabled === true),
      engine: String(sc.engine || "bing_rss"),
      searches_per_run: Number(sc.searches_per_run) || 5,
      fetches_per_run: Number(sc.fetches_per_run) || 10,
      daily_cap: Number(sc.daily_cap) || 20,
      interval_s: Number(sc.interval_s) || 3600,
      priority_domains: JSON.parse(JSON.stringify(sc.priority_domains || []))
    } }, t("prof.search", "SEARCH"));
  });
  on("profPushToggle", async () => {
    const cur = (ownProfileData && ownProfileData.push_mode) || "passive";
    await profCfgWrite({ profiling: await profWholePartition(
      { push_mode: cur === "auto" ? "passive" : "auto" }) },
      t("prof.push", "PUSH"));
  });
  const profView = document.getElementById("view-sniff");
  if (profView) profView.addEventListener("click", async e => {
    const prop = e.target.closest ? e.target.closest("[data-prof-propose]") : null;
    if (prop) {
      await profPropose(String(prop.dataset.profPropose || ""));
      return;
    }
    const btn = e.target.closest ? e.target.closest("[data-prof-seg]") : null;
    if (!btn) return;
    const seg = String(btn.dataset.profSeg || "");
    document.querySelectorAll("[data-prof-seg]").forEach(el => {
      el.classList.toggle("is-active", el === btn);
    });
    const kw = document.getElementById("profKeywords");
    const dm = document.getElementById("profDims");
    const gp = document.getElementById("profGaps");
    const kn = document.getElementById("profKnow");
    if (kw) kw.hidden = seg !== "keywords";
    if (dm) dm.hidden = seg !== "dims";
    if (gp) gp.hidden = seg !== "gaps";
    if (kn) kn.hidden = seg !== "know";
  });
  on("sniffPause", async () => {
    const paused = sniffData && sniffData.pause === true;
    await sniffCfgWrite(b => { b.pause = !paused; },
      paused ? t("sniff.resumed", "sweeping resumed")
             : t("sniff.pausedText", "sweeps paused — nothing is read"));
  });
  on("sniffSrcNew", () => {
    const f = document.getElementById("sniffSrcForm");
    const a = document.getElementById("sniffSrcActions");
    if (f) f.hidden = false;
    if (a) a.hidden = true;
    sniffKindRows();
  });
  on("sniffSrcCancel", () => {
    const f = document.getElementById("sniffSrcForm");
    const a = document.getElementById("sniffSrcActions");
    if (f) f.hidden = true;
    if (a) a.hidden = false;
  });
  on("sniffRuleNew", () => {
    const f = document.getElementById("sniffRuleForm");
    const a = document.getElementById("sniffRuleActions");
    if (f) f.hidden = false;
    if (a) a.hidden = true;
    sniffRuleSources();
  });
  on("sniffRuleCancel", () => {
    const f = document.getElementById("sniffRuleForm");
    const a = document.getElementById("sniffRuleActions");
    if (f) f.hidden = true;
    if (a) a.hidden = false;
  });
  const kindSel = document.getElementById("sniffSrcKind");
  if (kindSel) kindSel.addEventListener("change", sniffKindRows);
  const howtoHead = document.getElementById("sniffHowtoHead");
  if (howtoHead) howtoHead.addEventListener("click", () => {
    const box = document.getElementById("sniffHowto");
    if (!box) return;
    box.dataset.touched = "1";
    const open = box.classList.toggle("is-open");
    howtoHead.setAttribute("aria-expanded", open ? "true" : "false");
  });
  on("sniffSrcAdd", sniffAddSource);
  on("sniffRuleAdd", sniffAddRule);
  const dig = document.getElementById("sniffDigest");
  if (dig) dig.addEventListener("change", async () => {
    const n = Math.min(50, Math.max(1, Math.round(Number(dig.value) || 0)));
    dig.value = String(n);
    await sniffCfgWrite(b => { b.digest_cap = n; },
      t("sniff.digestSaved", "digest cap = {n}").replace("{n}", String(n)));
  });
  // delegated row actions: the lists are re-rendered, so the handlers live on
  // the containers and are bound exactly once
  const view = document.getElementById("view-sniff");
  if (view) view.addEventListener("click", async e => {
    const btn = e.target.closest ? e.target.closest("[data-sniff-toggle],[data-sniff-drop],[data-sniff-rule],[data-sniff-ack]") : null;
    if (!btn) return;
    if (btn.dataset.sniffAck) { await sniffAck(btn.dataset.sniffAck); return; }
    if (btn.dataset.sniffToggle) {
      const id = btn.dataset.sniffToggle;
      await sniffCfgWrite(b => {
        b.sources = b.sources.map(s => s && s.id === id
          ? { ...s, enabled: s.enabled === false } : s);
      }, t("sniff.toggled", "source updated: {id}").replace("{id}", id));
      return;
    }
    if (btn.dataset.sniffDrop) {
      const id = btn.dataset.sniffDrop;
      await sniffCfgWrite(b => {
        b.sources = b.sources.filter(s => !(s && s.id === id));
        b.rules = b.rules.filter(r => !(r && r.source === id));
      }, t("sniff.dropped", "source removed: {id}").replace("{id}", id));
      return;
    }
    if (btn.dataset.sniffRule) {
      const id = btn.dataset.sniffRule;
      await sniffCfgWrite(b => {
        b.rules = b.rules.filter(r => !(r && r.id === id));
      }, t("sniff.ruleDropped", "rule removed: {id}").replace("{id}", id));
    }
  });
}

function sniffKindRows() {
  const sel = document.getElementById("sniffSrcKind");
  const kind = sel ? sel.value : "home";
  const home = ["sniffHomeRow", "sniffHomeRow2"];
  home.forEach(id => { const el = document.getElementById(id); if (el) el.hidden = kind !== "home"; });
  const web = document.getElementById("sniffWebRow");
  if (web) web.hidden = kind !== "web";
  // mcp: the bridge NAME resolves against settings mycore.mcp — there is no
  // url and no rate cap to ask for (the lane issues no HTTP call of its own).
  // discussions (car F): no url either — the repository comes from
  // AIDOG_COMMUNITY_REPO; only an optional category slug is asked for.
  const url = document.getElementById("sniffSrcUrlRow");
  if (url) url.hidden = kind === "mcp" || kind === "discussions";
  const srv = document.getElementById("sniffSrcServerRow");
  if (srv) srv.hidden = kind !== "mcp";
  const note = document.getElementById("sniffMcpNote");
  if (note) note.hidden = kind !== "mcp";
  const discRow = document.getElementById("sniffDiscRow");
  if (discRow) discRow.hidden = kind !== "discussions";
  const discNote = document.getElementById("sniffDiscNote");
  if (discNote) discNote.hidden = kind !== "discussions";
}

async function sniffAddSource() {
  const kind = (document.getElementById("sniffSrcKind") || {}).value || "home";
  const id = ((document.getElementById("sniffSrcId") || {}).value || "").trim();
  const url = ((document.getElementById("sniffSrcUrl") || {}).value || "").trim();
  const token = ((document.getElementById("sniffSrcToken") || {}).value || "").trim();
  const ents = ((document.getElementById("sniffSrcEntities") || {}).value || "").trim();
  const rx = ((document.getElementById("sniffSrcRegex") || {}).value || "").trim();
  const server = ((document.getElementById("sniffSrcServer") || {}).value || "").trim();
  const cat = ((document.getElementById("sniffSrcCat") || {}).value || "").trim();
  // discussions (car F): id alone is enough — the category slug is optional
  // (empty = watch the whole forum), so no url is ever required.
  const need = kind === "mcp" ? server
    : kind === "discussions" ? "ok" : url;
  if (!id || !need) {
    sniffNote("err", t(kind === "mcp" ? "sniff.srcIncompleteMcp"
                       : kind === "discussions" ? "sniff.srcIncompleteDisc"
                       : "sniff.srcIncomplete",
      kind === "mcp" ? "id and bridge name are required"
      : kind === "discussions" ? "an id is required"
      : "id and url are required"));
    return;
  }
  if (kind === "discussions" && cat &&
      !/^[a-z0-9][a-z0-9-]{0,39}$/.test(cat)) {
    sniffNote("err", t("sniff.srcCatBad",
      "category must be a slug like task-hall"));
    return;
  }
  const ok = await sniffCfgWrite(b => {
    const base = kind === "mcp"
      ? { id, kind, server }
      : kind === "discussions"
      ? { id, kind, category: cat }
      : kind === "home"
      ? { id, kind, url, token,
          entities: ents ? ents.split(",").map(x => x.trim()).filter(Boolean) : ["*"] }
      : { id, kind, url, regex: rx, field: "value" };
    b.sources = b.sources.filter(s => !(s && s.id === id)).concat([{ ...base, enabled: true }]);
  }, t("sniff.srcAdded", "source added: {id}").replace("{id}", id));
  if (!ok) return;
  ["sniffSrcId", "sniffSrcUrl", "sniffSrcToken", "sniffSrcEntities", "sniffSrcRegex",
   "sniffSrcServer", "sniffSrcCat"]
    .forEach(k => { const el = document.getElementById(k); if (el) el.value = ""; });
  const f = document.getElementById("sniffSrcForm");
  const a = document.getElementById("sniffSrcActions");
  if (f) f.hidden = true;
  if (a) a.hidden = false;
}

function sniffRuleSources() {
  const sel = document.getElementById("sniffRuleSource");
  if (!sel) return;
  const srcs = sniffCfgList("sources");
  const have = Array.from(sel.options).map(o => o.value).join(",");
  const want = srcs.map(s => String(s && s.id || "")).filter(Boolean).join(",");
  if (have !== want) {
    sel.innerHTML = srcs.map(s =>
      `<option value="${escapeHtml(String(s && s.id || ""))}">` +
      `${escapeHtml(String(s && s.id || ""))}</option>`).join("");
  }
}

async function sniffAddRule() {
  const source = (document.getElementById("sniffRuleSource") || {}).value || "";
  const when = ((document.getElementById("sniffRuleWhen") || {}).value || "").trim();
  const severity = (document.getElementById("sniffRuleSeverity") || {}).value || "info";
  if (!source || !when) {
    sniffNote("err", t("sniff.ruleIncomplete", "source and condition are required"));
    return;
  }
  const ok = await sniffCfgWrite(b => {
    const used = new Set(b.rules.map(r => String(r && r.id || "")));
    const id = sniffNextRuleId(used, source + "-" + when.slice(0, 16));
    b.rules = b.rules.concat([{ id, source, when, severity, speak: false }]);
  }, t("sniff.ruleAdded", "rule added"));
  if (!ok) return;
  const w = document.getElementById("sniffRuleWhen");
  if (w) w.value = "";
  const f = document.getElementById("sniffRuleForm");
  const a = document.getElementById("sniffRuleActions");
  if (f) f.hidden = true;
  if (a) a.hidden = false;
}

function setView(name, fromUser) {
  if (!VIEWS.includes(name)) name = "overview";
  // car I Q3: under region cn the Exchange view never activates — deep
  // links, journey buttons and orchestrator jumps all resolve to Overview
  if (name === "exchange" && regionCode() === "cn") name = "overview";
  // unsaved-changes gate (owner 2026-11-13): a user leaving Settings with
  // pending edits gets the takeover prompt, never a silent drop.
  if (fromUser && currentView === "settings" && name !== "settings") {
    const dirty = dirtyCards();
    if (dirty.length) {
      pendingLeave = name;
      showUnsavedAlert(dirty);
      return;
    }
  }
  currentView = name;
  document.querySelectorAll(".view").forEach(v =>
    v.classList.toggle("is-active", v.dataset.view === name));
  document.querySelectorAll(".nav-item").forEach(b => {
    const on = b.dataset.view === name;
    b.classList.toggle("is-active", on);
    if (on) b.setAttribute("aria-current", "page");
    else b.removeAttribute("aria-current");
  });
  const head = document.querySelector("#view-" + name + " .view-head h2");
  if (head) document.title = "I'm AiDog — " + head.textContent;
  // relayout car (A version): the topbar is the page header — mirror the
  // active view's title/sub so there is exactly one H1 locus per screen
  // (the in-view .view-head stays: tests and deep links read it)
  const sub = document.querySelector("#view-" + name + " .view-sub");
  const pt = document.getElementById("pageTitle");
  const ps = document.getElementById("pageSub");
  if (pt && head) pt.textContent = head.textContent;
  if (ps && sub) ps.textContent = sub.textContent;
  if (fromUser) {
    const p = new URLSearchParams(location.search);
    p.set("view", name);
    history.replaceState(null, "", location.pathname + "?" + p.toString());
    window.scrollTo(0, 0);
  }
  // W2: the approval queue loads when the exchange view opens — on a nav
  // click (fresh data after a decision elsewhere) and on the first paint
  // (deep link / boot). A language switch only re-renders, it never refetches.
  if (name === "exchange" && (fromUser || exPlans === null)) exPlansLoad();
  // Wave 6 delta2: the gallery (X17) and the session browser (X13) lazy-load
  // with the SAME rule — first open, then only on a user nav click.
  if (name === "stream" && (fromUser || !artData)) refreshArtifacts();
  if (name === "stream" && (fromUser || !fleetData)) refreshFleet();
  if (name === "chat") chatModelOptions();   // picker follows the live model list
  if (name === "chat" && (fromUser || !sessData)) refreshSessions("");
  // delta4: the community panel fetches on first open, then only on a user
  // nav click (the server cache keeps the upstream read rate sane anyway).
  // car F: the task-hall card rides the same lazy rule (one extra read).
  if (name === "community" && (fromUser || !commData)) refreshCommunity(false);
  if (name === "community" && (fromUser || !hallData)) refreshHall(false);
  // car C: the agent-proposal queue loads when Settings opens — the same
  // lazy rule as the approval queue above
  if (name === "settings") {
    if (fromUser || !agentPlanData) refreshAgentPlans();
    if (fromUser || !fleetPlanData) refreshFleetPlans();  // P1b fleet sign-off
    if (fromUser || !recData) refreshRecovery();   // car K: recovery facts
    if (fromUser || !secData) refreshSecurity();   // car E: security check
    // car F (F3): the FRIENDS card follows the same lazy rule (the listener
    // state and the thread rows change server-side, so a poll keeps it honest)
    if (fromUser || !fedData) refreshFederation();
    wirePipeNav();   // the pipeline switch in Settings (owner ruling)
  }
  // car D: the journey card loads when Overview opens (local facts only)
  if (name === "overview" && (fromUser || !jrnData)) refreshJourney();
  // novice car: the first-run checklist reads live state when Overview opens
  // (first paint or a nav click) — the same lazy rule as the journey card.
  if (name === "overview" && (fromUser || !nbsLoaded) && !nbsDismissed())
    nbsRefresh();
  // SNIFF car: the SENSE board lazy-loads on the same rule — first open, then
  // only on a user nav click (the sweep state changes server-side anyway).
  if (name === "sniff" && (fromUser || !sniffData)) refreshSniff();
  // Need-A: the OWNER ANALYSIS section rides the SENSE board's own lazy-load
  // rule (same view, same refresh cycle).
  if (name === "sniff" && (fromUser || !ownProfileData)) refreshProfiling();
  // P-A2: the PROACTIVE card's counters/tag board ride the same lazy rule
  // (the gate writes the state file server-side, so a poll keeps it honest)
  if (name === "sniff" && (fromUser || !proData)) refreshProactive();
  // N-B: the HABITS board follows the same lazy rule (first open, then on a
  // user nav click; the timer above keeps it fresh while the view is open)
  if (name === "sniff" && (fromUser || !habData)) refreshMenu();
  // A-5: the token-economy board follows the same rule (process-local
  // counters, so a poll is what keeps the number honest while the view is open)
  if (name === "sniff") refreshTokenecon();
  // PIPELINE car: the acquisition board lazy-loads on the same rule — first
  // open, then only on a user nav click (the stages change server-side).
  if (name === "pipeline" && (fromUser || !pipeData)) refreshPipeline();
}

/* ======================== PIPELINE car: acquisition pipeline ==============
   Owner concept (2026-11-09): acquire customers automatically. This view is the
   honest half of that ask — the six stages read GET /api/pipeline (our own
   state), and the ONLY path to the wire is the owner's own click:
     APPROVE  -> POST {action:"draft.approve"}
     SEND     -> POST {action:"draft.send"}      (server re-checks every gate)
   No counter here is invented: counts come from server records, and a stage
   with nothing recorded renders the honest empty state, never a cheerful zero.
   Controls write the `pipeline` settings partition through POST /api/settings
   (the same Bearer path every other card uses). */
let pipeData = null;    // GET /api/pipeline payload (null = never loaded)
let pipeCfg = null;     // the stored `pipeline` settings partition

function pipeNote(kind, text) {
  const el = document.getElementById("pipeMsg");
  if (!el) return;
  el.textContent = text || "";
  el.dataset.kind = kind || "";
}

async function refreshPipeline() {
  try {
    pipeData = await fetch("/api/pipeline").then(r => r.json());
  } catch (e) { /* keep the last render */ }
  if (!pipeCfg) await pipeCfgRefresh();
  renderPipeline();
}

async function pipeCfgRefresh() {
  try {
    const doc = await fetch("/api/settings").then(r => r.json());
    settings = Object.assign(settings, doc);
    pipeCfg = settings.pipeline || {};
  } catch (e) { pipeCfg = pipeCfg || {}; }
  applyPipeNav();
  return pipeCfg;
}

function pipeAge(ts) {
  const n = Number(ts) || 0;
  if (!n) return "—";
  const sec = Math.max(0, (Date.now() / 1000) - n);
  if (sec < 60) return Math.round(sec) + "s";
  if (sec < 3600) return Math.round(sec / 60) + "m";
  if (sec < 86400) return Math.round(sec / 3600) + "h";
  return Math.round(sec / 86400) + "d";
}

function pipeBadge(status) {
  const map = {
    new: "adv-info", qualified: "adv-info", drafted: "adv-warn",
    contacted: "", replied: "adv-warn", suppressed: "adv-urgent",
    skipped: "", draft: "adv-warn", approved: "adv-info",
    rejected: "", sent: "", failed: "adv-urgent",
    opt_out: "adv-urgent", interested: "adv-info", question: "adv-warn",
    other: ""
  };
  const cls = map[String(status)] === undefined ? "" : map[String(status)];
  const label = t("pipe.st." + String(status), String(status));
  return `<span class="chip ${cls}">${escapeHtml(label)}</span>`;
}

function renderPipeline() {
  if (!pipeData) return;
  const d = pipeData;
  if (d.ok === false) {                       // honest unreadable state
    pipeNote("err", String(d.note || t("pipe.unavailable", "pipeline unavailable")));
  }
  const counts = d.counts || {};
  const kill = document.getElementById("pipeKill");
  if (kill) {
    kill.setAttribute("aria-pressed", d.enabled === true ? "true" : "false");
    kill.textContent = d.enabled === true
      ? t("pipe.killOff", "PAUSE") : t("pipe.killOn", "TURN ON");
  }
  const off = document.getElementById("pipeOff");
  if (off) off.hidden = d.enabled === true;

  // --- the stage rail -----------------------------------------------------
  const rail = document.getElementById("pipeStages");
  if (rail) {
    const stages = [
      ["source", counts.leads || 0],
      ["qualify", counts.qualified || 0],
      ["draft", counts.drafted || 0],
      ["approve", counts.approved || 0],
      ["send", counts.sends_today || 0],
      ["track", counts.replies || 0]
    ];
    rail.innerHTML = stages.map(([key, n], i) => `<div class="pipe-stage">
      <span class="pipe-stage-name">${escapeHtml(t("pipe.stage." + key, key))}</span>
      <span class="pipe-stage-n">${Number(n) || 0}</span>
      ${i < stages.length - 1 ? '<span class="pipe-stage-arrow" aria-hidden="true">→</span>' : ""}
    </div>`).join("");
  }

  // --- the send gate, stated with its facts -------------------------------
  const gate = document.getElementById("pipeGate");
  if (gate) {
    const route = d.email_route || {};
    const bits = [];
    if (d.enabled !== true) bits.push(t("pipe.gate.off", "pipeline off — nothing can send"));
    if (route.enabled !== true) bits.push(t("pipe.gate.routeOff", "email route disabled in settings"));
    else if (route.configured !== true) bits.push(t("pipe.gate.routeCfg",
      "email route not configured ({why})").replace("{why}", String(route.note || "—")));
    if (d.physical_address_set !== true) bits.push(t("pipe.gate.address",
      "postal address missing — a send is refused (CAN-SPAM)"));
    bits.push(t("pipe.gate.cap", "{n} of {cap} sent today")
      .replace("{n}", String(counts.sends_today || 0))
      .replace("{cap}", String(d.daily_cap || 0)));
    gate.hidden = false;
    gate.textContent = bits.join(" · ");
  }

  // --- leads -------------------------------------------------------------
  const leads = Array.isArray(d.leads) ? d.leads : [];
  const leadCount = document.getElementById("pipeLeadCount");
  if (leadCount) leadCount.textContent = String(Number(counts.leads) || 0);
  const leadBox = document.getElementById("pipeLeads");
  if (leadBox) {
    leadBox.innerHTML = leads.length ? leads.map(l => {
      const id = String(l.id || "");
      const score = (l.score === null || l.score === undefined)
        ? "—" : String(l.score);
      const addr = l.email ? escapeHtml(String(l.email))
        : `<span class="pipe-dim">${escapeHtml(t("pipe.noAddress", "no address"))}</span>`;
      const why = l.reason ? `<div class="pipe-why">${escapeHtml(String(l.reason))}</div>` : "";
      const sig = l.signal ? `<div class="pipe-sig">${escapeHtml(String(l.signal))}</div>` : "";
      return `<div class="pipe-row">
        <div class="pipe-row-main">
          <span class="pipe-id">${escapeHtml(id)}</span>
          <span class="pipe-name">${escapeHtml(String(l.name || "—"))}</span>
          ${pipeBadge(l.status)}
          <span class="pipe-score" title="${escapeHtml(String(l.reason || ""))}">${escapeHtml(score)}</span>
          <span class="pipe-addr">${addr}</span>
          <span class="pipe-src">${escapeHtml(String(l.source || ""))}</span>
        </div>${sig}${why}
      </div>`;
    }).join("")
      : `<div class="sniff-empty">${escapeHtml(t("pipe.leadsEmpty",
          "no leads yet — add one, paste a list, or read your own forum"))}</div>`;
  }

  // --- approval queue ----------------------------------------------------
  const drafts = Array.isArray(d.drafts) ? d.drafts : [];
  const draftCount = document.getElementById("pipeDraftCount");
  if (draftCount) draftCount.textContent = String(
    (Number(counts.drafted) || 0) + (Number(counts.approved) || 0));
  const draftBox = document.getElementById("pipeDrafts");
  // The drafting brain's own meter: how many model drafts today and what
  // they cost. An incomplete usage reads '?', never a made-up number.
  const meter = (d && d.brain_metering) || null;
  const meterBox = document.getElementById("pipeBrainMeter");
  if (meterBox) {
    if (meter && Number(meter.drafts || 0) > 0) {
      meterBox.hidden = false;
      const tok = meter.tokens === null || meter.tokens === undefined
        ? "?" : String(meter.tokens);
      meterBox.textContent = t("pipe.brainMeter",
        "model brain today: {d} draft(s) · {t} tokens · cap {c}")
        .replace("{d}", String(meter.drafts)).replace("{t}", tok)
        .replace("{c}", String(d.model_drafts_per_day ?? 0));
    } else {
      meterBox.hidden = true;
      meterBox.textContent = "";
    }
  }
  if (draftBox) {
    const live = drafts.filter(x => ["draft", "approved", "failed"].includes(String(x.status)));
    draftBox.innerHTML = live.length ? live.map(x => {
      const id = String(x.id || "");
      const status = String(x.status || "");
      const canSend = status === "approved" || status === "failed";
      const body = String(x.body || "");
      const brain = String(x.brain || "template");
      const brainNote = brain === "model"
        ? `<span class="pipe-dim">${escapeHtml(t("pipe.brainModel",
            "model brain"))}${x.usage && typeof x.usage.total_tokens === "number"
            ? ` · ${escapeHtml(t("pipe.brainTokens", "{n} tokens").replace("{n}",
                String(x.usage.total_tokens)))}` : ""}</span>`
        : (brain === "template" ? "" : `<span class="pipe-dim">${escapeHtml(t(
            "pipe.brainTemplate", "template"))} — ${escapeHtml(brain)}</span>`);
      return `<div class="pipe-draft" data-draft="${escapeHtml(id)}">
        <div class="pipe-row-main">
          <span class="pipe-id">${escapeHtml(id)}</span>
          ${pipeBadge(status)}
          <span class="pipe-who">${escapeHtml(String(x.subject || ""))}</span>
          ${brainNote}
          ${x.edited ? `<span class="pipe-dim">${escapeHtml(t("pipe.edited", "edited"))}</span>` : ""}
        </div>
        <textarea class="pipe-body" rows="4" data-draft-body="${escapeHtml(id)}">${escapeHtml(body)}</textarea>
        <input class="pipe-subj" type="text" maxlength="140" value="${escapeHtml(String(x.subject || ""))}"
               data-draft-subject="${escapeHtml(id)}" aria-label="${escapeHtml(t("pipe.subject", "Subject"))}">
        <div class="ctl-actions">
          <button class="btn tiny" type="button" data-pipe="draft-save" data-id="${escapeHtml(id)}">${escapeHtml(t("pipe.save", "SAVE"))}</button>
          ${canSend ? `<button class="btn tiny primary" type="button" data-pipe="draft-send" data-id="${escapeHtml(id)}">${escapeHtml(t("pipe.send", "SEND"))}</button>`
            : `<button class="btn tiny primary" type="button" data-pipe="draft-approve" data-id="${escapeHtml(id)}">${escapeHtml(t("pipe.approve", "APPROVE"))}</button>`}
          <button class="btn tiny" type="button" data-pipe="draft-reject" data-id="${escapeHtml(id)}">${escapeHtml(t("pipe.reject", "REJECT"))}</button>
        </div>
        ${x.error ? `<div class="sniff-err">${escapeHtml(String(x.error))}</div>` : ""}
      </div>`;
    }).join("")
      : `<div class="sniff-empty">${escapeHtml(t("pipe.draftsEmpty",
          "nothing waiting — draft for every qualified lead with an address"))}</div>`;
  }

  // --- replies -----------------------------------------------------------
  const replies = Array.isArray(d.replies) ? d.replies : [];
  const replyCount = document.getElementById("pipeReplyCount");
  if (replyCount) replyCount.textContent = String(Number(counts.replies) || 0);
  const replyBox = document.getElementById("pipeReplies");
  if (replyBox) {
    replyBox.innerHTML = replies.length ? replies.map(r => {
      const id = String(r.id || "");
      return `<div class="pipe-row">
        <div class="pipe-row-main">
          <span class="pipe-id">${escapeHtml(id)}</span>
          ${pipeBadge(r.cls)}
          <span class="pipe-addr">${escapeHtml(String(r.from || ""))}</span>
          <span class="pipe-when">${escapeHtml(pipeAge(r.ts))}</span>
        </div>
        <div class="pipe-sig">${escapeHtml(String(r.subject || ""))}</div>
        <div class="pipe-why">${escapeHtml(String(r.excerpt || ""))}</div>
        ${r.handled ? `<span class="pipe-dim">${escapeHtml(t("pipe.handled", "reviewed"))}</span>`
          : `<div class="ctl-actions"><button class="btn tiny" type="button" data-pipe="reply-handle" data-id="${escapeHtml(id)}">${escapeHtml(t("pipe.markReviewed", "MARK REVIEWED"))}</button></div>`}
      </div>`;
    }).join("")
      : `<div class="sniff-empty">${escapeHtml(t("pipe.repliesEmpty",
          "no replies yet — inbound mail from a known lead lands here, classified, never auto-answered"))}</div>`;
  }

  // --- live feed ---------------------------------------------------------
  const events = Array.isArray(d.events) ? d.events : [];
  const evBox = document.getElementById("pipeEvents");
  if (evBox) {
    evBox.innerHTML = events.length ? events.map(e => `<div class="pipe-event">
      <span class="pipe-when">${escapeHtml(pipeAge(e.ts))}</span>
      <span class="pipe-stage-tag">${escapeHtml(t("pipe.stage." + String(e.stage), String(e.stage)))}</span>
      <span class="pipe-id">${escapeHtml(String(e.lead || ""))}</span>
      <span class="pipe-ev">${escapeHtml(String(e.note || ""))}</span>
    </div>`).join("")
      : `<div class="sniff-empty">${escapeHtml(t("pipe.eventsEmpty",
          "nothing recorded yet — the feed updates as stages run"))}</div>`;
  }

  renderPipeControls();
}

function renderPipeControls() {
  const cfg = pipeCfg || {};
  const d = pipeData || {};
  const set = (id, value) => { const el = document.getElementById(id); if (el) el.value = value; };
  const chk = (id, on) => { const el = document.getElementById(id); if (el) el.checked = on === true; };
  chk("pipeEnabled", d.enabled === true);
  chk("pipeAuto", d.auto_source === true);
  set("pipeInterval", String(Number(d.interval_min) || 60));
  set("pipeCap", String(Number(d.daily_cap) || 5));
  set("pipeFromName", String(d.from_name || cfg.from_name || ""));
  set("pipeAddress", String(cfg.physical_address || ""));
  set("pipeOptOut", String(cfg.opt_out_note || ""));
  set("pipeDrafting", cfg.drafting === "model" ? "model" : "template");
  set("pipeModelCap", String(Number(cfg.model_drafts_per_day) || 0));
}

async function pipePost(payload, okText) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { pipeNote("err", t("save.needToken", "token required")); return null; }
  try {
    const res = await fetch("/api/pipeline", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify(payload) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { pipeNote("err", badTokenText()); return null; }
    if (!res.ok) {
      const details = (body.details || [body.error || "error"])
        .map(x => String(x)).join("; ");
      pipeNote("err", details.slice(0, 160)); return null;
    }
    if (body.pipeline) pipeData = body.pipeline;
    renderPipeline();
    if (body.send && body.send.ok === false && body.send.reason) {
      pipeNote("err", String(body.send.reason).slice(0, 160));
    } else if (okText) {
      pipeNote("ok", okText);
    }
    return body;
  } catch (e) {
    pipeNote("err", String(e).slice(0, 80));
    return null;
  }
}

/* Owner ruling 2026-11-20: the acquisition pipeline is a SETTINGS switch.
 * The left-nav entry appears only while the pipeline is enabled (off by
 * default). A deep link still lands — the same rule the Exchange nav
 * follows — and only a visible -> hidden FLIP walks the user off the
 * view. */
let pipeNavWasVisible = null;

function applyPipeNav() {
  const item = document.querySelector('.nav-item[data-view="pipeline"]');
  const next = !!(pipeCfg && pipeCfg.enabled === true);
  if (item) item.classList.toggle("is-hidden", !next);
  const box = document.getElementById("pipeNavEnabled");
  if (box && box.checked !== next) box.checked = next;
  if (pipeNavWasVisible === true && !next && currentView === "pipeline") {
    setView("overview", true);
  }
  pipeNavWasVisible = next;
}

function wirePipeNav() {
  const box = document.getElementById("pipeNavEnabled");
  if (box && !box.dataset.wired) {
    box.dataset.wired = "1";
    box.addEventListener("change", async () => {
      const want = box.checked === true;
      const ok = await pipeCfgWrite(b => { b.enabled = want; },
        t("pipe.saved", "{what} saved").replace("{what}",
          t("pipe.enabled", "Pipeline on")));
      applyPipeNav();
      if (!ok) return;
    });
  }
  applyPipeNav();
}

async function pipeCfgWrite(mutate, okText) {
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { pipeNote("err", t("save.needToken", "token required")); return false; }
  await pipeCfgRefresh();
  const block = Object.assign({}, pipeCfg || {});
  mutate(block);
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ pipeline: block }) });
    const body = await res.json().catch(() => ({}));
    if (!res.ok) {
      const details = (body.details || [body.error || "error"])
        .map(x => String(x)).join("; ");
      pipeNote("err", details.slice(0, 160));
      return false;
    }
    pipeCfg = block;
    await refreshPipeline();
    if (okText) pipeNote("ok", okText);
    return true;
  } catch (e) {
    pipeNote("err", String(e).slice(0, 80));
    return false;
  }
}

function wirePipeline() {
  const on = (id, fn) => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("click", fn);
  };
  on("pipeRun", async () => {
    const body = await pipePost({ action: "run" }, t("pipe.ran", "one pass done — nothing was sent"));
    if (!body) return;
    const rep = body.report || {};
    if (rep.ok === false) pipeNote("err", String(rep.reason || "off"));
  });
  on("pipeKill", async () => {
    const on_ = pipeData && pipeData.enabled === true;
    await pipeCfgWrite(b => { b.enabled = !on_; },
      on_ ? t("pipe.offText", "pipeline paused — nothing runs, nothing sends")
          : t("pipe.onText", "pipeline on — sourcing, qualifying and drafting only"));
  });
  on("pipeSource", async () => {
    const body = await pipePost({ action: "source.discussions" },
      t("pipe.sourced", "forum read done"));
    const rep = (body && body.report) || {};
    if (rep.available === false && rep.note) pipeNote("err", String(rep.note));
  });
  on("pipeLeadNew", () => {
    document.getElementById("pipeLeadForm").hidden = false;
    document.getElementById("pipeLeadActions").hidden = true;
  });
  on("pipeLeadCancel", () => {
    document.getElementById("pipeLeadForm").hidden = true;
    document.getElementById("pipeLeadActions").hidden = false;
  });
  on("pipeImportNew", () => {
    document.getElementById("pipeImportForm").hidden = false;
    document.getElementById("pipeLeadActions").hidden = true;
  });
  on("pipeImportCancel", () => {
    document.getElementById("pipeImportForm").hidden = true;
    document.getElementById("pipeLeadActions").hidden = false;
  });
  on("pipeLeadAdd", async () => {
    const val = id => { const el = document.getElementById(id); return el ? el.value.trim() : ""; };
    const body = await pipePost({ action: "lead.add", name: val("pipeName"),
      email: val("pipeEmail"), org: val("pipeOrg"), signal: val("pipeSignal") },
      t("pipe.leadAdded", "lead added"));
    if (!body) return;
    ["pipeName", "pipeEmail", "pipeOrg", "pipeSignal"].forEach(id => {
      const el = document.getElementById(id); if (el) el.value = "";
    });
    document.getElementById("pipeLeadForm").hidden = true;
    document.getElementById("pipeLeadActions").hidden = false;
  });
  on("pipeImportAdd", async () => {
    const el = document.getElementById("pipeImportText");
    const text = el ? el.value : "";
    if (!text.trim()) { pipeNote("err", t("pipe.importEmpty", "nothing to import")); return; }
    const body = await pipePost({ action: "lead.import", text },
      t("pipe.imported", "import finished"));
    if (!body) return;
    const rep = body.report || {};
    if (el) el.value = "";
    pipeNote(rep.errors && rep.errors.length ? "err" : "ok",
      t("pipe.importResult", "imported {n}, refused {m}")
        .replace("{n}", String(rep.added || 0))
        .replace("{m}", String((rep.errors || []).length)));
    document.getElementById("pipeImportForm").hidden = true;
    document.getElementById("pipeLeadActions").hidden = false;
  });
  const howtoHead = document.getElementById("pipeHowtoHead");
  if (howtoHead) howtoHead.addEventListener("click", () => {
    const box = document.getElementById("pipeHowto");
    if (!box) return;
    box.dataset.touched = "1";
    const open = box.classList.toggle("is-open");
    howtoHead.setAttribute("aria-expanded", open ? "true" : "false");
  });
  // the controls card: one write per changed field (the card is the policy)
  const num = (id, lo, hi, key, label) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("change", async () => {
      const n = Math.min(hi, Math.max(lo, Math.round(Number(el.value) || lo)));
      el.value = String(n);
      await pipeCfgWrite(b => { b[key] = n; },
        t("pipe.saved", "{what} saved").replace("{what}", label));
    });
  };
  num("pipeInterval", 5, 1440, "interval_min", t("pipe.interval", "Interval"));
  num("pipeCap", 1, 50, "daily_cap", t("pipe.cap", "Daily cap"));
  const chk = (id, key, label) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("change", async () => {
      await pipeCfgWrite(b => { b[key] = el.checked === true; },
        t("pipe.saved", "{what} saved").replace("{what}", label));
      applyPipeNav();   // the nav entry follows the same switch
    });
  };
  chk("pipeEnabled", "enabled", t("pipe.enabled", "Pipeline on"));
  chk("pipeAuto", "auto_source", t("pipe.auto", "Automatic forum read"));
  const text = (id, key, label) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.addEventListener("change", async () => {
      const val = el.value.trim();
      await pipeCfgWrite(b => { b[key] = val; },
        t("pipe.saved", "{what} saved").replace("{what}", label));
    });
  };
  text("pipeFromName", "from_name", t("pipe.fromName", "Signature"));
  text("pipeAddress", "physical_address", t("pipe.address", "Postal address"));
  text("pipeOptOut", "opt_out_note", t("pipe.optOut", "Opt-out line"));
  // The drafting brain: a select (not a checkbox) because the third option
  // does not exist yet — "template" and "model" are the only modes.
  const drafting = document.getElementById("pipeDrafting");
  if (drafting) {
    drafting.addEventListener("change", async () => {
      const val = drafting.value === "model" ? "model" : "template";
      await pipeCfgWrite(b => { b.drafting = val; },
        t("pipe.saved", "{what} saved").replace("{what}",
          t("pipe.drafting", "Drafting")));
    });
  }
  num("pipeModelCap", 0, 50, "model_drafts_per_day",
    t("pipe.modelCap", "Model drafts per day"));
  // delegated row actions (the lists re-render, so the handlers bind once)
  const view = document.getElementById("view-pipeline");
  if (view) view.addEventListener("click", async e => {
    const btn = e.target.closest ? e.target.closest("[data-pipe]") : null;
    if (!btn) return;
    const id = btn.dataset.id || "";
    const act = btn.dataset.pipe;
    if (act === "draft-save") {
      const box = document.querySelector(`[data-draft-body="${id}"]`);
      const subj = document.querySelector(`[data-draft-subject="${id}"]`);
      await pipePost({ action: "draft.edit", id,
        body: box ? box.value : undefined,
        subject: subj ? subj.value : undefined },
        t("pipe.draftSaved", "draft saved"));
      return;
    }
    if (act === "draft-approve") {
      await pipePost({ action: "draft.approve", id },
        t("pipe.approved", "approved — press SEND when you are ready"));
      return;
    }
    if (act === "draft-send") {
      const body = await pipePost({ action: "draft.send", id }, "");
      if (body && body.send && body.send.ok === true) {
        pipeNote("ok", t("pipe.sent", "sent — one message, after your click"));
      }
      return;
    }
    if (act === "draft-reject") {
      await pipePost({ action: "draft.reject", id },
        t("pipe.rejected", "rejected — nothing was sent"));
      return;
    }
    if (act === "reply-handle") {
      await pipePost({ action: "reply.handle", id },
        t("pipe.replyHandled", "marked reviewed"));
    }
  });
}

/* --------------------------------------------------------- topbar height -- */
/* the sticky rail starts right under the sticky topbar: measure it once and
   on every resize so wrapped chips never overlap the nav */
const topbarEl = document.querySelector(".topbar");
function syncTopbarHeight() {
  if (!topbarEl) return;
  document.documentElement.style.setProperty("--topbar-h", topbarEl.offsetHeight + "px");
}
window.addEventListener("resize", syncTopbarHeight);
syncTopbarHeight();

/* ------------------------------------------------------------------ wire -- */
document.getElementById("langBtn").addEventListener("click", () => {
  const next = document.documentElement.lang === "en" ? "zh" : "en";
  localStorage.setItem(LANG_KEY, next);
  loadLang(next);
});
/* Car HUB-9: the desktop shell opens this page in ITS OWN window (same
   origin, same token), so the console owes the person a way back. The
   bridge is the only proof the page is inside the shell — a plain browser
   keeps the button hidden and the tab order unchanged. */
const backWinEl = document.getElementById("backToWindow");
if (backWinEl && window.aidogShell && window.aidogShell.isElectron) {
  backWinEl.hidden = false;
  backWinEl.addEventListener("click", () => { location.assign("/app"); });
}
document.querySelectorAll(".nav-item").forEach(btn => {
  btn.addEventListener("click", () => setView(btn.dataset.view, true));
});
/* delta4: community panel — manual refresh busts the server's 600s cache,
   the category select just re-filters the payload already in memory. */
const commRefreshEl = document.getElementById("commRefresh");
if (commRefreshEl) {
  commRefreshEl.addEventListener("click", async () => {
    await refreshCommunity(true);   // busts + refetches the full list once
    refreshHall(false);             // served from that fresh cache (0 extra reads)
  });
}
const commCatEl = document.getElementById("commCat");
if (commCatEl) {
  commCatEl.addEventListener("change", async e => {
    commCat = e.target.value || "";
    // car F: a known category slug is filtered SERVER-side (correct at any
    // post count); an unknown name keeps the legacy in-memory filter.
    const slug = commSlugFor(commCat);
    if (commCat && slug && slug !== commScope) {
      await refreshCommunity(false, slug);
    } else if (!commCat && commScope) {
      await refreshCommunity(false, "");   // back to the full list
    } else {
      renderCommunity();
    }
  });
}
/* SNIFF car: the SENSE board wires once — the row actions are delegated and
   the two composer forms toggle their own visibility. */
wireSniff();
/* PIPELINE car: the acquisition board wires once; actions are delegated and a
   reload of the poller re-renders the same DOM nodes. */
wirePipeline();
document.getElementById("soundToggle").addEventListener("click", e => {
  const b = e.currentTarget;
  b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") !== "true");
  settings.sound = b.getAttribute("aria-pressed") === "true";
  renderVoice();
  beep(660, 0.05);
});
const voiceVolEl = document.getElementById("voiceVol");
if (voiceVolEl) voiceVolEl.addEventListener("input", e => {
  settings.voice_volume = parseInt(e.target.value, 10) || 0;
});
/* Car A2 (port standard): the console-port editor. The read face paints the
   RUNNING port + its source from GET /api/console (no token needed — a loopback
   status surface); the write is Bearer-gated and pins web/port.local, answering
   restart_required so the note can tell the operator the truth (the console
   never re-binds mid-response). An env override (source=env) disables the
   editor because the server refuses that write with 409. */
/* Novice recovery (owner ask 2026-11-01): the install folder rides the
   loopback /api/console facts — every 401 hint names WHERE to run the
   grep, and the Access card always shows the folder. Fail-soft: a missing
   fact keeps the old generic text and hides the line. */
let consoleRepo = "";

function badTokenText() {
  const rec = tokenRecipe();
  const file = secretFilePath();
  const where = rec && rec.folder ? String(rec.folder)
    : (consoleRepo || "");
  const how = rec && String(rec.store || "") !== "plain"
    ? t("save.badTokenHow2", "read it with the console's own tool — the Access card has the exact command")
    : t("save.badTokenHow", "read the WEB_TOKEN= line in that file");
  return t("save.badToken", "401 · unauthorized")
    + (where ? "  ·  " + where : "")
    + (file ? "  ·  " + file : "")
    + (where || file ? "  ·  " + how : "");
}

function paintInstallFolder() {
  const el = document.getElementById("accessInstall");
  if (!el) return;
  if (!consoleRepo) { el.hidden = true; return; }
  el.hidden = false;
  el.textContent = t("ctl.installFolder", "Install folder") + ": " + consoleRepo;
}

async function loadPortStatus() {
  const input = document.getElementById("portInput");
  const state = document.getElementById("portState");
  if (!input || !state) return;
  try {
    const doc = await fetch("/api/console").then(r => r.json());
    consoleRepo = String(doc.repo || "");
    paintInstallFolder();
    paintAccessGet();          // car HUB-8: the recipe needs the folder
    input.value = String(doc.port || "");
    const src = { env: t("port.srcEnv", "env override"),
                  file: t("port.srcFile", "pinned"),
                  default: t("port.srcDefault", "default") }[doc.source] || doc.source;
    state.className = "save-state";
    state.textContent = src;
    input.disabled = doc.source === "env";
    const btn = document.getElementById("portSaveBtn");
    if (btn) btn.disabled = doc.source === "env";
  } catch (e) { /* fail-soft: keep the last paint */ }
}
async function savePort() {
  const input = document.getElementById("portInput");
  const state = document.getElementById("portState");
  const btn = document.getElementById("portSaveBtn");
  if (!input || !state) return;
  const port = parseInt(input.value, 10);
  // car B (#17): the same range the server enforces, checked first — instant
  // feedback, no round trip; the server stays the authority (bind probe,
  // env-override refusal, atomic pin).
  if (!Number.isInteger(port) || port < 1024 || port > 65535) {
    state.className = "save-state err";
    state.textContent = t("save.badPort",
      "port must be a whole number 1024–65535");
    return;
  }
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) { state.className = "save-state err";
    state.textContent = t("save.needToken", "token required"); return; }
  if (btn) btn.disabled = true;
  state.className = "save-state";
  state.textContent = t("port.saving", "saving…");
  try {
    const res = await fetch("/api/console/port", { method: "POST",
      headers: { "Content-Type": "application/json", "Authorization": "Bearer " + token },
      body: JSON.stringify({ port }) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) { state.className = "save-state err";
      state.textContent = badTokenText(); return; }
    if (!res.ok) { state.className = "save-state err";
      state.textContent = (body.details || [body.error || "error"]).join("; ").slice(0, 120); return; }
    state.className = "save-state";
    state.textContent = body.restart_required
      ? t("port.restarted", "saved — restart the console (boot_services.sh) to bind the new port")
      : t("port.same", "already the running port");
  } catch (e) { state.className = "save-state err";
    state.textContent = t("save.netErr", "network error"); }
  finally { if (btn) btn.disabled = false; }
}
loadPortStatus();
wireAccessGet();          // car HUB-8: the copy buttons on the lost-key recipe
const portSaveBtnEl = document.getElementById("portSaveBtn");
if (portSaveBtnEl) portSaveBtnEl.addEventListener("click", savePort);
const voiceOrbEl = document.getElementById("voiceOrb");
if (voiceOrbEl) voiceOrbEl.addEventListener("click", () => armVoice());
document.getElementById("saveBtn").addEventListener("click", saveSettings);
/* car 7 (D11): the leash buttons — STOP aborts the running turn, PAUSE /
   RESUME flips the fail-closed switch (absent element = no-op). */
const ctlStopBtnEl = document.getElementById("ctlStopBtn");
if (ctlStopBtnEl) ctlStopBtnEl.addEventListener("click", () => postControl("stop"));
const ctlPauseBtnEl = document.getElementById("ctlPauseBtn");
if (ctlPauseBtnEl) ctlPauseBtnEl.addEventListener("click", () =>
  postControl(controlData && controlData.paused ? "resume" : "pause"));
/* --- car B2: schedule editor + cap editor + system card wiring (all
       guarded: an absent element is a no-op, never a page error) --- */
const evoEnabledEl = document.getElementById("evoEnabled");
if (evoEnabledEl) evoEnabledEl.addEventListener("click", e => {
  const b = e.currentTarget;
  b.setAttribute("aria-pressed", b.getAttribute("aria-pressed") !== "true");
});
const evoSaveBtnEl = document.getElementById("evoSaveBtn");
if (evoSaveBtnEl) evoSaveBtnEl.addEventListener("click", evoSave);
["evoEnabled", "evoDailyAt", "evoWeeklyDay", "evoMonthlyDay"].forEach(id => {
  const el = document.getElementById(id);
  if (el) {
    el.addEventListener("input", evoCrossCheck);
    el.addEventListener("change", evoCrossCheck);
  }
});
const exCapSaveBtnEl = document.getElementById("exCapSaveBtn");
if (exCapSaveBtnEl) exCapSaveBtnEl.addEventListener("click", exCapSave);
/* --- car B1: dirty tracking for the new blocks (delegated on the containers,
       so rows rendered later are covered too). Programmatic fills at boot
       fire no events, so only a real edit raises a flag. --- */
["usageMetricsUrl", "usagePricingCfg", "usageLogDir"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => { usageDirty = true; });
});
["mycContextDirs", "mycMcp", "mycShell", "subParInput", "subItersInput"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => {
    mycDirty = true; mycRestartDirty = true;
  });
});
["mycUpstreams", "mycModels", "mycBudget", "mycPrune", "mycEffort", "mycTimeout", "mycMaxTokens"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => { mycDirty = true; });
});
// v0.5.55 gateway knobs: select fires change, number inputs fire input
["mycMaxRpm", "mycMaxTpm"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("input", () => { mycDirty = true; });
});
const rotEl = document.getElementById("mycRotation");
if (rotEl) rotEl.addEventListener("change", () => { mycDirty = true; });
const epAddBtnEl = document.getElementById("epAddBtn");
if (epAddBtnEl) epAddBtnEl.addEventListener("click", () => {
  epRows.push({ url: "", model: "", keys: [] });
  epDirty = true; epSetMsg(""); renderEndpoints();
  const rows = document.querySelectorAll("#epList .ep-row");
  const last = rows[rows.length - 1];
  const firstInput = last && last.querySelector("input.ep-url");
  if (firstInput) firstInput.focus();
});
const epKeysBtnEl = document.getElementById("epSaveChk");
if (epKeysBtnEl) epKeysBtnEl.addEventListener("click", epToggleKeys);
const prTextEl = document.getElementById("usageModelPricing");
if (prTextEl) prTextEl.addEventListener("input", () => { usageDirty = true; });
const toolsOffEl = document.getElementById("toolsOffList");
if (toolsOffEl) toolsOffEl.addEventListener("change", () => { toolsDirty = true; });
const chanListEl = document.getElementById("chanList");
if (chanListEl) {
  chanListEl.addEventListener("input", () => { chanDirty = true; });
  chanListEl.addEventListener("change", () => { chanDirty = true; });
}
const chanBridgeCardEl = document.getElementById("chanBridgeCard");
if (chanBridgeCardEl) {
  chanBridgeCardEl.addEventListener("click", onBridgeClick);
  chanBridgeCardEl.addEventListener("input", () => { chanBridgeDirty = true; });
}
const hookListEl = document.getElementById("hookList");
if (hookListEl) hookListEl.addEventListener("input", e => {
  const blk = e.target && e.target.closest ? e.target.closest("[data-hook-event]") : null;
  if (blk) { hookDirty.add(blk.dataset.hookEvent); updateHookCount(blk); }
});
wireCredList();
/* --- activation & operations car (0.5.40): every listener is guarded so an
       absent element is a no-op, never a page error --- */
const actRecheckEl = document.getElementById("actRecheck");
if (actRecheckEl) actRecheckEl.addEventListener("click", refreshSetup);
/* green-build first run: two plain exits — to the Model card, or out of the way */
const frGoEl = document.getElementById("frGo");
if (frGoEl) frGoEl.addEventListener("click", () => actFix("model_endpoint"));
/* Car T-1: the key step is a real step now — one click, then the strip's lead
   switches to the model step on its own (paintFirstRun follows /api/setup). */
const frCreateEl = document.getElementById("frCreate");
if (frCreateEl) frCreateEl.addEventListener("click", createConsoleToken);
const tokenCreateBtnEl = document.getElementById("tokenCreateBtn");
if (tokenCreateBtnEl) tokenCreateBtnEl.addEventListener("click", createConsoleToken);
const frSkipEl = document.getElementById("frSkip");
if (frSkipEl) frSkipEl.addEventListener("click", () => {
  const strip = document.getElementById("frStrip");
  if (strip) strip.hidden = true;
  setView("overview", true);
});
const actListEl = document.getElementById("actList");
if (actListEl) actListEl.addEventListener("click", e => {
  const btn = e.target.closest("[data-act-fix]");
  if (btn) actFix(btn.dataset.actFix);
});
/* car C: the plan card's APPROVE/REJECT (delegated — rows re-render) */
const agentPlanListEl = document.getElementById("agentPlanList");
if (agentPlanListEl) agentPlanListEl.addEventListener("click", e => {
  const btn = e.target.closest("[data-plan-decide]");
  if (btn) decideAgentPlan(btn.dataset.planId, btn.dataset.planDecide);
});
const agentPlanRefreshEl = document.getElementById("agentPlanRefresh");
if (agentPlanRefreshEl) agentPlanRefreshEl.addEventListener("click",
  () => refreshAgentPlans());

/* -------------------------------------- clone fleet approvals (P1b) ----- */
let fleetPlanData;
let fleetPlanRequest = 0;

function renderFleetPlans() {
  const list = document.getElementById("fleetPlanList");
  const empty = document.getElementById("fleetPlanEmpty");
  const unavailableEl = document.getElementById("fleetPlanUnavailable");
  if (!list) return;
  const unavailable = fleetPlanData === null;
  const rows = fleetPlanData?.plans.slice(0, 12) || [];
  if (empty) {
    empty.hidden = !fleetPlanData || rows.length > 0;
    empty.textContent = t("fplan.empty", "no fleets waiting");
  }
  if (unavailableEl) {
    unavailableEl.hidden = !unavailable;
    unavailableEl.textContent = unavailable
      ? t("fplan.unavailable", "Fleet approval queue unavailable; retry REFRESH.") : "";
  }
  list.innerHTML = rows.map(r => {
    const st = String(r.status || "pending");
    const id = String(r.id || "");
    const tools = (Array.isArray(r.tools) ? r.tools : [])
      .map(k => `<span class="chip">${escapeHtml(String(k))}</span>`).join(" ");
    const desc = escapeHtml(String(r.desc || ""));
    if (st === "pending") {
      return `<div class="plan-row" data-fplan-row="${escapeHtml(id)}">` +
        `<div class="ctl-row" style="margin-bottom:4px;align-items:center;">` +
        `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
        `${escapeHtml(String(r.clones ?? 0))} clone(s) · ${tools || ""} ` +
        `${desc}</label>` +
        `<button class="btn" type="button" data-fplan-decide="approve" ` +
        `data-fplan-id="${escapeHtml(id)}" data-i18n="fplan.review">` +
        `REVIEW</button>` +
        `<button class="btn" type="button" data-fplan-decide="reject" ` +
        `data-fplan-id="${escapeHtml(id)}" data-i18n="fplan.reject">` +
        `REJECT</button></div></div>`;
    }
    const word = st === "approved" ? t("fplan.stApproved", "approved")
      : st === "rejected" ? t("fplan.stRejected", "rejected")
      : st === "consumed" ? t("fplan.stConsumed", "used")
      : st === "cancelled" ? t("fplan.stCancelled", "cancelled") : st;
    return `<div class="plan-row" data-fplan-row="${escapeHtml(id)}">` +
      `<div class="ctl-row" style="margin-bottom:0;">` +
      `<label style="flex:1;min-width:0;overflow-wrap:anywhere;">` +
      `${escapeHtml(String(r.clones ?? 0))} clone(s) ${desc}</label>` +
      `<span class="stat-note" style="margin:0;">${escapeHtml(word)}</span>` +
      `</div></div>`;
  }).join("");
}

async function refreshFleetPlans() {
  const request = ++fleetPlanRequest;
  const snapshot = await readFleetSnapshot("/api/fleet/plans", "plans");
  if (request !== fleetPlanRequest) return;
  fleetPlanData = snapshot;
  renderFleetPlans();
}

function confirmFleetPreview(preview) {
  const dialog = document.createElement("dialog");
  const form = document.createElement("form");
  form.method = "dialog";
  const heading = document.createElement("h3");
  heading.textContent = t("fplan.confirm", "Approve this exact fleet?");
  const brief = document.createElement("pre");
  brief.style.cssText = "white-space:pre-wrap;overflow-wrap:anywhere;max-height:55vh;overflow:auto";
  brief.textContent = JSON.stringify(preview, null, 2).replace(
    /[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]/g,
    c => "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
  brief.tabIndex = 0;
  for (const [value, label] of [["cancel", t("fplan.cancelReview", "Cancel")],
                                 ["approve", t("fplan.approve", "Approve")]]) {
    const btn = document.createElement("button");
    btn.className = "btn";
    btn.value = value;
    btn.textContent = label;
    if (value === "cancel") btn.autofocus = true;
    form.append(btn);
  }
  form.prepend(heading, brief);
  dialog.append(form);
  dialog.setAttribute("aria-label", heading.textContent);
  document.body.append(dialog);
  return new Promise(resolve => {
    dialog.addEventListener("close", () => {
      const ok = dialog.returnValue === "approve";
      dialog.remove();
      resolve(ok);
    }, { once: true });
    dialog.showModal();
  });
}

async function decideFleetPlan(id, action) {
  const msg = document.getElementById("fleetPlanMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = t("save.needToken", "token required"); }
    return;
  }
  if (msg) { msg.className = "save-state"; msg.textContent = "…"; }
  try {
    const url = "/api/fleet/plans/" + encodeURIComponent(id);
    const auth = { "Authorization": "Bearer " + token };
    let digest;
    if (action === "approve") {
      const res = await fetch(url, { headers: auth, cache: "no-store" });
      const doc = await res.json();
      if (!res.ok || !doc.preview || !doc.digest) {
        throw new Error(res.status === 401 ? badTokenText()
          : (doc.error || t("fplan.noPreview", "No current approval preview")));
      }
      if (!await confirmFleetPreview(doc.preview)) {
        if (msg) msg.textContent = "";
        return;
      }
      digest = doc.digest;
    }
    const res = await fetch(url, {
        method: "POST",
        headers: { "Content-Type": "application/json", ...auth },
        body: JSON.stringify({ action, digest }) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      if (msg) { msg.className = "save-state err";
        msg.textContent = badTokenText(); }
      return;
    }
    if (!res.ok) {
      const det = ((body && (body.details || [body.error])) || ["error"])
        .join("; ");
      if (msg) { msg.className = "save-state err";
        msg.textContent = det.slice(0, 160); }
      return;
    }
    if (msg) { msg.className = "save-state"; msg.textContent =
      "✓ " + t("fplan.done", "recorded"); }
    refreshFleetPlans();
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = String(e).slice(0, 80); }
  }
}

const fleetPlanListEl = document.getElementById("fleetPlanList");
if (fleetPlanListEl) fleetPlanListEl.addEventListener("click", e => {
  const btn = e.target.closest("[data-fplan-decide]");
  if (btn) decideFleetPlan(btn.dataset.fplanId, btn.dataset.fplanDecide);
});
const fleetPlanRefreshEl = document.getElementById("fleetPlanRefresh");
if (fleetPlanRefreshEl) fleetPlanRefreshEl.addEventListener("click",
  () => refreshFleetPlans());
/* car K: the recovery card's actions — each confirms, then posts */
const recWdRestartEl = document.getElementById("recWdRestart");
if (recWdRestartEl) recWdRestartEl.addEventListener("click", () =>
  recAction("/api/service/restart", { target: "watchdog" },
    "rec.confirmWatchdog",
    "Recycle the watchdog session now? It restarts with the current config."));
const recWdRetryEl = document.getElementById("recWdRetry");
if (recWdRetryEl) recWdRetryEl.addEventListener("click", () =>
  recAction("/api/recovery/watchdog/retry",
    { target: (recData && recData.watchdog && recData.watchdog.escalation
               && recData.watchdog.escalation.target) || "console" },
    "rec.confirmRetry",
    "Queue a retry for the open circuit? The watchdog applies it within one cycle (60s)."));
const recConsoleRestartEl = document.getElementById("recConsoleRestart");
if (recConsoleRestartEl) recConsoleRestartEl.addEventListener("click", () =>
  recAction("/api/service/restart", { target: "console" },
    "rec.confirmConsole",
    "Restart the console now? This page will drop for a moment and come back."));
const recCleanLogsEl = document.getElementById("recCleanLogs");
if (recCleanLogsEl) recCleanLogsEl.addEventListener("click", () =>
  recAction("/api/recovery/cleanup", { kind: "logs" },
    "rec.confirmLogs",
    "Delete log files older than 7 days? Only this product's own logs are touched."));
const recLeftoversEl = document.getElementById("recLeftovers");
if (recLeftoversEl) recLeftoversEl.addEventListener("click", () =>
  recAction("/api/recovery/leftovers", {},
    "rec.confirmLeftovers",
    "Remove the retired sessions (aidog_gw / aidog_wd)?"));
const recProxyToggleEl = document.getElementById("recProxyToggle");
if (recProxyToggleEl) recProxyToggleEl.addEventListener("click", () => {
  const direct = !!(recData && recData.proxy && recData.proxy.mode === "direct");
  recAction("/api/recovery/proxy", { mode: direct ? "default" : "direct" },
    direct ? "rec.confirmProxyDefault" : "rec.confirmProxyDirect",
    direct ? "Restore the default proxy chain? Applies after the next service restart."
           : "Switch to DIRECT MODE (no proxy)? Applies after the next service restart.");
});
const svcRestartBtnEl = document.getElementById("svcRestartBtn");
if (svcRestartBtnEl) svcRestartBtnEl.addEventListener("click", svcRestart);
const tgRestartBtnEl = document.getElementById("tgRestartBtn");
if (tgRestartBtnEl) tgRestartBtnEl.addEventListener("click", tgRestart);
const updCheckEl = document.getElementById("updateCheckBtn");
if (updCheckEl) updCheckEl.addEventListener("click", updateCheck);
const updApplyEl = document.getElementById("updateApplyBtn");
if (updApplyEl) updApplyEl.addEventListener("click", updateApply);
/* Car HUB-17: the folder install's button — prepare the new folder here. */
const updStageEl = document.getElementById("updateStageBtn");
if (updStageEl) updStageEl.addEventListener("click", updateStage);
const doctorRunEl = document.getElementById("doctorRunBtn");
if (doctorRunEl) doctorRunEl.addEventListener("click", doctorRun);
/* Wave 4: X5 endpoint test button + X9 cron create (form + Enter keys) */
const upTestBtnEl = document.getElementById("upTestBtn");
if (upTestBtnEl) upTestBtnEl.addEventListener("click", upstreamTest);
/* D1 (round D car 1): discovery panel + the whitelist chips' field mirror */
const discBtnEl = document.getElementById("discBtn");
if (discBtnEl) discBtnEl.addEventListener("click", runDiscover);
/* car B: model presets — fill the endpoint fields, then the normal
   dirty -> SAVE path does every write (see presetApply above). */
const presetOaiEl = document.getElementById("presetOaiBtn");
if (presetOaiEl) presetOaiEl.addEventListener("click", () =>
  presetApply("openai", "myc.presetOpenai"));
const presetOllamaEl = document.getElementById("presetOllamaBtn");
if (presetOllamaEl) presetOllamaEl.addEventListener("click", () =>
  presetApply("ollama", "myc.presetOllama"));
const presetLmEl = document.getElementById("presetLmBtn");
if (presetLmEl) presetLmEl.addEventListener("click", () =>
  presetApply("lmstudio", "myc.presetLmstudio"));
const discAddBtnEl = document.getElementById("discAddBtn");
if (discAddBtnEl) discAddBtnEl.addEventListener("click", discAdd);
// model UX car: one paste normalizer for the three Model-card inputs
// (endpoint / kernel model / probe key) — see cleanPaste
["mycUrl", "mycModel", "discKey"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("paste", cleanPaste);
});
const mycModelsEl = document.getElementById("mycModels");
if (mycModelsEl) mycModelsEl.addEventListener("input", renderModelChips);
// 0.5.122: the active chip marker follows the kernel-model field wherever it
// moves (typed, autofilled by discovery ADD, or set by another chip).
const mycModelEl = document.getElementById("mycModel");
if (mycModelEl) mycModelEl.addEventListener("input", renderModelChips);
/* chips terminal state (round D car 2): the manual add box. It sits in
   SAVE_BAR_SKIP — typing there changes no setting; only modelAdd()'s write
   into the hidden #mycModels field raises dirty, exactly like a typed edit. */
const mycModelAddBtnEl = document.getElementById("mycModelAddBtn");
if (mycModelAddBtnEl) mycModelAddBtnEl.addEventListener("click", modelAdd);
const mycModelAddEl = document.getElementById("mycModelAdd");
if (mycModelAddEl) mycModelAddEl.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); modelAdd(); }
});
const cronCreateEl = document.getElementById("cronCreateBtn");
if (cronCreateEl) cronCreateEl.addEventListener("click", cronCreate);
/* car V-1: Enter in a row's target box presses that row's SET. */
const cronListKeyEl = document.getElementById("cronList");
if (cronListKeyEl) cronListKeyEl.addEventListener("keydown", e => {
  const box = e.target.closest("[data-cron-input]");
  if (!box || e.key !== "Enter") return;
  e.preventDefault();
  cronControl("target", box.dataset.cronInput, String(box.value || ""));
});
["cronName", "cronSpec", "cronPrompt"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("keydown", e => {
    if (e.key === "Enter") { e.preventDefault(); cronCreate(); }
  });
});
const cronListDelEl = document.getElementById("cronList");
if (cronListDelEl) cronListDelEl.addEventListener("click", e => {
  /* car C1 (A-3): the control buttons carry data-cron-action (handled
     FIRST — they also carry data-job, which is the delete path's hook); a
     bare [data-job] click stays the delete button's behaviour. */
  const ctl = e.target.closest("[data-cron-action]");
  if (ctl && ctl.dataset.job) {
    let value = ctl.dataset.value;
    if (ctl.dataset.cronAction === "target" && value === undefined) {
      // car V-1: the typed target lives in the same row's input (an empty
      // box is still a value the server answers honestly — nothing is sent
      // on the operator's behalf).
      const box = document.querySelector(
        `[data-cron-input="${CSS.escape(ctl.dataset.job)}"]`);
      value = box ? String(box.value || "") : "";
    }
    cronControl(ctl.dataset.cronAction, ctl.dataset.job, value);
    return;
  }
  const btn = e.target.closest("#cronDelBtn, [data-job]");
  if (btn && btn.dataset.job) cronDel(btn.dataset.job);
});
/* Wave 5: X10 checkpoint restore row + X11 profile create/remove */
const ckptListEl = document.getElementById("ckptList");
if (ckptListEl) ckptListEl.addEventListener("click", e => {
  const btn = e.target.closest("[data-ckpt-restore]");
  if (btn) checkpointRestore(btn.getAttribute("data-ckpt-restore"));
});
const profCreateBtnEl = document.getElementById("profCreateBtn");
if (profCreateBtnEl) profCreateBtnEl.addEventListener("click", profileCreate);
const profNameEl = document.getElementById("profName");
if (profNameEl) profNameEl.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); profileCreate(); }
});
const profListEl = document.getElementById("profList");
if (profListEl) profListEl.addEventListener("click", e => {
  const btn = e.target.closest("[data-prof-rm]");
  if (btn) profileRm(btn.getAttribute("data-prof-rm"));
});
/* mission card (0.5.44): four actions + the tier select, all guarded */
[["missionStartBtn", "start"], ["missionPauseBtn", "pause"],
 ["missionResumeBtn", "resume"], ["missionStopBtn", "stop"]].forEach(pair => {
  const el = document.getElementById(pair[0]);
  if (el) el.addEventListener("click", () => missionAction(pair[1]));
});
const missionReportingEl = document.getElementById("missionReporting");
if (missionReportingEl) missionReportingEl.addEventListener("change",
  e => missionTierWrite(e.target.value));
/* car 3 reporter settings: both inputs write on `change` (commit/blur) —
   never per keystroke, so a half-typed window never fires a 400 */
["missionQuietHours", "missionMinInterval"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => missionCfgWrite());
});
/* P-A2 CONVERSATION card: every control writes the ONE matrix block on
   `change` (commit/blur) — a half-typed value never fires a 400. Tone options
   follow the cast (a persona offers only its own tones), so the cast select
   repaints them BEFORE the write. */
["convConsoleTyped", "convConsoleVoice", "convTgTyped", "convTgVoice",
 "convDesktopTyped", "convDesktopVoice",
 "convMaxChars", "convVoiceLang"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => convWrite());
});
const convCastEl = document.getElementById("convCast");
if (convCastEl) convCastEl.addEventListener("change", () => {
  convToneOptions();
  convWrite();
});
const convToneEl = document.getElementById("convTone");
if (convToneEl) convToneEl.addEventListener("change", () => convWrite());
const convPreviewEl = document.getElementById("convPreview");
if (convPreviewEl) convPreviewEl.addEventListener("click", () => convPreview());
const convRefreshEl = document.getElementById("convRefresh");
if (convRefreshEl) convRefreshEl.addEventListener("click", () => convProbe());
/* Car HUB-19: picking a layout writes the one key the window reads. */
const deskModeEl = document.getElementById("deskMode");
if (deskModeEl) deskModeEl.addEventListener("change", () => deskWrite());
/* P-A2 PROACTIVE card: the switch, the five fields and the tag board. The
   switch flips its own aria-pressed first (the prefill reads that state)
   and then writes, exactly like the evolution card. */
const proEnabledEl = document.getElementById("proEnabled");
if (proEnabledEl) proEnabledEl.addEventListener("click", () => {
  proEnabledEl.setAttribute("aria-pressed",
    proEnabledEl.getAttribute("aria-pressed") === "true" ? "false" : "true");
  proWrite();
});
["proDailyCap", "proMinInterval", "proMode", "proChannel",
 "proQuietHours"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => proWrite());
});
const proTagBtnEl = document.getElementById("proTagBtn");
if (proTagBtnEl) proTagBtnEl.addEventListener("click", () => {
  const input = document.getElementById("proTagInput");
  if (!input) return;
  const slug = String(input.value || "").trim();
  if (!slug) return;
  proTagAction(slug, "mute").then(() => { input.value = ""; });
});
const proTagInputEl = document.getElementById("proTagInput");
if (proTagInputEl) proTagInputEl.addEventListener("keydown", e => {
  if (e.key !== "Enter") return;
  e.preventDefault();
  if (proTagBtnEl) proTagBtnEl.click();
});
const proTagBoardEl = document.getElementById("proTagBoard");
if (proTagBoardEl) proTagBoardEl.addEventListener("click", e => {
  const btn = e.target && e.target.closest
    ? e.target.closest("[data-pro-tag]") : null;
  if (!btn) return;
  proTagAction(btn.getAttribute("data-pro-tag"),
               btn.getAttribute("data-pro-action") || "mute");
});
/* N-B HABITS card: three switches + three bounds write `mycore.menu`; each
   toggle flips its own aria-pressed FIRST (the prefill reads that state) and
   then writes, and CLEAR HISTORY asks once before deleting the counter. */
["habRecord", "habAutoAdd", "habAutoRank"].forEach(id => {
  const el = document.getElementById(id);
  if (!el) return;
  el.addEventListener("click", () => {
    el.setAttribute("aria-pressed",
      el.getAttribute("aria-pressed") === "true" ? "false" : "true");
    habWrite();
  });
});
["habThreshold", "habMax", "habIdle"].forEach(id => {
  const el = document.getElementById(id);
  if (el) el.addEventListener("change", () => habWrite());
});
const habClearEl = document.getElementById("habClear");
if (habClearEl) habClearEl.addEventListener("click", () => habClear());
/* Car N-C: the derived shortcut rows are DYNAMIC, so the card listens once on
   the container (delegation) instead of binding a handler per repaint. */
const habShortcutsEl = document.getElementById("habShortcuts");
if (habShortcutsEl) habShortcutsEl.addEventListener("click", ev => {
  const btn = ev.target && ev.target.closest
    ? ev.target.closest("[data-hab-del]") : null;
  if (!btn) return;
  const tpl = btn.getAttribute("data-hab-del") || "";
  if (tpl) habDelete(tpl);
});
const habPreviewEl = document.getElementById("habPreview");
if (habPreviewEl) habPreviewEl.addEventListener("click", habPreviewToggle);
/* car 3 redlines: honest live character count (the server cap is 500) */
const missionRlEl = document.getElementById("missionRedlines");
if (missionRlEl) missionRlEl.addEventListener("input", () => {
  const c = document.getElementById("missionRedlinesCount");
  if (!c) return;
  const n = missionRlEl.value.length;
  c.textContent = n + "/500";
  c.classList.toggle("at-max", n >= 500);
});
/* car 2 task board (Lane I): row -> detail wiring. Delegated on the three
   containers (their innerHTML is rebuilt on every poll), so rows rendered
   later stay live; Enter/Space on a focused row mirrors the click. */
function missionRowPick(root, e) {
  const row = e.target && e.target.closest
    ? e.target.closest("[data-mid]") : null;
  if (row && root.contains(row)) missionOpen(row.dataset.mid);
}
[["missionState", null], ["missionRecent", null]].forEach(pair => {
  const el = document.getElementById(pair[0]);
  if (!el) return;
  el.addEventListener("click", e => missionRowPick(el, e));
  el.addEventListener("keydown", e => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      missionRowPick(el, e);
    }
  });
});
const missionDetailEl = document.getElementById("missionDetail");
if (missionDetailEl) {
  const backAct = e => {
    const b = e.target && e.target.closest
      ? e.target.closest("#missionDetailBack") : null;
    if (b) missionBack();
  };
  /* car 3: an approval plan id is a deep link into the EXISTING Web3
     panel (view switch + scroll/pulse) — approving stays over there */
  const detailAct = e => {
    const pl = e.target && e.target.closest
      ? e.target.closest("[data-plan-link]") : null;
    if (pl) {
      e.preventDefault();
      missionGoPlan(pl.getAttribute("data-plan-link"));
      return;
    }
    backAct(e);
  };
  missionDetailEl.addEventListener("click", detailAct);
  missionDetailEl.addEventListener("keydown", e => {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      detailAct(e);
    }
  });
}
/* orchestration card: row -> existing control (deep link only) */
const orchListEl = document.getElementById("orchList");
if (orchListEl) orchListEl.addEventListener("click", e => {
  const row = e.target && e.target.closest
    ? e.target.closest("[data-orch]") : null;
  if (row) orchGo(row.dataset.orch);
});
const chanTestBtnEl = document.getElementById("chanTestBtn");
if (chanTestBtnEl) chanTestBtnEl.addEventListener("click", chanSendTest);
document.addEventListener("click", e => {
  const btn = e.target && e.target.closest
    ? e.target.closest("[data-chan-verify]") : null;
  if (btn) chanVerify(btn.dataset.chanVerify);
});
const micBtnEl = document.getElementById("micBtn");
if (micBtnEl) micBtnEl.addEventListener("click", () => { vsToggle(); });
const sttCopyEl = document.getElementById("sttCopy");
if (sttCopyEl) sttCopyEl.addEventListener("click", sttCopy);
const protectCopyEl = document.getElementById("protectCopy");
if (protectCopyEl) protectCopyEl.addEventListener("click", protectCopy);
const imgGoEl = document.getElementById("imgGo");
if (imgGoEl) imgGoEl.addEventListener("click", imgGenerate);
const imgPromptEl = document.getElementById("imgPrompt");
if (imgPromptEl) imgPromptEl.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); imgGenerate(); }
});
const exVenueSelEl = document.getElementById("exVenueSel");
if (exVenueSelEl) exVenueSelEl.addEventListener("change", exSyncSymbol);
const exProbeBtnEl = document.getElementById("exProbeBtn");
if (exProbeBtnEl) exProbeBtnEl.addEventListener("click", exProbe);
const exSymbolEl = document.getElementById("exSymbol");
if (exSymbolEl) exSymbolEl.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); exProbe(); }
});
/* Phase B wiring: the quote card, the two thin launchers and the default
   symbol swap (A-shares <-> US) — every element id lives in index.html. */
const extQuoteBtnEl = document.getElementById("extQuoteBtn");
if (extQuoteBtnEl) extQuoteBtnEl.addEventListener("click", extQuoteFetch);
const extQuoteSymEl = document.getElementById("extQuoteSymbol");
if (extQuoteSymEl) extQuoteSymEl.addEventListener("keydown", e => {
  if (e.key === "Enter") { e.preventDefault(); extQuoteFetch(); }
});
const extQuoteMarketEl = document.getElementById("extQuoteMarket");
if (extQuoteMarketEl) extQuoteMarketEl.addEventListener("change", () => {
  const inp = document.getElementById("extQuoteSymbol");
  if (!inp) return;
  const cur = String(inp.value || "").trim();
  // only swap the PREFILLED default — a typed symbol is never overwritten
  if (!cur || cur === "sh600519" || cur === "AAPL")
    inp.value = extQuoteDefault(extQuoteMarketEl.value);
});
/* ---------------------- car D (#10): the curated Extensions board -------
   The board is USER-curated: settings.extensions.categories drives the
   user tabs + panels (a category appears only when the owner adds it); the
   old fixed Home/Vehicle stubs became inert PRESET EXAMPLES — adopt is one
   console settings write, and nothing runs until real sources exist on the
   SENSE board. The ASSISTANT still can only propose settings (car C); the
   owner's own console writes directly, like every other settings card. */
const EXT_PRESETS = [
  { id: "home", nameKey: "ext.tab.home", name: "Home",
    bodyKey: "ext.preset.home",
    body: "Home sources — Home Assistant bridges, sensors and web pages — live on the SENSE board. Adopt this category to keep them in their own space." },
  { id: "vehicle", nameKey: "ext.tab.vehicle", name: "Vehicle",
    bodyKey: "ext.preset.vehicle",
    body: "Vehicle sources — MCP bridges, telematics feeds and web pages — live on the SENSE board. Adopt this category to keep them in their own space." },
  { id: "smart-diet", nameKey: "ext.preset.dietName", name: "Smart diet",
    bodyKey: "ext.preset.diet",
    body: "Track menus, prices and nutrition pages: add a web source per page on the SENSE board, give it an extract pattern, and let a rule speak when your diet goal needs attention." },
];

function extCats() {
  return (settings.extensions && Array.isArray(settings.extensions.categories))
    ? settings.extensions.categories : [];
}

function extSlugify(name) {
  let s = String(name).toLowerCase().replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "").slice(0, 32);
  if (!s) {   // non-latin names (CJK etc.) get a stable codepoint slug
    s = ("c-" + Array.from(String(name))
      .map(ch => ch.codePointAt(0).toString(36)).join("-")).slice(0, 32);
  }
  return s || "cat";
}

async function extWriteCats(cats, okKey, okFallback) {
  const msg = document.getElementById("extMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    if (msg) { msg.className = "save-state err"; msg.textContent = badTokenText(); }
    return;
  }
  if (msg) { msg.className = "save-state"; msg.textContent = "\u2026"; }
  try {
    const res = await fetch("/api/settings", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 "Authorization": "Bearer " + token },
      body: JSON.stringify({ extensions: { categories: cats } }) });
    const body = await res.json().catch(() => ({}));
    if (res.status === 401) {
      if (msg) { msg.className = "save-state err"; msg.textContent = badTokenText(); }
      return;
    }
    if (!res.ok) {
      const det = ((body && (body.details || [body.error])) || ["error"])
        .join("; ");
      if (msg) { msg.className = "save-state err"; msg.textContent = det.slice(0, 160); }
      return;
    }
    settings = Object.assign(settings, body.settings || {});
    if (msg) { msg.className = "save-state";
      msg.textContent = "\u2713 " + t(okKey, okFallback); }
    renderExtensions();
  } catch (e) {
    if (msg) { msg.className = "save-state err";
      msg.textContent = String(e).slice(0, 80); }
  }
}

function renderExtensions() {
  const tabsBox = document.getElementById("extUserTabs");
  const panelsBox = document.getElementById("extUserPanels");
  if (!tabsBox || !panelsBox) return;
  const cats = extCats();
  tabsBox.innerHTML = cats.map(c =>
    `<button class="ext-tab" type="button" role="tab" ` +
    `data-tab="u-${escapeHtml(c.id)}" aria-selected="false">` +
    `${escapeHtml(c.name)}</button>`).join("");
  panelsBox.innerHTML = cats.map(c =>
    `<div class="ext-panel" data-tabpanel="u-${escapeHtml(c.id)}" hidden>` +
    `<div class="ov-grid"><section class="card span-4">` +
    `<h2>${escapeHtml(c.name)}</h2>` +
    `<p class="auth-lead">${escapeHtml(t("ext.userPanel",
      "Your space for {n} — add this domain's sources, rules and sweeps on " +
      "the SENSE board; nothing runs until you add them.")
      .replace("{n}", c.name))}</p>` +
    `<div class="ctl-actions">` +
    `<button class="btn primary" type="button" data-ext-go ` +
    `data-i18n="ext.home.go">OPEN THE SNIFF BOARD</button>` +
    `<button class="btn" type="button" data-ext-remove="${escapeHtml(c.id)}" ` +
    `data-i18n="ext.removeCat">REMOVE</button></div>` +
    `</section></div></div>`).join("");
  Array.prototype.forEach.call(tabsBox.querySelectorAll(".ext-tab"), b => {
    b.addEventListener("click", () => setExtTab(b.dataset.tab));
  });
  panelsBox.querySelectorAll("[data-ext-go]").forEach(b =>
    b.addEventListener("click", () => setView("sniff", true)));
  panelsBox.querySelectorAll("[data-ext-remove]").forEach(b =>
    b.addEventListener("click", () => {
      if (!window.confirm(t("ext.confirmRemove",
          "Remove this category from the board? (Nothing else is touched.)")))
        return;
      extWriteCats(extCats().filter(c => c.id !== b.dataset.extRemove),
                   "ext.removed", "category removed");
    }));
  // preset examples: adoptable while the board has room — inert until then
  const area = document.getElementById("extPresetArea");
  const list = document.getElementById("extPresetList");
  if (area && list) {
    const have = new Set(cats.map(c => c.id));
    const room = EXT_PRESETS.filter(p => !have.has(p.id));
    area.hidden = room.length === 0 || cats.length >= 8;
    list.innerHTML = room.map(p =>
      `<section class="card span-4"><h2>${escapeHtml(t(p.nameKey, p.name))}</h2>` +
      `<p class="auth-lead">${escapeHtml(t(p.bodyKey, p.body))}</p>` +
      `<div class="ctl-actions"><button class="btn" type="button" ` +
      `data-ext-adopt="${escapeHtml(p.id)}" data-i18n="ext.adopt">` +
      `ADD TO MY BOARD</button></div></section>`).join("");
    list.querySelectorAll("[data-ext-adopt]").forEach(b =>
      b.addEventListener("click", () => {
        const p = EXT_PRESETS.find(x => x.id === b.dataset.extAdopt);
        if (!p) return;
        extWriteCats(extCats().concat([{ id: p.id, name: t(p.nameKey, p.name) }]),
                     "ext.adopted", "category added");
      }));
  }
  setExtTab(cats.some(c => "u-" + c.id === extLastTab)
            || extLastTab === "finance" ? extLastTab : "finance");
}

const extAddCatEl = document.getElementById("extAddCat");
if (extAddCatEl) extAddCatEl.addEventListener("click", () => {
  const name = (window.prompt(t("ext.promptName",
    "Category name (e.g. Smart diet):")) || "").trim().slice(0, 40);
  if (!name) return;
  const cats = extCats();
  if (cats.length >= 8) return;
  let id = extSlugify(name);
  let n = 2;
  while (cats.some(c => c.id === id)) id = extSlugify(name) + "-" + (n++);
  extWriteCats(cats.concat([{ id, name }]),
               "ext.added", "category added");
});

/* car D: the adoption ladder + the five ritual moments (GET /api/journey —
   LOCAL facts only, no telemetry). Relationship framing per the L0–L4
   doctrine: parked at any level is a success; each level adds ONE
   concept; the next action is ONE deep link, never a checklist. */
let jrnData = null;
const JRN_LABELS = {
  l0: ["jrn.l0", "Watchdog"], l1: ["jrn.l1", "Brain"],
  l2: ["jrn.l2", "Skills"], l3: ["jrn.l3", "Pocket"],
  l4: ["jrn.l4", "Geek full-open"] };
const JRN_NEXT = {
  l1: ["jrn.next.l1", "Next: give it a brain — one click in Settings → Model (OpenAI-compatible / Ollama / LM Studio).",
       "settings"],
  l2: ["jrn.next.l2", "Next: adopt a skill — the armory ships research and helper skills; one click each.",
       "skills"],
  l3: ["jrn.next.l3", "Next: put it in your pocket — create a Telegram bot (FatherBot) and paste the token in Settings → Telegram.",
       "settings"],
  l4: ["jrn.next.l4", "It is fully yours: the advanced surfaces (CLI, gateway, profiles) were always here — you are simply ready to see them.",
       null] };
const JRN_MOMENTS = {
  bark: ["jrn.m.bark", "First bark — the first time it reached you first"],
  response: ["jrn.m.response", "First response — the first thing it understood and kept"],
  job: ["jrn.m.job", "First job — the first skill it worked for you"],
  pocket: ["jrn.m.pocket", "Pocket dog — its first message on your phone"],
  remembers: ["jrn.m.remembers", "It remembers you — the first time it quoted your own past"] };

/* Need-B B-11: the three starter scenes. A scene only PREFILLS the chat
   input (the owner presses send) and moves the console to Chat. Nothing is
   sent, no setting is written, and no second onboarding state machine is
   created — the journey card stays the one source of "what next". */
const JRN_SCENES = [
  { id: "knowledge",
    title: "jrn.scene.knowledge.title",
    fallbackTitle: "Remember my things",
    desc: "jrn.scene.knowledge.desc",
    fallbackDesc: "Tell it what matters; it keeps a profile you can read back.",
    prompt: "Help me build a personal knowledge base. Remember that I prefer tools running locally and that my data should stay on this machine. I will tell you the important things next." },
  { id: "private",
    title: "jrn.scene.private.title",
    fallbackTitle: "Keep it on this machine",
    desc: "jrn.scene.private.desc",
    fallbackDesc: "A local workflow for diaries, files and analysis that never leaves the box.",
    prompt: "Start a fully local workflow with me: use the model endpoint I configured, keep my preferences in memory, and show me the plan before any file operation." },
  { id: "reminder",
    title: "jrn.scene.reminder.title",
    fallbackTitle: "Let it remind me",
    desc: "jrn.scene.reminder.desc",
    fallbackDesc: "Set a reminder or a recurring job in plain language.",
    prompt: "I configured a chat channel. Please check that it works, then set a test reminder for tomorrow at 15:00 to check my backup." },
];

function jrnSceneById(id) {
  return JRN_SCENES.find(s => s.id === id) || null;
}

function renderJourney() {
  const card = document.getElementById("journeyCard");
  const stages = document.getElementById("jrnStages");
  const next = document.getElementById("jrnNext");
  const moments = document.getElementById("jrnMoments");
  const scenes = document.getElementById("jrnScenes");
  if (!card || !stages || !next || !moments) return;
  const d = jrnData;
  if (!d || typeof d !== "object") { card.hidden = true; return; }
  card.hidden = false;
  const st = (d.stages && typeof d.stages === "object") ? d.stages : {};
  stages.innerHTML = ["l0", "l1", "l2", "l3", "l4"].map(k => {
    const done = st[k] === true;
    return `<span class="jrn-chip${done ? " is-done" : ""}` +
      `${k === d.next ? " is-next" : ""}" ` +
      `data-i18n="${JRN_LABELS[k][0]}">${escapeHtml(t(JRN_LABELS[k][0], JRN_LABELS[k][1]))}</span>`;
  }).join("");
  const nx = JRN_NEXT[d.next] || JRN_NEXT.l4;
  next.innerHTML = escapeHtml(t(nx[0], nx[1])) +
    (nx[2] ? ` <button class="btn" type="button" data-jrn-go="${nx[2]}" ` +
              `data-i18n="jrn.go">GO</button>` : "");
  const mo = (d.moments && typeof d.moments === "object") ? d.moments : {};
  moments.innerHTML = Object.keys(JRN_MOMENTS).map(k => {
    const got = mo[k] === true;
    return `<div class="stat-note" style="margin-top:2px;">` +
      `${got ? "\u2713" : "\u25cb"} ` +
      `${escapeHtml(t(JRN_MOMENTS[k][0], JRN_MOMENTS[k][1]))}</div>`;
  }).join("");
  if (scenes) {
    scenes.innerHTML = JRN_SCENES.map(s =>
      `<div class="ctl-row" style="align-items:flex-start;">` +
      `<label style="flex:1;min-width:0;">` +
      `<strong style="display:block;">${escapeHtml(t(s.title, s.fallbackTitle))}` +
      `</strong>` +
      `<span class="stat-note" style="margin:0;">` +
      `${escapeHtml(t(s.desc, s.fallbackDesc))}</span></label>` +
      `<button class="btn" type="button" data-jrn-scene="${escapeHtml(s.id)}" ` +
      `data-i18n="jrn.sceneStart">START</button></div>`).join("");
  }
}

async function refreshJourney() {
  try { jrnData = await fetch("/api/journey").then(r => r.json()); }
  catch (e) { /* keep the last paint */ }
  renderJourney();
  refreshHelpStart();   // Help mirrors the SAME next step (one data source)
}

/* one delegated listener for every journey/welcome deep link in Overview */
const overviewSecEl = document.getElementById("view-overview");
if (overviewSecEl) overviewSecEl.addEventListener("click", e => {
  const b = e.target.closest("[data-jrn-go]");
  if (b) { setView(b.dataset.jrnGo, true); return; }
  const s = e.target.closest("[data-jrn-scene]");
  if (s) jrnSceneStart(s.dataset.jrnScene);
});

/* Need-B B-11: a scene prefills the chat input and moves to Chat. It never
   sends on the owner's behalf — the owner presses SEND. */
function jrnSceneStart(id) {
  const scene = jrnSceneById(id);
  if (!scene) return;
  const input = document.getElementById("chatInput");
  if (input) input.value = scene.prompt;
  setView("chat", true);
  if (input) { try { input.focus(); } catch (e) { /* focus is optional */ } }
}
/* UX round 2 (B2): the Overview backup pointer opens the one real card */
const ovBackupOpenEl = document.getElementById("ovBackupOpen");
if (ovBackupOpenEl) ovBackupOpenEl.addEventListener("click", () => openBackupCard());
document.getElementById("chatSend").addEventListener("click", chatSend);
/* car A-6: the companion chip is a door too — click lands where the state
   says the next step is (talk, or connect a brain). */
const petChipEl = document.getElementById("petChip");
if (petChipEl) petChipEl.addEventListener("click", () => {
  const st = (presenceData && presenceData.state) || "awake";
  if (st === "waiting") { focusTokenCard(); return; }
  setView(PET_VIEW[st] || "chat", true);
});
/* car C1 (A-2): delegated — bubbles are (re)built on every repaint, so the
   listener lives on the log element itself (its innerHTML changes, the
   element never does). */
const chatLogEl = document.getElementById("chatLog");
if (chatLogEl) chatLogEl.addEventListener("click", chatRowAct);
document.getElementById("chatClear").addEventListener("click", chatClear);
const chatStopEl = document.getElementById("chatStop");
if (chatStopEl) chatStopEl.addEventListener("click", () => postControl("stop"));
document.getElementById("chatInput").addEventListener("keydown", e => {
  if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); chatSend(); }
});
document.getElementById("evoLearnBtn").addEventListener("click", evoLearn);
document.getElementById("evoReflectBtn").addEventListener("click", evoReflect);
document.getElementById("evoKind").addEventListener("change", e => {
  const mem = e.target.value === "memory";
  document.getElementById("evoName").style.display = mem ? "none" : "";
  document.getElementById("evoDesc").style.display = mem ? "none" : "";
});
document.getElementById("refreshSelect").addEventListener("change", scheduleRefresh);
document.getElementById("updateDismiss").addEventListener("click", updDismiss);
/* Car ANNOUNCE-1: the banner opens the note; the dialog's two foot buttons
   are the two honest moves (read-and-close / never show this version again).
   A release with no note keeps the button hidden instead of opening a blank
   panel. */
const updNotesBtnEl = document.getElementById("updateNotesBtn");
if (updNotesBtnEl) updNotesBtnEl.addEventListener("click", openUpdateNotes);
const updGotEl = document.getElementById("updNotesGot");
if (updGotEl) updGotEl.addEventListener("click", updDismiss);
const updCloseEl = document.getElementById("updNotesClose");
if (updCloseEl) updCloseEl.addEventListener("click", closeUpdateNotes);
document.getElementById("alertSelect").addEventListener("change", e => {
  settings.alert_preview = e.target.value; dismissedLevel = null;
  if (statusData) applyAlert(statusData.advisory);
});


/* ------------------------------------------- restyle car (0.5.56) ------
   Three additions, all fail-soft and all pack-driven:
     1. syncCredSetState  — the credential row's set/empty state dot and the
        CLEAR button's disabled state (an unset slot has nothing to clear);
     2. setApplyFilter    — Settings group chips + search. PURE FILTER: the
        default state (All + empty search) adds no class and hides nothing,
        so the untouched page is byte-for-byte the page tests already know.
        The Access card is data-setgroup="always" and is never group-filtered
        (#saveBtn / #tokenInput must stay reachable);
     3. exNav             — Exchange nav visibility, tri-state localStorage
        `exNav`: "" (=auto) / "show" / "hide". auto = the nav item shows once
        ANY key-auth venue reports configured=true (chain/public venues are
        always configured, so they must NOT count). Hiding rides a class
        (.nav-item[hidden] would lose to the base rule's display:flex). A
        deep link ?view=exchange always lands, whatever the state — only a
        visible -> hidden FLIP moves a user sitting on the Exchange view back
        to Overview; a state that never changed never moves them. */

function syncCredSetState(w, isSet) {
  if (!w || !w.dataset) return;
  w.dataset.set = isSet ? "1" : "0";
  // stage 2: SET folds the row back to its read state, CLEAR re-opens it —
  // an empty slot is always in the editing state
  w.dataset.editing = isSet ? "0" : "1";
  const cb = w.querySelector(".cred-clear");
  if (cb) cb.disabled = w.dataset.writable === "1" ? !isSet : true;
}

/* --- 1. Settings group chips + search ------------------------------- */
let setGroup = "all";

/* --- round C (P3): two-tier Settings ---------------------------------- */
/* Guided is the SHIPPED DEFAULT (novice-usability directive, 2026-12-01):
   a first-time visitor opens Settings on the six cards most people touch,
   not on the 26-card wall, and the group chips are folded away (they would
   filter a six-card set into nonsense). Round C had shipped Advanced as the
   default so the view stayed byte-for-byte for existing users; the owner's
   later "make configuration novice-usable" ruling supersedes that — the
   choice is remembered per browser, so anyone who picks Advanced keeps it,
   and nothing is ever removed, only hidden. Access and Backup stay visible
   in both tiers. */
const SET_TIER_KEY = "aidog_settings_tier";
const GUIDED_CARDS = ["consoleCard", "usageCard", "modelCard",
                      "backupCard", "tgCard", "accessCard"];
let setTier = (() => {
  try {
    const v = localStorage.getItem(SET_TIER_KEY);
    return (v === "guided" || v === "advanced") ? v : "guided";
  } catch (e) { return "guided"; }   // private mode: the shipped default
})();

function applyTier() {
  const tools = document.getElementById("setTools");
  const wrap = document.getElementById("setWrap");
  document.querySelectorAll(".set-tier-btn").forEach(b =>
    b.classList.toggle("is-active", b.dataset.tier === setTier));
  if (tools) tools.classList.toggle("is-guided", setTier === "guided");
  // relayout P2: Guided hides the section list, so the two-pane rail would be
  // left holding a lone search box — collapse .set-wrap back to one column.
  if (wrap) wrap.classList.toggle("is-guided", setTier === "guided");
  if (setTier === "guided" && setGroup !== "all") {
    setGroup = "all";                    // chips are hidden in Guided
    document.querySelectorAll(".set-chip").forEach(b =>
      b.classList.toggle("is-active", b.dataset.setfilter === "all"));
  }
  setApplyFilter();
}

function setApplyFilter() {
  const grid = document.querySelector("#view-settings .set-grid");
  const searchEl = document.getElementById("setSearch");
  if (!grid || !searchEl) return;
  const q = (searchEl.value || "").trim().toLowerCase();
  // relayout P2: the rail rows show how many cards each group would reveal
  // under the CURRENT tier + query (numbers only — zero new locale keys).
  const counts = { all: 0, general: 0, model: 0, services: 0, creds: 0 };
  grid.querySelectorAll(":scope > .card").forEach(card => {
    // UX round 2 (B2): a card may belong to SEVERAL groups (space separated
    // data-setgroup) — the Backup card is "general creds" so a user browsing
    // Credentials & channels still finds it instead of watching it vanish.
    const groups = (card.dataset.setgroup || "general").split(/\s+/).filter(Boolean);
    // round C (P3): the tier decides whether the card exists at all — Guided
    // shows GUIDED_CARDS only, Advanced (default) shows every card.
    const tierOk = setTier === "advanced" || GUIDED_CARDS.includes(card.id);
    // reset any child-level marks from the previous pass first
    card.querySelectorAll(".is-filtered").forEach(el =>
      el.classList.remove("is-filtered"));
    // A hit INSIDE a collapsed fold would be an invisible result — the card
    // shows, the row does not (novice car 0.5.134; same silent-lie class as
    // the hidden-card deep links). While a query is up every fold in this
    // card is open; clearing the box returns each one to the state the
    // operator left it in.
    card.querySelectorAll("details.set-fold").forEach(d => {
      if (q) {
        if (!d.open) { d.dataset.openedBySearch = "1"; d.open = true; }
      } else if (d.dataset.openedBySearch) {
        d.open = false;
        delete d.dataset.openedBySearch;
      }
    });
    // Search runs for EVERY card, not only the selected group, so the rail
    // counts stay honest while a query is typed. Marks only survive when the
    // card ends up shown — same end state as before (group+search+tier).
    let searchOk = true;
    if (q) {
      const h2 = card.querySelector("h2");
      const title = ((h2 && h2.textContent) || "").toLowerCase();
      if (!title.includes(q)) {
        let hits = 0;
        [...card.children].forEach(ch => {
          if (ch.tagName === "H2") return;
          let hay = (ch.textContent || "").toLowerCase();
          ch.querySelectorAll("input, textarea, select").forEach(f => {
            if (f.placeholder) hay += " " + f.placeholder.toLowerCase();
          });
          if (hay.includes(q)) { hits += 1; return; }
          ch.classList.add("is-filtered");
        });
        searchOk = hits > 0;          // nothing matched: the card goes too
      }
    }
    const groupOk = groups.includes("always") || setGroup === "all"
      || groups.includes(setGroup);
    const show = tierOk && groupOk && searchOk;
    if (!show) card.querySelectorAll(".is-filtered").forEach(el =>
      el.classList.remove("is-filtered"));
    card.classList.toggle("is-filtered", !show);
    if (tierOk && searchOk) {
      counts.all += 1;
      const owned = groups.includes("always")
        ? ["general", "model", "services", "creds"] : groups;
      owned.forEach(g => {
        if (Object.prototype.hasOwnProperty.call(counts, g)) counts[g] += 1;
      });
    }
  });
  document.querySelectorAll(".set-chip").forEach(chip => {
    const key = chip.dataset.setfilter || "all";
    const n = Object.prototype.hasOwnProperty.call(counts, key) ? counts[key] : 0;
    const el = chip.querySelector(".set-chip-n");
    if (el) el.textContent = String(n);
    chip.classList.toggle("is-empty", n === 0);
  });
}

function wireSettingsFilter() {
  const searchEl = document.getElementById("setSearch");
  if (searchEl && !searchEl.dataset.wired) {
    searchEl.dataset.wired = "1";
    searchEl.addEventListener("input", setApplyFilter);
  }
  document.querySelectorAll(".set-chip").forEach(btn => {
    if (btn.dataset.wired) return;
    btn.dataset.wired = "1";
    btn.addEventListener("click", () => {
      setGroup = btn.dataset.setfilter || "all";
      document.querySelectorAll(".set-chip").forEach(b =>
        b.classList.toggle("is-active", b === btn));
      setApplyFilter();
    });
  });
  document.querySelectorAll(".set-tier-btn").forEach(btn => {
    if (btn.dataset.wired) return;
    btn.dataset.wired = "1";
    btn.addEventListener("click", () => {
      setTier = btn.dataset.tier === "guided" ? "guided" : "advanced";
      try { localStorage.setItem(SET_TIER_KEY, setTier); }
      catch (e) { /* private mode: this visit only */ }
      applyTier();
    });
  });
  applyTier();                // first paint honours the remembered tier
}

/* UX round 2 (B2): Overview "Backup & Restore / OPEN" pointer. Navigation
   only — it reveals the ONE existing card under whatever chip/search filter
   happens to be active (All + cleared search, chips repainted) and focuses
   it; no write, no second passphrase form, no duplicated controls. */
function openBackupCard() {
  setView("settings", true);
  setGroup = "all";
  const search = document.getElementById("setSearch");
  if (search) search.value = "";
  document.querySelectorAll(".set-chip").forEach(b =>
    b.classList.toggle("is-active", b.dataset.setfilter === "all"));
  setApplyFilter();
  requestAnimationFrame(() =>
    actFocusEl(document.getElementById("backupCard")));
}

/* --- 2. Exchange nav visibility (localStorage exNav) ----------------- */
const EXNAV_KEY = "exNav";

function exNavMode() {
  try {
    const v = localStorage.getItem(EXNAV_KEY) || "";
    return (v === "show" || v === "hide") ? v : "";
  } catch (e) { return ""; }
}

function exNavVisible() {
  if (regionCode() === "cn") return false;   // car I Q3: region gate > preference
  const mode = exNavMode();
  if (mode === "show") return true;
  if (mode === "hide") return false;
  return exRows().some(v => v && v.auth === "key" && v.configured === true);
}

let exNavWasVisible = null;   // last painted state; null = first paint

function applyExNav() {
  const item = document.querySelector('.nav-item[data-view="exchange"]');
  const next = exNavVisible();
  if (item) item.classList.toggle("is-hidden", !next);
  const sel = document.getElementById("exNavSel");
  if (sel && sel.value !== exNavMode()) sel.value = exNavMode();
  // Only a visible -> hidden FLIP walks off the Exchange view: a deep link
  // ?view=exchange (first paint, whatever the state) always lands, and an
  // auto state that never changes never moves the user.
  if (exNavWasVisible === true && !next && currentView === "exchange") {
    setView("overview", true);
  }
  exNavWasVisible = next;
}

function wireExNav() {
  wireSettingsFilter();
  applyExNav();       // paint the rule now: auto must not flash the item
  const sel = document.getElementById("exNavSel");
  if (sel && !sel.dataset.wired) {
    sel.dataset.wired = "1";
    sel.addEventListener("change", () => {
      const v = (sel.value === "show" || sel.value === "hide") ? sel.value : "";
      try {
        if (v) localStorage.setItem(EXNAV_KEY, v);
        else localStorage.removeItem(EXNAV_KEY);
      } catch (e) { /* private mode: the choice simply does not persist */ }
      applyExNav();            // the flip rule above owns any walk-off
    });
  }
}

/* --- car I (owner #16): region visibility engine ---------------------- *
   One explicit local setting (never detected) drives three faces: the
   Exchange hard gate (Q3: hide-all, the gate sits ABOVE the personal exNav
   preference), the restricted-route dim + honest note in Channels (Q2), and
   the region copy tier (act.start / TG-card note). global == the shipped
   behavior byte-for-byte: every branch below is a no-op outside cn. */
function regionCode() {
  const r = (settings && settings.region && typeof settings.region === "object")
    ? settings.region : {};
  return r.code === "cn" ? "cn" : "global";
}

function paintChanTgRow() {
  const row = document.getElementById("chanTgRow");
  if (!row) return;
  const items = (setupData && Array.isArray(setupData.items)) ? setupData.items : [];
  if (!items.length) { row.hidden = true; return; }   // honest shape-hide
  row.hidden = false;
  const tok = items.find(i => i && i.id === "tg_token");
  const alw = items.find(i => i && i.id === "tg_allowlist");
  const both = !!(tok && tok.state === "set" && alw && alw.state === "set");
  const chip = document.getElementById("chanTgChip");
  if (chip) {
    chip.textContent = both
      ? t("chan.st.enabled", "enabled") + " · " +
        t("chan.st.configured", "configured")
      : t("chan.st.unconfigured", "not configured");
    chip.title = "";                 // presence words only, never a value
  }
  if (!row.dataset.wired) {
    row.dataset.wired = "1";
    row.addEventListener("click", () => {
      setView("settings", true);     // equal row, same deep-link posture
      requestAnimationFrame(() => {
        const card = document.getElementById("tgCard");
        if (card) { card.scrollIntoView({ block: "center" }); actFocusEl(card); }
      });
    });
  }
  paintRegionNotes();
}

function paintRegionNotes() {
  const routes = ["telegram", "discord", "slack", "whatsapp", "signal"];
  const cn = regionCode() === "cn";
  const noteTxt = t("region.routeNote",
    "may need a network route you provide yourself in this region");
  document.querySelectorAll("#chanList [data-chan-region]").forEach(note => {
    const route = note.dataset.chanRegion;
    const on = cn && routes.indexOf(route) !== -1;
    note.hidden = !on;
    if (on) note.textContent = noteTxt;
    const blk = note.closest("[data-chan-route]");
    if (blk) blk.classList.toggle("is-region-dim", on);
  });
  const tgNote = document.getElementById("chanTgNote");
  const tgRow = document.getElementById("chanTgRow");
  if (tgNote) {
    tgNote.textContent = cn
      ? t("region.tgNote",
          "this region: Telegram needs a network route you provide yourself — " +
          "the Feishu/DingTalk/WeChat/Webhook routes in Channels need none.")
      : t("chan.tgNote",
          "the bot channel — token, allowlist and restart live in Bot & Service");
    tgNote.hidden = false;
  }
  if (tgRow) tgRow.classList.toggle("is-region-dim", cn);
  const tgCardNote = document.getElementById("tgRegionNote");
  if (tgCardNote) {
    tgCardNote.hidden = !cn;
    if (cn) tgCardNote.textContent = t("region.tgNote",
      "this region: Telegram needs a network route you provide yourself — " +
      "the Feishu/DingTalk/WeChat/Webhook routes in Channels need none.");
  }
}

function applyRegion() {
  const cn = regionCode() === "cn";
  applyExNav();                                   // nav item honors the gate
  if (cn && currentView === "exchange") setView("overview", true);
  paintRegionNotes();
  paintChanTgRow();
  if (setupData && typeof renderSetup === "function") renderSetup();
}

/* --- 3. Backup & Restore card (CKX-P1, car 3) ------------------------- */
/* The console's own encrypted backup plane. Everything runs IN THIS BROWSER
   over the loopback: the export is fetched with the Bearer token, the
   artifact is encrypted by the vendored CKX SDK (lazy-loaded on first use, so
   the first paint never pays for its ~39 KB), and the passphrase typed here
   is never sent anywhere — the server only ever sees the DECRYPTED payload,
   and only once the operator confirms after the preview. The CREATE flow
   round-trips its own ciphertext before offering the download: an artifact
   that cannot be decrypted with the passphrase that made it is never handed
   over. */

let ckxLoading = null;   // one shared lazy <script> injection for the SDK
let bkPending = null;    // decrypted envelope waiting for the confirm press

function loadCKX() {
  if (window.CKX) return Promise.resolve(window.CKX);
  if (ckxLoading) return ckxLoading;
  ckxLoading = new Promise((res, rej) => {
    const s = document.createElement("script");
    s.src = "/static/vendor/ckx.umd.js";
    s.async = true;
    s.onload = () => (window.CKX ? res(window.CKX)
                                 : rej(new Error("CKX missing after load")));
    s.onerror = () => { ckxLoading = null; rej(new Error("CKX failed to load")); };
    document.head.appendChild(s);
  });
  return ckxLoading;
}

function bkSet(el, msg, kind) {
  if (!el) return;
  el.className = "save-state" + (kind ? " " + kind : "");
  el.textContent = msg;
}

function bkScope() {
  const on = (id) => {
    const el = document.getElementById(id);
    return !!(el && el.checked);
  };
  const scope = { secrets: on("bkSec"), settings: on("bkSet"), memory: on("bkMem"),
                  skills: on("bkSkl") };
  scope.any = scope.secrets || scope.settings || scope.memory || scope.skills;
  return scope;
}

function bkBytes(str) {
  try { return new TextEncoder().encode(String(str)).length; }
  catch (e) { return String(str).length; }
}

function bkCounts(payload, scope) {
  const bits = [];
  if (scope.secrets) {
    bits.push(`${Object.keys(payload.secrets || {}).length} ` +
              t("bk.nSlots", "credential slots"));
  }
  if (scope.settings) {
    bits.push(`${Object.keys(payload.settings || {}).length} ` +
              t("bk.nKeys", "settings keys"));
  }
  if (scope.memory) {
    const mem = payload.memory || {};
    const bytes = Object.values(mem).reduce((n, v) => n + bkBytes(v), 0);
    bits.push(`${Object.keys(mem).length} ${t("bk.nFiles", "memory files")}` +
              ` · ${bytes} ${t("bk.nBytes", "bytes")}`);
  }
  if (scope.skills) {
    const skl = payload.skills || {};
    const bytes = Object.values(skl).reduce(
      (n, v) => n + bkBytes((v && v.skill) || ""), 0);
    bits.push(`${Object.keys(skl).length} ${t("bk.nSkills", "installed skills")}` +
              ` · ${bytes} ${t("bk.nBytes", "bytes")}`);
  }
  return bits;
}

function bkErrText(status, body) {
  const det = Array.isArray(body && body.details) ? body.details[0] : null;
  const base = (body && (body.reason || body.error)) || ("HTTP " + status);
  return det ? `${base} · ${det}` : String(base);
}

function bkStrengthText(pass) {
  if (!pass) return "";
  let score = 0;
  if (pass.length >= 8) score++;
  if (pass.length >= 14) score++;
  if (/[a-z]/.test(pass) && /[A-Z]/.test(pass)) score++;
  if (/\d/.test(pass)) score++;
  if (/[^A-Za-z0-9]/.test(pass)) score++;
  if (score >= 4) return t("bk.strong", "strength: strong");
  if (score >= 3) return t("bk.fair", "strength: fair");
  return t("bk.weak", "strength: weak — length helps most");
}

function bkInvalidate() {
  // any edit to the scope / file / passphrase invalidates a preview that was
  // already shown: the confirm press must apply exactly what was previewed.
  bkPending = null;
  const preview = document.getElementById("bkPreview");
  if (preview) preview.hidden = true;
}

async function bkCreate() {
  const msg = document.getElementById("bkMsg");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    return bkSet(msg, t("comm.needToken",
      "access token required — set it in Settings, Access"), "err");
  }
  const scope = bkScope();
  if (!scope.any) return bkSet(msg, t("bk.needSection", "select at least one section"), "err");
  const pass = (document.getElementById("bkPass") || {}).value || "";
  const pass2 = (document.getElementById("bkPass2") || {}).value || "";
  if (pass.length < 8) {
    return bkSet(msg, t("bk.shortPass", "passphrase must be at least 8 characters"), "err");
  }
  if (pass !== pass2) return bkSet(msg, t("bk.mismatch", "the two passphrases differ"), "err");
  const include = ["secrets", "settings", "memory", "skills"].filter(k => scope[k]).join(",");
  const btn = document.getElementById("bkCreate");
  if (btn) btn.disabled = true;
  try {
    bkSet(msg, t("bk.working", "exporting…"));
    let env;
    try {
      const res = await fetch("/api/backup/export?include=" + encodeURIComponent(include),
        { headers: { Authorization: "Bearer " + token } });
      const body = await res.json().catch(() => ({}));
      if (res.status === 401) return bkSet(msg, badTokenText(), "err");
      if (!res.ok) return bkSet(msg, bkErrText(res.status, body), "err");
      env = body;
    } catch (e) {
      return bkSet(msg, t("comm.netFail", "network error — the console is not answering"), "err");
    }
    let sdk;
    try { sdk = await loadCKX(); }
    catch (e) { return bkSet(msg, t("bk.sdkFail", "the encryption library could not load"), "err"); }
    bkSet(msg, t("bk.encrypting", "encrypting…"));
    const json = JSON.stringify(env);
    let box;
    try {
      box = await sdk.encryptToFile(json, pass, {
        app: location.origin,
        schema: "aidog.backup.v1",
        schemaVersion: "1",
        label: "aidog backup " + new Date().toISOString().slice(0, 10),
      });
    } catch (e) {
      return bkSet(msg, t("bk.encryptFail", "encryption failed") +
        (e && e.code ? " · " + e.code : ""), "err");
    }
    let ok = false;
    try {
      const back = await sdk.decrypt(box, pass);
      ok = !!back && typeof back.text === "string" && back.text === json;
    } catch (e) { ok = false; }
    if (!ok) {
      return bkSet(msg, t("bk.roundtripFail",
        "round-trip FAILED — no file was offered for download"), "err");
    }
    const name = "aidog-backup-" +
      new Date().toISOString().slice(0, 10).replace(/-/g, "") + ".ckx";
    const url = URL.createObjectURL(new Blob([box], { type: "application/octet-stream" }));
    const a = document.createElement("a");
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 5000);
    ["bkPass", "bkPass2"].forEach(id => {
      const el = document.getElementById(id);
      if (el) el.value = "";
    });
    const strength = document.getElementById("bkStrength");
    if (strength) strength.textContent = "";
    bkSet(msg, t("bk.roundtripOk", "round-trip verified ✓") + " · " + name);
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function bkApply(doc, scope, token, msg, preview) {
  const body = {
    schema: doc.schema,
    schemaVersion: doc.schemaVersion,
    payload: doc.payload,
    apply: { secrets: scope.secrets, settings: scope.settings, memory: scope.memory,
             skills: scope.skills },
  };
  let res, out;
  try {
    res = await fetch("/api/backup/restore", {
      method: "POST",
      headers: { "Content-Type": "application/json",
                 Authorization: "Bearer " + token },
      body: JSON.stringify(body),
    });
    out = await res.json().catch(() => ({}));
  } catch (e) {
    return bkSet(msg, t("comm.netFail", "network error — the console is not answering"), "err");
  }
  bkPending = null;
  if (res.status === 401) return bkSet(msg, badTokenText(), "err");
  if (res.status === 400) return bkSet(msg, bkErrText(400, out), "err");
  const bits = [];
  if (out.secrets) bits.push(`${(out.secrets.names || []).length} ` +
                              t("bk.nSlots", "credential slots"));
  if (out.settings) bits.push(`${(out.settings.changed || []).length} ` +
                               t("bk.nKeys", "settings keys"));
  if (out.memory) bits.push(`${(out.memory.files || []).length} ` +
                             t("bk.nFiles", "memory files"));
  if (out.skills) {
    const w = (out.skills.written || []).length;
    const p = (out.skills.present || []).length;
    bits.push(`${w} ${t("bk.nSkillsNew", "skills added")}` +
              (p ? ` · ${p} ${t("bk.nSkillsHere", "already here")}` : ""));
  }
  const failed = [].concat(
    ((out.secrets && out.secrets.failed) || []).map(f => `${f.name}: ${f.reason}`),
    (out.settings && out.settings.errors) || [],
    ((out.memory && out.memory.failed) || []).map(f => `${f.name}: ${f.reason}`),
    ((out.skills && out.skills.failed) || []).map(
      f => `${f.slug}: ${f.reason}`));
  const head = out.ok ? t("bk.done", "restored")
                      : t("bk.partial", "restored — some parts refused");
  const text = head + ": " + (bits.join(" · ") || "—") +
    (failed.length ? " · " + failed.join(" | ") : "");
  bkSet(msg, text, out.ok ? "" : "err");
  if (preview) preview.hidden = true;
  if (out.ok) {
    if (out.settings && typeof loadSettings === "function") loadSettings().catch(() => {});
    if (out.secrets && typeof loadCreds === "function") loadCreds();
  }
}

async function bkRestore() {
  const msg = document.getElementById("bkRMsg");
  const preview = document.getElementById("bkPreview");
  const token = localStorage.getItem(TOKEN_KEY) || "";
  if (!token) {
    return bkSet(msg, t("comm.needToken",
      "access token required — set it in Settings, Access"), "err");
  }
  const input = document.getElementById("bkFile");
  const file = input && input.files && input.files[0];
  if (!file) return bkSet(msg, t("bk.needFile", "choose a .ckx backup file first"), "err");
  const pass = (document.getElementById("bkRPass") || {}).value || "";
  if (!pass) return bkSet(msg, t("bk.needPass", "enter the passphrase of that file"), "err");
  const scope = bkScope();
  if (!scope.any) return bkSet(msg, t("bk.needSection", "select at least one section"), "err");
  const key = `${file.name}:${file.size}:${file.lastModified}:${pass}`;
  const btn = document.getElementById("bkRestore");
  if (btn) btn.disabled = true;
  try {
    if (bkPending && bkPending.key === key) {
      return await bkApply(bkPending.doc, scope, token, msg, preview);  // the CONFIRM press
    }
    bkPending = null;
    let sdk;
    try { sdk = await loadCKX(); }
    catch (e) { return bkSet(msg, t("bk.sdkFail", "the encryption library could not load"), "err"); }
    bkSet(msg, t("bk.decrypting", "decrypting…"));
    let text;
    try {
      const buf = new Uint8Array(await file.arrayBuffer());
      const back = await sdk.decrypt(buf, pass);
      text = back && back.text;
    } catch (e) {
      if (preview) preview.hidden = true;
      const code = String((e && e.code) || "");
      return bkSet(msg, code === "CKX_WRONG_PASSWORD"
        ? t("bk.badPass", "wrong passphrase")
        : t("bk.decryptFail", "this file cannot be read"), "err");
    }
    let doc = null;
    try { doc = JSON.parse(text); } catch (e) { doc = null; }
    if (!doc || doc.schema !== "aidog.backup.v1" ||
        typeof doc.schemaVersion !== "string" ||
        !doc.payload || typeof doc.payload !== "object") {
      if (preview) preview.hidden = true;
      return bkSet(msg, t("bk.badArtifact", "not an I'm AiDog backup file"), "err");
    }
    if (preview) {
      preview.hidden = false;
      preview.textContent = t("bk.previewHead", "preview") + ": " +
        bkCounts(doc.payload, scope).join(" · ");
    }
    bkPending = { key, doc };
    bkSet(msg, t("bk.ready",
      "decrypted — check the preview, then press RESTORE again to apply"));
  } finally {
    if (btn) btn.disabled = false;
  }
}

/* Round C (owner report): our own face for the file input — the browser's
   native one is localized by the browser itself (UA shadow DOM), so an
   English session on a zh-locale browser used to show its Chinese words.
   Idle text comes from the pack; a chosen FILE NAME is data and is shown
   verbatim, in either language. */
function renderFileFace() {
  const input = document.getElementById("bkFile");
  const name = document.getElementById("bkFileName");
  if (!input || !name) return;
  const f = input.files && input.files[0];
  name.textContent = f ? f.name : t("bk.noFile", "no file chosen");
}

function wireBackup() {
  const create = document.getElementById("bkCreate");
  const restore = document.getElementById("bkRestore");
  if (!create || !restore || create.dataset.wired) return;
  create.dataset.wired = "1";
  const strength = document.getElementById("bkStrength");
  const pass = document.getElementById("bkPass");
  if (pass && strength) {
    pass.addEventListener("input", () => { strength.textContent = bkStrengthText(pass.value); });
  }
  ["bkScope", "bkFile", "bkRPass"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("change", bkInvalidate);
  });
  // round C: repaint our file face whenever the selection changes
  const fileEl = document.getElementById("bkFile");
  if (fileEl) {
    fileEl.addEventListener("change", renderFileFace);
    renderFileFace();           // idle state in the active language
  }
  const rpass = document.getElementById("bkRPass");
  if (rpass) rpass.addEventListener("input", bkInvalidate);
  create.addEventListener("click", () => { bkCreate(); });
  restore.addEventListener("click", () => { bkRestore(); });
  [pass, rpass].forEach(el => {
    if (!el) return;
    el.addEventListener("keydown", (e) => {
      if (e.key !== "Enter") return;
      e.preventDefault();
      (el === pass ? bkCreate : bkRestore)();
    });
  });
  wireAgentBackup();
}

/* --- Car 8 (CKX-P2): the AGENT BACKUP section --------------------------- */
/* One read face (GET /api/backup/agent) paints every row; the three buttons
   and the meter reset are the only writes, each behind the existing Bearer
   gate via commPost. Nothing here ever receives or renders a slot VALUE, a
   filesystem path or a payload — the server does not send them, and no
   client-side state pretends otherwise. A missing endpoint degrades to an
   honest "unavailable" line, never to a fabricated capability. */

let agentDoc = null;

function agentMsg(text, kind) {
  bkSet(document.getElementById("agMsg"), text, kind || "");
}

async function refreshAgentBackup() {
  try {
    const res = await fetch("/api/backup/agent", { cache: "no-store" });
    agentDoc = res.ok ? await res.json() : null;
  } catch (e) { agentDoc = null; }
  renderAgentBackup();
}

function renderAgentBackup() {
  const node = document.getElementById("agNode");
  const pw = document.getElementById("agPw");
  const state = document.getElementById("agState");
  const mcpBtn = document.getElementById("agMcp");
  const num = document.getElementById("agNum");
  const bar = document.getElementById("agBar");
  const doc = agentDoc;
  if (!doc || typeof doc !== "object") {
    if (node) node.textContent = t("bk.agentUnavailable",
      "agent backup status unavailable — the endpoint did not answer");
    if (pw) pw.textContent = "";
    if (state) state.textContent = "";
    if (num) num.textContent = "–";
    if (bar) bar.style.width = "0%";
    return;
  }
  const n = (doc.node && typeof doc.node === "object") ? doc.node : {};
  if (node) {
    node.className = "stat-note" + (n.ok === true ? "" : " warn");
    node.textContent = n.ok === true
      ? t("bk.agentNodeOk", "Node runtime: {v} (>= 20 required)")
          .replace("{v}", String(n.version || "?"))
      : t("bk.agentNodeOff", "Node runtime unavailable: {r} — scheduled backup stays off; the manual card above still works")
          .replace("{r}", String(n.reason || "unknown"));
  }
  const pwSet = !!(doc.password_slot && doc.password_slot.set === true);
  if (pw) {
    pw.className = "stat-note" + (pwSet ? "" : " warn");
    pw.textContent = pwSet
      ? t("bk.agentPwOk", "AIDOG_CKX_PASSWORD slot: set")
      : t("bk.agentPwOff", "AIDOG_CKX_PASSWORD slot: empty — set it in Credentials");
  }
  const sched = (doc.scheduled && typeof doc.scheduled === "object")
    ? doc.scheduled : null;
  if (state) {
    state.className = "stat-note";
    state.textContent = sched
      ? t("bk.agentSchedAt", "scheduled · {s} · next {n}")
          .replace("{s}", String(sched.spec || ""))
          .replace("{n}", String(sched.next || "–"))
      : t("bk.agentNotSched", "not scheduled");
  }
  if (mcpBtn) {
    const on = !!(doc.mcp && doc.mcp.enabled === true);
    mcpBtn.dataset.i18n = on ? "bk.agentMcpOff" : "bk.agentMcpOn";
    mcpBtn.textContent = t(on ? "bk.agentMcpOff" : "bk.agentMcpOn",
      on ? "DISABLE MCP" : "ENABLE MCP");
    mcpBtn.dataset.on = on ? "1" : "";
  }
  const q = (doc.quota && typeof doc.quota === "object") ? doc.quota : {};
  const used = Number(q.used) || 0;
  const cap = Number(q.cap) || 0;
  const st = String(q.state || "ok");
  if (num) {
    num.textContent = cap
      ? t("bk.agentQuotaNum", "{u} of {c} · {s}")
          .replace("{u}", used.toLocaleString("en-US"))
          .replace("{c}", cap.toLocaleString("en-US"))
          .replace("{s}", st.toUpperCase())
      : t("bk.agentQuotaUnknown", "meter unavailable");
    num.style.color = st === "over" ? "var(--urgent, #c0392b)"
      : st === "warn" ? "var(--amber)" : "";
  }
  if (bar) {
    bar.style.width = cap ? Math.min(100, Math.round(used * 100 / cap)) + "%" : "0%";
    bar.style.background = st === "over" ? "var(--urgent, #c0392b)"
      : st === "warn" ? "var(--amber)" : "";
  }
}

async function agentPost(action) {
  const spec = (document.getElementById("agSpec") || {}).value || "";
  agentMsg(t("bk.agentBusy", "working…"));
  const res = await commPost("/api/backup/agent",
    action === "schedule" ? { action, spec: spec.trim() } : { action });
  if (!res.ok) {
    const detail = String(res.detail || "");
    agentMsg(detail || t("bk.agentFail", "request refused"), "err");
    refreshAgentBackup();
    return false;
  }
  const words = {
    schedule: "bk.agentSchedOk", unschedule: "bk.agentRemoved",
    quota_reset: "bk.agentQuotaReset", mcp_on: "bk.agentMcpOnOk",
    mcp_off: "bk.agentMcpOffOk" };
  agentMsg("✓ " + t(words[action] || "bk.agentDone", "done"));
  refreshAgentBackup();
  beep(660, 0.05);
  return true;
}

function wireAgentBackup() {
  const ids = ["agSched", "agUnsched", "agMcp", "agReset"];
  const btn = {};
  let any = false;
  ids.forEach(id => { btn[id] = document.getElementById(id);
                      if (btn[id]) any = true; });
  if (!any) return;
  ids.forEach(id => {
    const b = btn[id];
    if (!b || b.dataset.wired) return;
    b.dataset.wired = "1";
    b.addEventListener("click", () => {
      const action = id === "agSched" ? "schedule"
        : id === "agUnsched" ? "unschedule"
        : id === "agReset" ? "quota_reset"
        : (b.dataset.on === "1" ? "mcp_off" : "mcp_on");
      agentPost(action);
    });
  });
  refreshAgentBackup();
}

/* --- 4. Car 4 (D6): decision endpoint row + intent routing --------------- */
/* The endpoint row lives in the existing Model panel (no new view): fields
   load from settings, presence/status from GET /api/mycore/endpoints, and an
   untouched form ships nothing. Intent routing (call site 1) is a button —
   never automatic — and answers either a tab or an honest "no fast path"
   reason word; a reason WORD is never invented client-side. */

function paintDecisionStatus() {
  const el = document.getElementById("decStatus");
  if (!el) return;
  const d = (typeof epData === "object" && epData) ? epData.decision : null;
  if (!d || typeof d !== "object") {
    el.className = "stat-note";
    el.textContent = t("myc.decUnknown", "decision endpoint: unavailable");
    return;
  }
  if (d.enabled !== true) {
    el.className = "stat-note";
    el.textContent = t("myc.decOff",
      "off — every decision call site keeps its current behavior");
    return;
  }
  if (d.key_set !== true) {
    el.className = "stat-note warn";
    el.textContent = t("myc.decNoKey",
      "on — set the DECISION_API_KEY slot (Credentials) to activate");
    return;
  }
  el.className = "stat-note";
  el.textContent = t("myc.decOn", "active") + " · " +
    (d.url || "https://jevmodel.org") + " · " +
    (d.model || "jev-latest") + " · " +
    (d.router_model
      ? t("myc.decRouterOn", "router → ") + d.router_model
      : t("myc.decRouterOff", "router off"));
}

function wireDecisionPanel() {
  const toggle = document.getElementById("decToggle");
  if (!toggle || toggle.dataset.wired) return;
  toggle.dataset.wired = "1";
  toggle.addEventListener("click", () => {
    const pressed = toggle.getAttribute("aria-pressed") === "true";
    toggle.setAttribute("aria-pressed", pressed ? "false" : "true");
    decDirty = true;
  });
  ["decUrl", "decModel", "decRouter"].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.addEventListener("input", () => { decDirty = true; });
  });
}

function wireIntentRoute() {
  const btn = document.getElementById("extRouteBtn");
  const input = document.getElementById("extIntent");
  const msg = document.getElementById("extRouteMsg");
  if (!btn || !input || btn.dataset.wired) return;
  btn.dataset.wired = "1";
  const say = (text, kind) => {
    if (!msg) return;
    msg.className = "save-state" + (kind ? " " + kind : "");
    msg.textContent = text;
  };
  const go = async () => {
    const text = (input.value || "").trim();
    if (!text) {
      say(t("ext.routeEmpty", "type a request first"), "err");
      return;
    }
    btn.disabled = true;
    say(t("ext.routeBusy", "routing…"));
    try {
      const res = await commPost("/api/extensions/intent", { text });
      if (!res.ok) { say(commErrorText(res), "err"); return; }
      const body = res.body || {};
      if (body.available !== true) {
        const word = String(body.reason || "unavailable");
        const why = t("ext.reason." + word, word);
        say(t("ext.routeWhy", "no fast path: {r}").replace("{r}", why), "err");
        return;
      }
      setExtTab(String(body.tab || ""));
      const conf = Number(body.confidence);
      say("→ " + t("ext.tab." + body.tab, String(body.tab)) +
          (Number.isFinite(conf) ? " · " + Math.round(conf * 100) + "%" : ""));
    } finally {
      btn.disabled = false;
    }
  };
  btn.addEventListener("click", () => { go(); });
  input.addEventListener("keydown", (e) => {
    if (e.key !== "Enter") return;
    e.preventDefault();
    go();
  });
}

/* =========================================================================
   batch 4-5 — frontend touch four (interaction density, render layer only).
   No framework, no plugin, no API / SSE / `ids`-identity change: this block
   only adds paint, focus and pointer handling on the existing surfaces.
   The visual language is untouched — paper #fcfcfa, logo blue #2892ff,
   navy ink #001633, cyan #70e4fd, rule #a5b7ca, warm accent #e98667
   (decorative edge/fill ONLY: the amber strip's text is navy #001633 on
   #f9ebe5 = 15.5:1 and its chip ink #a05a04 on #fff = 5.3:1).
   ========================================================================= */

/* ------------------------------------- 3. one-line folded reasoning ----- */
function paintFold(btn) {
  const f = btn._fold || { text: "", rows: [] };
  const open = btn.getAttribute("aria-expanded") === "true";
  const n = f.rows.length;
  const count = t("chat.foldRows", "{n} folded rows").replace("{n}", String(n));
  btn.textContent = "";
  const tag = document.createElement("span");
  tag.className = "cr-tag";
  tag.textContent = f.text
    ? t("chat.foldReason", "reasoning")
    : t("chat.foldTool", "tool activity");
  const prev = document.createElement("span");
  prev.className = open ? "cr-prev is-full" : "cr-prev";
  if (open) {
    prev.textContent = f.text || count;
  } else if (f.text) {
    const line = String(f.text).split("\n").find(s => s.trim()) || "";
    prev.textContent = line.trim().slice(0, 110);
  } else {
    prev.textContent = count;
  }
  const caret = document.createElement("span");
  caret.className = "cr-caret";
  caret.setAttribute("aria-hidden", "true");
  caret.textContent = "▸";
  btn.appendChild(tag);
  btn.appendChild(prev);
  btn.appendChild(caret);
}

/* The ONE fold control, used by both surfaces: a history run of interim
   assistant rows (the rows stay DIRECT children of #chatLog so the
   older-page prepend ref keeps working) and the live turn's pre-tool
   narration (no rows — its full text IS the body). */
function chatFoldButton(text, rows) {
  const btn = document.createElement("button");
  btn.type = "button";
  btn.className = "chat-fold";
  btn.setAttribute("aria-expanded", "false");
  btn.title = t("chat.foldToggle", "show or hide the folded rows");
  btn._fold = { text: text || "", rows: rows || [] };
  btn.addEventListener("click", () => {
    const open = btn.getAttribute("aria-expanded") !== "true";
    btn.setAttribute("aria-expanded", open ? "true" : "false");
    btn._fold.rows.forEach(r => r.classList.toggle("is-folded", !open));
    paintFold(btn);
  });
  paintFold(btn);
  return btn;
}

function foldRepaint() {
  document.querySelectorAll(".chat-fold").forEach(paintFold);
}

/* Live turn: everything the model narrated BEFORE its next tool call moves
   out of the answer bubble into one quiet folded line above the tool line.
   The `done` frame still replaces the bubble with the authoritative answer,
   so nothing is lost and nothing is duplicated. Returns the new offset. */
function chatReasonFold(bubble, acc, folded) {
  const chunk = acc.slice(folded);
  if (!chunk.trim()) return folded;
  const log = document.getElementById("chatLog");
  const row = bubble ? bubble.parentElement : null;
  if (!log || !row || row.parentNode !== log) return folded;
  log.insertBefore(chatFoldButton(chunk, []), row);
  bubble.textContent = "";
  return acc.length;
}

/* History: within every run of consecutive assistant rows, the LAST row
   carrying text is the turn's answer — everything else (interim narration,
   tool-only iterations, empty bubbles) folds into one line. The log's NEWEST
   row is never folded: it can be the LIVE pending bubble mid-turn. */
function foldHistoryRows() {
  const log = document.getElementById("chatLog");
  if (!log) return;
  // idempotent: unwrap every previous fold, then re-group the whole log
  log.querySelectorAll(".chat-fold").forEach(b => b.remove());
  log.querySelectorAll(".chat-row.is-folded")
    .forEach(r => r.classList.remove("is-folded"));
  const kids = Array.prototype.slice.call(log.children);
  const last = log.lastElementChild;
  let i = 0;
  while (i < kids.length) {
    const k = kids[i];
    if (!(k.classList && k.classList.contains("chat-row") &&
          k.classList.contains("assistant"))) { i++; continue; }
    let j = i;
    while (j < kids.length && kids[j].classList &&
           kids[j].classList.contains("chat-row") &&
           kids[j].classList.contains("assistant")) j++;
    const run = kids.slice(i, j);
    i = j;
    if (!run.length) continue;
    const text = r => {
      const b = r.querySelector(".chat-bubble");
      return b ? b.textContent.trim() : "";
    };
    let keep = -1;
    for (let n = run.length - 1; n >= 0; n--) {
      if (text(run[n])) { keep = n; break; }
    }
    const anchor = keep >= 0 ? run[keep] : null;
    const fold = run.filter(r => r !== anchor && r !== last);
    if (!fold.length) continue;
    let sample = "";
    for (const r of fold) { const s = text(r); if (s) { sample = s; break; } }
    const btn = chatFoldButton(sample, fold);
    log.insertBefore(btn, fold[0]);
    fold.forEach(r => r.classList.add("is-folded"));
  }
}

/* ------------------------------------------ 2. Ctrl/Cmd+K palette -------- */
var cmdkOpen = false, cmdkActive = 0, cmdkFiltered = [], cmdkReturnFocus = null;

function cmdkPickModel(m) {
  setView("chat", true);                 // the picker only lives in Chat
  const sel = document.getElementById("chatModel");
  if (!sel) return;
  if (!Array.from(sel.options).some(o => o.value === m)) chatModelOptions();
  sel.value = m;
  sel.dispatchEvent(new Event("change"));
}

/* v0.5.125: the Settings view inside the command palette.

   A novice types what they are looking for ("telegram", "api key", a
   Chinese synonym from the zh pack) and lands on the CARD that owns it — or
   on a single ROW inside that card.
   The index is built from the live DOM at open time, so:
     * it follows the active locale pack for free (no duplicated titles),
     * it can never drift from the cards that actually exist,
     * a card the tier/group/search fold hides is still offered — the jump
       REVEALS it (tier flips to advanced when needed, filters clear), which
       is exactly what a search result should do.
   Empty query keeps the historical palette untouched: card entries appear
   only once something is typed (see cmdkRecords), so Ctrl+K with no text
   still shows views -> models -> actions, byte-for-byte. */
let cmdkSpotTimer = null;

function cmdkCardRows(card) {
  // Row labels + field placeholders are the searchable surface of a card.
  // Only REAL rows count (a .stat-note paragraph would match everything).
  const out = [];
  card.querySelectorAll(".ctl-row").forEach(row => {
    const label = row.querySelector("label, .ctl-label");
    const text = ((label && label.textContent) || "").trim();
    const input = row.querySelector("input, select, textarea");
    if (!text && !input) return;
    out.push({ text: text || (input.placeholder || ""), row, input });
  });
  return out;
}

const CMDK_GROUPS = {
  general: ["set.grp.general", "General"],
  model: ["set.group.model", "Model"],
  services: ["set.grp.services", "Services"],
  creds: ["set.grp.creds", "Credentials & channels"],
};

function cmdkGroupName(card) {
  const groups = ((card.dataset.setgroup || "general").split(/\s+/))
    .filter(Boolean);
  const hit = groups.find(g => CMDK_GROUPS[g]);
  if (!hit) return t("cmdk.groupSettings", "Settings");
  return t(CMDK_GROUPS[hit][0], CMDK_GROUPS[hit][1]);
}

function cmdkSpotlight(card, row) {
  if (!card) return;
  card.classList.add("is-spot");
  if (row) row.classList.add("is-spot-row");
  if (cmdkSpotTimer) clearTimeout(cmdkSpotTimer);
  cmdkSpotTimer = setTimeout(() => {
    card.classList.remove("is-spot");
    if (row) row.classList.remove("is-spot-row");
    cmdkSpotTimer = null;
  }, 2200);
  try { card.scrollIntoView({ block: "center",
      behavior: reduced ? "auto" : "smooth" }); } catch (e) { card.scrollIntoView(); }
}

function cmdkGotoSettings(cardId, rowIndex) {
  setView("settings", true);
  // a Guided-hidden card must exist before it can be scrolled to: the tier
  // is remembered per browser, and the operator just asked for this card.
  if (setTier !== "advanced" && GUIDED_CARDS.indexOf(cardId) < 0) {
    setTier = "advanced";
    try { localStorage.setItem(SET_TIER_KEY, "advanced"); } catch (e) {}
  }
  setGroup = "all";
  document.querySelectorAll(".set-chip").forEach(b =>
    b.classList.toggle("is-active", b.dataset.setfilter === "all"));
  const searchEl = document.getElementById("setSearch");
  if (searchEl) searchEl.value = "";     // an old in-view filter would hide it
  applyTier();
  setApplyFilter();
  const card = document.getElementById(cardId);
  if (!card) return;
  const rows = cmdkCardRows(card);
  const hit = (typeof rowIndex === "number" && rowIndex >= 0)
    ? rows[rowIndex] : null;
  cmdkSpotlight(card, hit ? hit.row : null);
  if (hit && hit.input) {
    openFolds(hit.input);      // the row may live in a closed fold
    try { hit.input.focus({ preventScroll: true }); } catch (e) { hit.input.focus(); }
  }
}

function cmdkSettingsEntries(q) {
  /* Card entries when the box is empty? No — see cmdkRecords(). Here we build
     the full record set once; the caller decides what an empty query shows. */
  const grid = document.querySelector("#view-settings .set-grid");
  const out = [];
  if (!grid) return out;
  grid.querySelectorAll(":scope > .card").forEach(card => {
    if (!card.id) return;
    const h2 = card.querySelector("h2");
    const title = ((h2 && h2.textContent) || "").trim();
    if (!title) return;
    const rows = cmdkCardRows(card);
    const alias = t("cmdk.alias." + card.id, "");
    const rowWords = rows.map(r => r.text).join(" ");
    const placeholders = rows.map(r => (r.input && r.input.placeholder) || "")
      .join(" ");
    out.push({
      g: "settings", gk: "cmdk.groupSettings", gl: "Settings",
      label: title, hint: cmdkGroupName(card),
      keys: ["settings " + card.id, title, alias, rowWords, placeholders]
        .join(" "),
      settingsCard: card.id, rowIndex: -1,
      run: () => cmdkGotoSettings(card.id, -1),
    });
    // one entry per row so "telegram bot token" can land INSIDE the card
    rows.forEach((r, idx) => {
      if (!r.text) return;
      out.push({
        g: "settings", gk: "cmdk.groupSettings", gl: "Settings",
        label: r.text, hint: title,
        keys: title + " " + r.text + " " + alias + " " +
              ((r.input && r.input.placeholder) || ""),
        settingsCard: card.id, rowIndex: idx,
        run: () => cmdkGotoSettings(card.id, idx),
      });
    });
  });
  return out;
}

function cmdkItems() {

  const items = [];
  document.querySelectorAll(".nav-item[data-view]").forEach(b => {
    // a nav item the region gate hid must not be offered — the jump would
    // silently resolve to Overview and the palette would be lying
    if (b.hidden || b.classList.contains("is-hidden")) return;
    const lab = b.querySelector(".nav-label");
    const label = ((lab && lab.textContent) || b.dataset.view || "").trim();
    if (!label) return;
    items.push({ g: "views", gk: "cmdk.groupViews", gl: "Views",
                 label, hint: b.dataset.view,
                 keys: "goto view " + b.dataset.view,
                 run: () => setView(b.dataset.view, true) });
  });
  const mc = (settings && typeof settings === "object" && settings.mycore) || {};
  (Array.isArray(mc.models) ? mc.models : []).forEach(m => {
    const s = String(m);
    if (!s) return;
    items.push({ g: "models", gk: "cmdk.groupModels", gl: "Models",
                 label: s, hint: "", keys: "model " + s,
                 run: () => cmdkPickModel(s) });
  });
  const act = (label, keys, run) => items.push({
    g: "actions", gk: "cmdk.groupActions", gl: "Actions",
    label, hint: "", keys, run });
  act(t("chat.clear", "NEW SESSION"), "new session clear transcript start",
      () => { setView("chat", true); chatClear(); });
  act(t("cmdk.focus", "focus the chat composer"),
      "focus chat input composer textbox",
      () => { setView("chat", true);
              const i = document.getElementById("chatInput");
              if (i) i.focus(); });
  act(t("cmdk.upd", "check for updates"), "update version check upgrade",
      () => { updateCheck(); });
  act(t("cmdk.lang", "switch language"), "language lang english chinese",
      () => { const b = document.getElementById("langBtn");
              if (b) b.click(); });
  return items;
}

/* Simple subsequence scorer: exact > prefix > substring > fuzzy, with a
   bonus for word starts and a penalty for wide gaps. Zero keeps the
   natural (grouped) order when the box is empty. */
function cmdkScore(q, s) {
  if (!q) return 0;
  const hay = s.toLowerCase();
  const needle = q.toLowerCase();
  if (hay === needle) return 10000;
  if (hay.startsWith(needle)) return 9000 - hay.length;
  const at = hay.indexOf(needle);
  if (at >= 0) return 8000 - at;
  let i = 0, sc = 0, last = -1, gaps = 0;
  for (let k = 0; k < needle.length; k++) {
    const j = hay.indexOf(needle[k], i);
    if (j < 0) return -1;
    sc += (j === last + 1) ? 6 : 2;
    if (j === 0 || " -_./·(".indexOf(hay[j - 1]) >= 0) sc += 5;
    gaps += j - i;
    last = j;
    i = j + 1;
  }
  return Math.max(1, sc - gaps);
}

/* Settings hits are matched literally, word by word: a novice typing
   "telegram" wants the Telegram rows, not every card whose letters happen to
   appear in that order (the fuzzy scorer is tuned for short curated keys like
   "settings"/"chat"). Every typed word must appear as a substring, and the
   whole phrase scores higher than the individual words so an exact title
   still ranks first. */
function cmdkSettingsScore(q, hay) {
  const words = String(q || "").toLowerCase().split(/\s+/).filter(Boolean);
  if (!words.length) return -1;
  const h = String(hay || "").toLowerCase();
  let total = 0;
  for (const w of words) {
    if (h.indexOf(w) < 0) return -1;
    const one = cmdkScore(w, h);
    total += one > 0 ? one : 1;
  }
  return total + (h.indexOf(words.join(" ")) >= 0 ? 500 : 0);
}

function cmdkPaint() {
  const input = document.getElementById("cmdkInput");
  const list = document.getElementById("cmdkList");
  if (!input || !list) return;
  const opts = Array.prototype.slice.call(
    list.querySelectorAll('[role="option"]'));
  if (!opts.length) {
    cmdkActive = -1;
    input.removeAttribute("aria-activedescendant");
    return;
  }
  if (cmdkActive < 0 || cmdkActive >= opts.length) cmdkActive = 0;
  opts.forEach((o, i) => {
    const on = i === cmdkActive;
    o.classList.toggle("is-on", on);
    o.setAttribute("aria-selected", on ? "true" : "false");
    if (on) {
      input.setAttribute("aria-activedescendant", o.id);
      const lr = list.getBoundingClientRect();
      const or = o.getBoundingClientRect();
      if (or.top < lr.top + 4) list.scrollTop -= (lr.top + 4 - or.top);
      else if (or.bottom > lr.bottom - 4) list.scrollTop += (or.bottom - lr.bottom + 4);
    }
  });
}

function cmdkRender() {
  const input = document.getElementById("cmdkInput");
  const list = document.getElementById("cmdkList");
  if (!input || !list) return;
  const q = input.value.trim();
  // Empty box = the historical palette (views -> models -> actions). Card and
  // row entries only join once something is typed, which is what keeps a
  // no-query Ctrl+K exactly as it was.
  const items = q ? cmdkItems().concat(cmdkSettingsEntries(q)) : cmdkItems();
  let rows = items.map((it, i) => {
    const hay = it.label + " " + (it.hint || "") + " " + (it.keys || "");
    const sc = it.g === "settings" ? cmdkSettingsScore(q, hay)
                                   : cmdkScore(q, hay);
    return { it, i, s: sc };
  })
    .filter(x => x.s >= 0)
    .sort((a, b) => (b.s - a.s) || (a.i - b.i));
  // A query like "chat" can match a hundred row labels; every CARD that
  // matches stays listed (they are the answer to "where is it"), but the
  // row-level duplicates are capped so the list stays scannable.
  let rowBudget = 8;
  rows = rows.filter(x => {
    if (x.it.g !== "settings" || x.it.rowIndex < 0) return true;
    if (rowBudget <= 0) return false;
    rowBudget -= 1;
    return true;
  });
  cmdkFiltered = rows.map(x => x.it);
  list.textContent = "";
  if (!cmdkFiltered.length) {
    const li = document.createElement("li");
    li.className = "cmdk-empty";
    li.setAttribute("role", "presentation");
    li.textContent = t("cmdk.none", "no match");
    list.appendChild(li);
    cmdkActive = -1;
    input.removeAttribute("aria-activedescendant");
    return;
  }
  let group = null, box = null;
  cmdkFiltered.forEach((it, n) => {
    if (it.g !== group) {
      group = it.g;
      const wrap = document.createElement("li");
      wrap.setAttribute("role", "presentation");
      const ul = document.createElement("ul");
      ul.setAttribute("role", "group");
      ul.setAttribute("aria-label", t(it.gk, it.gl));
      const head = document.createElement("li");
      head.className = "cmdk-grp";
      head.setAttribute("role", "presentation");
      head.textContent = t(it.gk, it.gl);
      ul.appendChild(head);
      wrap.appendChild(ul);
      list.appendChild(wrap);
      box = ul;
    }
    const li = document.createElement("li");
    li.className = "cmdk-item";
    li.id = "cmdk-opt-" + n;
    li.setAttribute("role", "option");
    li.dataset.group = it.g;
    li.setAttribute("aria-selected", "false");
    const lab = document.createElement("span");
    lab.className = "cmdk-label";
    lab.textContent = it.label;
    li.appendChild(lab);
    if (it.hint) {
      const h = document.createElement("span");
      h.className = "cmdk-hint";
      h.textContent = it.hint;
      li.appendChild(h);
    }
    li.addEventListener("click", () => cmdkRun(n));
    box.appendChild(li);
  });
  cmdkActive = 0;
  cmdkPaint();
}

function cmdkMove(d) {
  const list = document.getElementById("cmdkList");
  if (!list) return;
  const n = list.querySelectorAll('[role="option"]').length;
  if (!n) return;
  cmdkActive = (cmdkActive + d + n) % n;
  cmdkPaint();
}

function cmdkRun(i) {
  const it = cmdkFiltered[i];
  if (!it) return;
  cmdkClose();                    // focus goes home FIRST, then the action
  try { it.run(); } catch (e) { /* a broken action must never strand the UI */ }
}

function cmdkShow() {
  if (cmdkOpen) return;
  // never open behind a modal dialog (the top layer would cover it)
  if (document.querySelector("dialog[open]")) return;
  const layer = document.getElementById("cmdkLayer");
  const input = document.getElementById("cmdkInput");
  if (!layer || !input) return;
  cmdkOpen = true;
  cmdkReturnFocus = document.activeElement;
  layer.hidden = false;
  input.value = "";
  input.setAttribute("aria-expanded", "true");
  const btn = document.getElementById("cmdkBtn");
  if (btn) btn.setAttribute("aria-expanded", "true");
  cmdkRender();
  input.focus();
}

function cmdkClose() {
  if (!cmdkOpen) return;
  cmdkOpen = false;
  const layer = document.getElementById("cmdkLayer");
  if (layer) layer.hidden = true;
  const input = document.getElementById("cmdkInput");
  if (input) input.setAttribute("aria-expanded", "false");
  const btn = document.getElementById("cmdkBtn");
  if (btn) btn.setAttribute("aria-expanded", "false");
  const back = cmdkReturnFocus;
  cmdkReturnFocus = null;
  // Esc must land focus back on whatever opened it — never on <body>
  if (back && typeof back.focus === "function" && document.contains(back)) {
    try { back.focus(); } catch (e) { /* detached: fall through */ }
    if (document.activeElement === back) return;
  }
  if (btn) btn.focus();
}

(function wireCmdk() {
  const btn = document.getElementById("cmdkBtn");
  const layer = document.getElementById("cmdkLayer");
  const input = document.getElementById("cmdkInput");
  const panel = layer ? layer.querySelector(".cmdk") : null;
  if (btn) {
    btn.setAttribute("aria-haspopup", "dialog");
    btn.setAttribute("aria-expanded", "false");
    btn.addEventListener("click", () => cmdkShow());
  }
  if (layer && input) {
    // capture phase: one place owns Ctrl/Cmd+K and Esc while the palette is
    // up, and stopping here keeps the palette's Esc from reaching the
    // document Escape handler (which would mark the alert ticker dismissed)
    document.addEventListener("keydown", e => {
      if (e.isComposing) return;
      if ((e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey &&
          String(e.key || "").toLowerCase() === "k") {
        e.preventDefault();
        if (cmdkOpen) cmdkClose(); else cmdkShow();
        return;
      }
      if (e.key === "Escape" && cmdkOpen) {
        e.preventDefault();
        e.stopPropagation();
        cmdkClose();
      }
    }, true);
    input.addEventListener("input", () => cmdkRender());
    input.addEventListener("keydown", e => {
      if (e.key === "ArrowDown") { e.preventDefault(); cmdkMove(1); }
      else if (e.key === "ArrowUp") { e.preventDefault(); cmdkMove(-1); }
      else if (e.key === "Enter") { e.preventDefault(); cmdkRun(cmdkActive); }
      else if (e.key === "Tab") {
        // focus trap: the input is the only tabbable node in the layer
        e.preventDefault();
        input.focus();
      }
    });
    layer.addEventListener("mousedown", e => {
      if (e.target === layer) { e.preventDefault(); cmdkClose(); return; }
      if (e.target !== input) { e.preventDefault(); input.focus(); }
    });
    if (panel) {
      panel.addEventListener("click", e => {
        if (e.target === panel) cmdkClose();
      });
    }
  }
})();

/* --------------------------------- 4. spring bottom sheet (<=760px) ------ */
(function wireSheetGrip() {
  const grip = document.getElementById("memGrip");
  const dlg = document.getElementById("memForgetDialog");
  if (!grip || !dlg) return;
  let startY = null, dy = 0;
  const settle = () => {
    dlg.classList.remove("is-dragging", "is-closing");
    dlg.style.transform = "";
  };
  grip.addEventListener("pointerdown", e => {
    if (!dlg.open) return;
    startY = e.clientY;
    dy = 0;
    dlg.classList.add("is-dragging");   // kills the entrance spring mid-flight
    try { grip.setPointerCapture(e.pointerId); } catch (err) { /* optional */ }
    e.preventDefault();
  });
  grip.addEventListener("pointermove", e => {
    if (startY === null) return;
    dy = Math.max(0, e.clientY - startY);
    dlg.style.transform = "translateY(" + dy + "px)";
  });
  const release = () => {
    if (startY === null) return;
    startY = null;
    const far = dy > 80;               // past the threshold = let it go
    dlg.classList.remove("is-dragging");
    dlg.style.transform = "";
    if (!far) return;                  // springs back via .mem-dialog's curve
    dlg.classList.add("is-closing");
    let ended = false;
    const done = () => {
      if (ended) return;
      ended = true;
      if (dlg.open) memForgetClose();  // the `close` event settles the styles
      settle();
    };
    dlg.addEventListener("transitionend", done, { once: true });
    setTimeout(done, 320);             // reduced motion: no transition fires
  };
  grip.addEventListener("pointerup", release);
  grip.addEventListener("pointercancel", release);
  dlg.addEventListener("close", settle);
})();

/* --- novice car B+C: the first-run checklist + provider presets ----------
   B: ONE novice path with LIVE status for the three things that make the
   product actually work: a reachable model, a first reply in Chat, and a
   bot on the phone. Every state is read from real console faces:
     GET /api/setup        -> web/server.py:8505 -> collect_setup() (8123):
                              model_endpoint state, tg slots, service state
     GET /api/channels     -> web/server.py:8599 -> collect_channels() (5836):
                              per-route {name, enabled, configured}
     GET /api/chat/history -> web/server.py:8540 -> chat_history() (5279):
                              an assistant turn exists
   Honest by contract: an unreadable source renders "couldn't check" (the
   `unknown` class) — never a fake tick — and the routes list says
   configured / not configured per route (Telegram first, then the channel
   rows) from those same reads. Dismissal lives in localStorage
   `aidog_nb_steps` (independent of the welcome's `aidog_nb_seen`), local
   only, never telemetry.
   C: cloud provider presets next to the shipped LOCAL ones. A base_url is
   NEVER invented: each URL below was verified 2026-12-04 from the
   provider's own public documentation (citation inline); "Any endpoint"
   fills nothing and only focuses the field. A preset only FILLS #mycUrl
   (+ the model placeholder) and raises dirty through the normal input
   event — saveSettings() stays the single writer, nothing is written
   until SAVE, and nothing reaches the network on click: the model
   directory read stays the operator's own explicit DISCOVER (the
   Bearer-gated POST /api/models/discover seam it always had), with the
   manual #mycModel field as the always-available fallback.
   Placed BEFORE the boot sequence: setView()/loadLang() run during boot
   and read `nbsLoaded` (a `let` — TDZ would kill the whole boot). */
const NBS_KEY = "aidog_nb_steps";   // dismissal only — never a status cache
let nbsLoaded = false;              // the card has been opened at least once
let nbsBusy = false;                // a refresh is in flight
let nbsSetupRead = false;           // readSetup has completed at least once
let nbsChat = undefined;            // undefined=checking · null=unreadable · true/false
let nbsChanRows = undefined;        // undefined=checking · null=unreadable · array
let nbsModelPhKey = "";             // pack key of the preset model placeholder ("" = pack default)
const NBS_MODEL_PH_FB = "model id from the provider (DISCOVER lists them)";

function nbsDismissed() {
  try { return localStorage.getItem(NBS_KEY) === "1"; }
  catch (e) { return false; }        // private mode: the card simply shows
}

function nbsSetupUsable() { return nbsSetupRead && !!setupData; }

function nbsTgState() {
  /* 0.5.122 (novice item): the three states the old single boolean hid —
     "token set" and "allowlist set" are two DIFFERENT steps, and a token
     without an allowlist is not "configured", it is a half-done setup whose
     service refuses to poll (fail-closed). null = the read did not answer. */
  if (!nbsSetupUsable() || !Array.isArray(setupData.items)) return null;
  const tok = setupData.items.find(i => i && i.id === "tg_token");
  const al = setupData.items.find(i => i && i.id === "tg_allowlist");
  if (!tok || !al) return null;
  return { token: tok.state === "set", allow: al.state === "set" };
}

function nbsTgConfigured() {
  const st = nbsTgState();
  return st ? (st.token && st.allow) : null;
}

function nbsCheckingFace() {
  return { cls: "pending", text: t("act.checking", "checking…") };
}

function nbsUnknownFace() {
  return { cls: "unknown", text: t("nbs.unknown", "couldn't check") };
}

function nbsModelFace() {
  if (!nbsSetupRead) return nbsCheckingFace();
  if (!setupData) return nbsUnknownFace();
  const items = Array.isArray(setupData.items) ? setupData.items : [];
  const it = items.find(x => x && x.id === "model_endpoint");
  if (!it) return nbsUnknownFace();
  if (it.state === "reachable")
    return { cls: "done", text: t("act.st.reachable", "reachable ✓") };
  return { cls: "pending", text: actChipText(it.state) };  // server word, verbatim
}

function nbsChatFace() {
  if (nbsChat === undefined) return nbsCheckingFace();
  if (nbsChat === null) return nbsUnknownFace();
  if (nbsChat) return { cls: "done", text: t("nbs.chatOk", "replied ✓") };
  return { cls: "pending", text: t("nbs.chatNone", "no reply yet") };
}

function nbsBotFace() {
  const setupOk = nbsSetupUsable();
  const chanOk = Array.isArray(nbsChanRows);
  const svc = setupOk ? String(setupData.service || "") : "";
  let live = false;
  if (setupOk && nbsTgConfigured() === true && svc === "running") live = true;
  if (!live && chanOk) {
    for (const r of nbsChanRows) {
      if (!r || r.enabled !== true || r.configured !== true) continue;
      // The webhook inbound is served by THIS console process; every other
      // route is polled by the chat service — so a non-webhook route counts
      // only while the service runs.
      if (r.name === "webhook" || svc === "running") { live = true; break; }
    }
  }
  if (live) return { cls: "done", text: t("nbs.botOk", "connected ✓") };
  if (!nbsSetupRead || nbsChanRows === undefined) return nbsCheckingFace();
  // 0.5.122: name the ONE missing step instead of a flat "not connected yet"
  // — the checklist is the novice's map, so it must say which line to fill
  // (a token with no allowlist is a half-done setup, never a green light).
  const st = setupOk ? nbsTgState() : null;
  if (st && !st.token)
    return { cls: "pending", text: t("nbs.botNoToken",
      "Telegram token not set — Settings → Telegram") };
  if (st && !st.allow)
    return { cls: "pending", text: t("nbs.botNoAllow",
      "allowed users not set — Settings → Telegram") };
  if (st && st.token && st.allow && svc !== "running")
    return { cls: "pending", text: t("nbs.botNoService",
      "configured — the chat service is not running") };
  if (setupOk && chanOk) return { cls: "pending", text: t("nbs.botNone", "not connected yet") };
  return nbsUnknownFace();
}

function nbsPaintStep(name, face) {
  const li = document.querySelector('#nbSteps [data-nbs="' + name + '"]');
  if (!li) return;
  li.classList.remove("is-done", "is-pending", "is-unknown");
  li.classList.add("is-" + face.cls);
  const mark = li.querySelector(".nbs-mark");
  if (mark) mark.textContent = face.cls === "done" ? "\u2713"
    : face.cls === "unknown" ? "?" : "\u25cb";
  const st = li.querySelector(".nbs-state");
  if (st) {
    st.className = "nbs-state" + (face.cls === "unknown" ? " unknown" : "");
    st.textContent = face.text;
  }
}

function nbsRoutesPaint() {
  const box = document.getElementById("nbsRoutes");
  if (!box) return;
  const chips = [];
  const push = (name, text, cls) => chips.push(
    '<span class="chip' + (cls ? " " + cls : "") + '">' +
    (name ? escapeHtml(name) + " \u00b7 " : "") + escapeHtml(text) + "</span>");
  // Telegram first — it is NOT one of the /api/channels rows.
  if (nbsSetupRead) {
    if (setupData) {
      const ok = nbsTgConfigured();
      if (ok === null) push("Telegram", t("nbs.unknown", "couldn't check"), "st-off");
      else push("Telegram",
        t(ok ? "chan.st.configured" : "chan.st.unconfigured",
          ok ? "configured" : "not configured"), ok ? "st-ok" : "st-off");
    } else {
      push("Telegram", t("nbs.unknown", "couldn't check"), "st-off");
    }
  }
  if (Array.isArray(nbsChanRows)) {
    for (const r of nbsChanRows) {
      if (!r || !r.name) continue;
      const on = r.enabled === true, cfg = r.configured === true;
      const text = !on ? t("chan.st.disabled", "disabled")
        : cfg ? t("chan.st.configured", "configured")
        : t("chan.st.unconfigured", "not configured");
      push(String(r.name), text, on && cfg ? "st-ok" : "st-off");
    }
  } else if (nbsChanRows === null) {
    push("", t("nbs.unknown", "couldn't check"), "st-off");
  }
  // Round 2 (0.5.128): nine channel chips painted three rows before any
  // content. Connected channels keep their own chip; the rest fold behind one
  // counting toggle whose hidden list stays in the DOM, so the honest
  // per-channel state is still readable (and testable) while collapsed.
  const live = chips.filter(c => c.indexOf("st-ok") !== -1);
  const rest = chips.filter(c => c.indexOf("st-ok") === -1);
  let html = live.join("");
  if (rest.length) {
    const name = t("nbs.more", "+{n} not connected").replace("{n}", String(rest.length));
    html += '<button class="chip nbs-more" type="button" aria-expanded="false">' +
      escapeHtml(name) + "</button>" +
      '<span class="nbs-off" hidden>' + rest.join("") + "</span>";
  }
  box.innerHTML = html;
  box.hidden = chips.length === 0;
  const more = box.querySelector(".nbs-more");
  if (more) {
    more.addEventListener("click", () => {
      const off = box.querySelector(".nbs-off");
      if (!off) return;
      const open = off.hidden;
      off.hidden = !open;
      more.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }
}

function nbsPaint() {
  const card = document.getElementById("nbSteps");
  if (!card || !nbsLoaded || nbsDismissed()) return;
  if (nbsBusy) {
    const chk = nbsCheckingFace();
    nbsPaintStep("model", chk);
    nbsPaintStep("chat", chk);
    nbsPaintStep("bot", chk);
    const box = document.getElementById("nbsRoutes");
    if (box) { box.hidden = true; box.textContent = ""; }
    return;
  }
  nbsPaintStep("model", nbsModelFace());
  nbsPaintStep("chat", nbsChatFace());
  nbsPaintStep("bot", nbsBotFace());
  nbsRoutesPaint();
}

async function nbsReadSetup() {
  // The SAME deduped read the activation card uses — one /api/setup per
  // flight, no second status line of our own.
  if (!setupRequest) {
    setupRequest = readSetup().finally(() => { setupRequest = null; });
  }
  return setupRequest;
}

async function nbsReadChannels() {
  try {
    const res = await fetch("/api/channels");
    if (!res.ok) throw new Error("http " + res.status);
    const body = await res.json();
    // collect_channels failure paths carry `note` (module/status unavailable)
    // — an honest "couldn't check", never "no routes".
    if (!body || !Array.isArray(body.channels) || body.note) {
      nbsChanRows = null; return;
    }
    nbsChanRows = body.channels;
  } catch (e) { nbsChanRows = null; }
}

async function nbsReadChat() {
  let before = null;
  for (let page = 0; page < 3; page++) {
    let url = "/api/chat/history?limit=500";
    if (before !== null) url += "&before=" + before;
    try {
      const res = await fetch(url);
      if (!res.ok) throw new Error("http " + res.status);
      const h = await res.json();
      if (!h || !Array.isArray(h.messages)) throw new Error("shape");
      if (h.messages.some(m => m && m.role === "assistant")) { nbsChat = true; return; }
      if (h.has_more !== true || !h.messages.length) { nbsChat = false; return; }
      before = h.messages[0].id;      // oldest id of this page -> strictly older
    } catch (e) { nbsChat = null; return; }
  }
  nbsChat = null;   // page cap hit without seeing the whole transcript — honest unknown
}

async function nbsRefresh() {
  const card = document.getElementById("nbSteps");
  if (!card || nbsDismissed() || nbsBusy) return;
  nbsBusy = true;
  nbsLoaded = true;
  card.hidden = false;
  nbsPaint();                       // honest "checking…" until the reads land
  const retry = document.getElementById("nbsRecheck");
  if (retry) retry.disabled = true;
  try {
    await Promise.all([nbsReadSetup(), nbsReadChannels(), nbsReadChat()]);
  } finally {
    nbsBusy = false;
    if (retry) retry.disabled = false;
  }
  nbsPaint();
}

function nbsOnSetup() {
  nbsSetupRead = true;              // called from readSetup on EVERY path
  if (nbsBusy || !nbsLoaded || nbsDismissed()) return;
  nbsPaint();
}

function nbsRelang() {
  const mEl = document.getElementById("mycModel");
  if (mEl && nbsModelPhKey) mEl.placeholder = t(nbsModelPhKey, NBS_MODEL_PH_FB);
  if (nbsLoaded && !nbsDismissed()) nbsPaint();
}

function nbsGoBot() {
  setView("settings", true);
  requestAnimationFrame(() => {
    const list = document.getElementById("tgCredList");
    const row = list && !list.hidden
      ? list.querySelector('[data-slot="MYCORE_TG_TOKEN"]') : null;
    if (row) { actFocusEl(row); return; }
    const card = document.getElementById("tgCard");
    if (card) {
      // same reveal as fleetGoApprovals: a filtered card must not stay invisible
      card.classList.remove("is-filtered");
      card.scrollIntoView({ block: "center" });
      card.classList.add("is-focus");
      setTimeout(() => card.classList.remove("is-focus"), 2400);
    }
  });
}

const nbsDismissEl = document.getElementById("nbsDismiss");
if (nbsDismissEl) nbsDismissEl.addEventListener("click", () => {
  try { localStorage.setItem(NBS_KEY, "1"); }
  catch (e) { /* private mode: this visit only */ }
  const card = document.getElementById("nbSteps");
  if (card) card.hidden = true;
});
const nbsRecheckEl = document.getElementById("nbsRecheck");
if (nbsRecheckEl) nbsRecheckEl.addEventListener("click", () => nbsRefresh());
const nbsModelGoEl = document.getElementById("nbsModelGo");
if (nbsModelGoEl) nbsModelGoEl.addEventListener("click", () =>
  actFix("model_endpoint"));
const nbsChatGoEl = document.getElementById("nbsChatGo");
if (nbsChatGoEl) nbsChatGoEl.addEventListener("click", () => setView("chat", true));
const nbsBotGoEl = document.getElementById("nbsBotGo");
if (nbsBotGoEl) nbsBotGoEl.addEventListener("click", nbsGoBot);

/* --- car C: LLM provider presets (owner ask) ---------------------------
   The cloud doors next to the shipped LOCAL ones (the free keyless
   gateway stays the FIRST button a novice sees — presetOaiBtn above).
   Citations are the verification, not a promise of uptime: */
const CLOUD_PRESETS = {
  // Verified 2026-12-04 from https://openrouter.ai/docs/quickstart — the
  // OpenAI SDK example there sets base_url = "https://openrouter.ai/api/v1".
  openrouter: { url: "https://openrouter.ai/api/v1" },
  // Verified 2026-12-04 from https://tokenshubs.com/llms.txt — "OpenAI SDK
  // base URL: https://api.tokenshubs.com/v1 (do not duplicate /v1)".
  tokenshubs: { url: "https://api.tokenshubs.com/v1" },
};

function presetCloud(kind) {
  const p = CLOUD_PRESETS[kind];
  const urlEl = document.getElementById("mycUrl");
  if (!p || !urlEl) return;          // unknown preset: nothing filled, nothing broken
  presetClearStaleKey(p.url);
  urlEl.value = p.url;
  urlEl.dispatchEvent(new Event("input", { bubbles: true }));  // dirty -> SAVE bar -> saveSettings
  nbsModelPhKey = "myc.modelPhCloud";
  const mEl = document.getElementById("mycModel");
  if (mEl) mEl.placeholder = t(nbsModelPhKey, NBS_MODEL_PH_FB);
  presetMsgState = { custom: "myc.presetCloudMsg",
    fb: "endpoint filled — paste your API key, press DISCOVER to list models, then press SAVE" };
  paintPresetMsg();
}

function presetManual() {
  const urlEl = document.getElementById("mycUrl");
  // Never invent a URL: focus + select so the operator's own value replaces
  // whatever is there. Nothing changes until they type and press SAVE.
  if (urlEl) { urlEl.focus(); try { urlEl.select(); } catch (e) { /* no selection support */ } }
  presetMsgState = { custom: "myc.presetManualMsg",
    fb: "type your OpenAI-compatible base URL, then press SAVE" };
  paintPresetMsg();
}

const presetOrEl = document.getElementById("presetOrBtn");
if (presetOrEl) presetOrEl.addEventListener("click", () => presetCloud("openrouter"));
const presetThEl = document.getElementById("presetThBtn");
if (presetThEl) presetThEl.addEventListener("click", () => presetCloud("tokenshubs"));
const presetAnyEl = document.getElementById("presetAnyBtn");
if (presetAnyEl) presetAnyEl.addEventListener("click", presetManual);

wireIntentRoute();
wireBackup();
wireRoundC();                // round C: P4 disclosure + P6 sticky save bar

const startLang = QS_LANG || localStorage.getItem(LANG_KEY) || browserLang();
runBoot();
setView(currentView, false);      // deep link applied before the first paint
loadLang(startLang);
loadSettings().then(() => { scheduleRefresh(); renderVoice(); initSettingsPanels(); renderExtensions(); associateSettingsLabels(); });
refreshStatus(); refreshUsage(); refreshSelf(); refreshEvents(); refreshVersion(); refreshSkills();
wireSkillsActions();        // car H: chips / install / switch / remove (once)
refreshControl();      // car 7 (D11): tail row + guardrails status at boot
loadSkillsRemote();  // car 5: per-skill availability for the ORCHESTRATION row
refreshEvolution();
refreshCron();           // cron list for the Overview card (+ delete row)
refreshCheckpoints();    // X10: checkpoint catalog (Overview, metadata only)
refreshProfiles();       // X11: profile catalog (Settings, read-only)
refreshMission();        // mission board: honest idle until the first probe
refreshSetup();          // activation car: Overview checklist (hidden if 404)
loadChatHistory();   // console session restored at boot (read-only route)
refreshCompanion();  // A-6: the companion chip's first honest reading
setInterval(refreshCompanion, 20000);   // presence follows the turn cadence
refreshVoiceCap();   // engine status visible before the first orb tap (#4)
refreshCaps();       // media face: stt/image presence for the chat cards
renderExchange();    // exchange panel paints its honest fallback at once
renderExtensions();  // car D: the curated board renders from settings
refreshJourney();    // car D: adoption ladder + moments (local facts)
wireExNav();         // 0.5.56: group chips + search + exchange nav toggle

/* --- novice pass 2 (2026-12-01): the first-visit welcome ---------------
   The measured problem: a fresh Overview opened on raw technical state
   ("usage source unavailable", "VOICE LOCKED", "0/5 online") with the
   journey card at top=1693px — nothing said WHAT this product is. This
   banner answers that in one sentence and offers ONE next step.
   State is localStorage `aidog_nb_seen`, per browser and local only —
   never telemetry. The CTA marks it too, so nobody is welcomed twice.
   Deliberately at TOP LEVEL and not inside the skipboot branch: skipboot
   only skips the boot animation and must not change what a visitor sees. */
const NB_KEY = "aidog_nb_seen";

function nbSeen() {
  try { return localStorage.getItem(NB_KEY) === "1"; }
  catch (e) { return false; }        // private mode: welcome every visit
}

function nbHide() {
  const el = document.getElementById("nbWelcome");
  if (el) el.hidden = true;
}

function nbPaint() {
  const el = document.getElementById("nbWelcome");
  if (el) el.hidden = nbSeen();
}

function nbDismiss() {
  try { localStorage.setItem(NB_KEY, "1"); }
  catch (e) { /* private mode: this visit only */ }
  nbHide();
}

nbPaint();
const nbDismissEl = document.getElementById("nbDismiss");
if (nbDismissEl) nbDismissEl.addEventListener("click", nbDismiss);
const nbGoEl = document.getElementById("nbGo");
if (nbGoEl) nbGoEl.addEventListener("click", () => {
  nbDismiss();
  setView("chat", true);
});

/* --- novice pass 2 item 3 (2026-12-01): Help as the "I'm lost" hub -----
   Help opened straight onto "Telegram commands" — mechanisms, not an
   answer to "how do I start", even though the welcome banner now promises
   "Help is always one click away". This card leads with the journey's OWN
   next step (same jrnData, same JRN_NEXT — never a second copy that could
   drift) plus one action to Chat, and the sections below become reference.
   The span carries only the sentence, so its text compares verbatim with
   #jrnNext in the test. */
function refreshHelpStart() {
  const nextEl = document.getElementById("helpStartNext");
  if (!nextEl) return;
  const d = jrnData;
  const key = (d && typeof d === "object" && d.next) ? d.next : "l4";
  const nx = JRN_NEXT[key] || JRN_NEXT.l4;
  nextEl.textContent = t(nx[0], nx[1]);
  const goEl = document.getElementById("helpStartGo");
  if (goEl) {
    if (nx[2]) {
      goEl.hidden = false;
      goEl.textContent = t("jrn.go", "GO");
      goEl.dataset.jrnGo = nx[2];
    } else {
      goEl.hidden = true;
      goEl.dataset.jrnGo = "";
    }
  }
}

refreshHelpStart();   // paint before the async journey arrives (honest l4)
const nbHelpChat = document.getElementById("helpStartChat");
if (nbHelpChat) nbHelpChat.addEventListener("click", () => setView("chat", true));
const nbHelpGo = document.getElementById("helpStartGo");
if (nbHelpGo) nbHelpGo.addEventListener("click", () => {
  const target = nbHelpGo.dataset.jrnGo;
  if (target) setView(target, true);
});
wireSelfRange();   // C2 B-1: window inputs + quick ranges + JSON export
setInterval(tickClock, 1000); tickClock();
setInterval(refreshUsage, 60000);
setInterval(refreshSelf, 60000);   // v0.5.55 self-metered block rides along
setInterval(refreshEvolution, 60000);
setInterval(refreshEvents, 10000);
setInterval(refreshVersion, 300000);

/* ============================================================= *
 *  Draft E — Counsel authority card (appended; skin layer).     *
 *  Hold-to-seal preview gesture + four guilloche medallions.    *
 *  Defensive by contract: every path guards missing elements,   *
 *  nothing throws, and nothing ever claims a live service or an *
 *  executed action. All visible strings come from the locale    *
 *  packs (auth.* keys). English only in this file per the repo  *
 *  source-language lint. Existing logic above is untouched.     *
 * ============================================================= */
(function () {
  "use strict";

  var HOLD_MS = 1200;                      // Draft E: 1.2s hold to seal
  var SVGNS = "http://www.w3.org/2000/svg";
  var MEDS = ["situation", "memory", "constitution", "authority"];
  var RING_R = 44, RING_LEN = 2 * Math.PI * RING_R;

  var card = document.getElementById("authCard");
  var btn = document.getElementById("authSeal");
  if (!card || !btn) return;               // skin layer: absent card = no-op

  var svg = document.getElementById("authSealSvg");
  var label = document.getElementById("authSealLabel");
  var sub = document.getElementById("authSealSub");
  var hint = document.getElementById("authHint");
  var result = document.getElementById("authResult");
  var toastEl = document.getElementById("authToast");
  var meds = document.getElementById("authMeds");
  var roLbl = document.getElementById("authReadoutLbl");
  var roBody = document.getElementById("authReadoutBody");

  /* locale lookup: same precedence as t(), fail-soft to the English fallback */
  function L(key, fb) {
    try {
      if (typeof dict !== "undefined" && dict && dict[key] !== undefined) {
        return dict[key];
      }
    } catch (e) { /* dict unavailable: fall through */ }
    return fb || key;
  }
  function set(el, key, fb) { if (el) el.textContent = L(key, fb); }

  var state = {
    holding: false,
    sealed: false,
    startT: 0,
    raf: 0,
    p: 0,
    labelKey: "auth.holdLabel",
    subKey: "auth.holdSub",
    hintKey: "auth.hintIdle",
    toastTimer: 0
  };

  /* ---------------------------------------------------------- guilloche --
     Hypotrochoid rosette n,R,d -> SVG path (fill none, stroke currentColor,
     non-scaling-stroke), the Draft E signature engraving. */
  function ros(n, R, d) {
    var r = R / (n + 1), g = R - r, pts = [], i, tt, x, y;
    for (i = 0; i <= 1400; i++) {
      tt = i / 1400 * Math.PI * 2;
      x = g * Math.cos(tt) + d * Math.cos(n * tt);
      y = g * Math.sin(tt) - d * Math.sin(n * tt);
      pts.push(x.toFixed(2) + "," + y.toFixed(2));
    }
    return "M" + pts.join("L");
  }
  function addPath(parent, d, sw) {
    if (!parent) return null;
    var p = document.createElementNS(SVGNS, "path");
    p.setAttribute("d", d);
    p.setAttribute("fill", "none");
    p.setAttribute("stroke", "currentColor");
    p.setAttribute("stroke-width", String(sw || 0.7));
    p.setAttribute("vector-effect", "non-scaling-stroke");
    p.setAttribute("class", "auth-guil");
    parent.appendChild(p);
    return p;
  }
  function addCircle(parent, r, sw, stroke, attrs) {
    if (!parent) return null;
    var c = document.createElementNS(SVGNS, "circle");
    c.setAttribute("r", String(r));
    c.setAttribute("fill", "none");
    c.setAttribute("stroke", stroke);
    c.setAttribute("stroke-width", String(sw));
    var k;
    for (k in attrs) {
      if (Object.prototype.hasOwnProperty.call(attrs, k)) c.setAttribute(k, attrs[k]);
    }
    parent.appendChild(c);
    return c;
  }

  /* medallion rosettes: one lace pattern per posture (Draft E params) */
  if (meds) {
    var svgs = meds.querySelectorAll("svg");
    for (var mi = 0; mi < svgs.length; mi++) {
      (function (s, k) {
        addPath(s, ros(15 - k, 88, 26 - k * 3), 0.8);
        addPath(s, ros(9 + k, 56, 18), 0.7);
        addCircle(s, 22, 1, "currentColor", { class: "auth-med-core" });
      })(svgs[mi], mi);
    }
  }

  /* seal art: engraved rosettes + base ring + coral hold-progress ring */
  var prog = null;
  if (svg) {
    addPath(svg, ros(17, 100, 30), 0.7);
    addPath(svg, ros(11, 66, 20), 0.7);
    addCircle(svg, RING_R, 3, "currentColor", { opacity: ".18" });
    prog = addCircle(svg, RING_R, 3, "#e98667", {
      class: "auth-prog", opacity: "1",
      "stroke-linecap": "round", transform: "rotate(-90)"
    });
    if (prog) {
      prog.style.strokeDasharray = String(RING_LEN);
      prog.style.strokeDashoffset = String(RING_LEN);
    }
  }

  /* ------------------------------------------------------------- toast --- */
  function showToast(key) {
    if (!toastEl || !key) return;
    toastEl.textContent = L(key, "");
    toastEl.classList.add("show");
    clearTimeout(state.toastTimer);
    state.toastTimer = setTimeout(function () {
      toastEl.classList.remove("show");
    }, 2600);
  }

  /* ------------------------------------------------------------- state --- */
  function render() {
    set(label, state.labelKey, "Hold to seal");
    set(sub, state.subKey, "1.2s - read-only preview");
    set(hint, state.hintKey, "Press and hold - release early to cancel");
  }

  function frame(ts) {
    if (!state.holding) return;
    if (!state.startT) state.startT = ts;
    var p = Math.min(1, (ts - state.startT) / HOLD_MS);
    state.p = p;
    if (prog) prog.style.strokeDashoffset = String(RING_LEN * (1 - p));
    if (p < 1) state.raf = requestAnimationFrame(frame);
    else finish();
  }

  function begin(e) {
    if (state.sealed || state.holding) return;
    if (e && e.button !== undefined && e.button !== 0) return;  // primary only
    if (e && e.preventDefault) e.preventDefault();
    state.holding = true;
    state.startT = 0;
    state.p = 0;
    state.labelKey = "auth.sealingLabel";
    state.hintKey = "auth.hintHolding";
    btn.classList.add("holding");
    render();
    cancelAnimationFrame(state.raf);
    state.raf = requestAnimationFrame(frame);
  }

  function cancel() {
    if (!state.holding) return;
    state.holding = false;
    cancelAnimationFrame(state.raf);
    btn.classList.remove("holding");
    var moved = state.p > 0;
    state.p = 0;
    if (prog) prog.style.strokeDashoffset = String(RING_LEN);
    state.startT = 0;
    state.labelKey = "auth.holdLabel";
    state.hintKey = moved ? "auth.hintCancelled" : "auth.hintIdle";
    render();
    if (moved) showToast("auth.toastCancelled");
  }

  function finish() {
    state.holding = false;
    state.sealed = true;
    state.p = 1;
    cancelAnimationFrame(state.raf);
    btn.classList.remove("holding");
    btn.classList.add("sealed");
    if (prog) prog.style.strokeDashoffset = "0";
    state.labelKey = "auth.sealedLabel";
    state.subKey = "auth.sealedSub";
    state.hintKey = "auth.hintSealed";
    if (result) result.classList.add("show");
    render();
    showToast("auth.toastSealed");
  }

  btn.addEventListener("pointerdown", begin);
  btn.addEventListener("pointerup", cancel);
  btn.addEventListener("pointerleave", cancel);
  btn.addEventListener("pointercancel", cancel);
  window.addEventListener("pointerup", cancel);   // release outside = cancel
  window.addEventListener("pointercancel", cancel);
  btn.addEventListener("keydown", function (e) {
    if (e.key !== " " && e.key !== "Enter" && e.key !== "Spacebar") return;
    if (e.repeat) return;
    e.preventDefault();
    begin(e);
  });
  btn.addEventListener("keyup", function (e) {
    if (e.key !== " " && e.key !== "Enter" && e.key !== "Spacebar") return;
    e.preventDefault();
    cancel();
  });

  /* ------------------------------------------------- medallion readout --- */
  function setReadout(key) {
    if (MEDS.indexOf(key) < 0) key = "situation";
    var lk = "auth.med." + key + ".name";
    var bk = "auth.med." + key + ".body";
    if (roLbl) {
      roLbl.setAttribute("data-i18n", lk);
      set(roLbl, lk, "");
    }
    if (roBody) {
      roBody.setAttribute("data-i18n", bk);
      set(roBody, bk, "");
    }
  }

  if (meds) {
    meds.addEventListener("click", function (e) {
      var target = e && e.target ? e.target : null;
      var m = target && target.closest ? target.closest(".med") : null;
      if (!m || !meds.contains(m)) return;
      var all = meds.querySelectorAll(".med");
      for (var i = 0; i < all.length; i++) all[i].classList.remove("on");
      m.classList.add("on");
      setReadout(m.getAttribute("data-med") || "situation");
    });
  }

  /* -------------------------------------------------- language follow -----
     loadLang() re-translates static data-i18n nodes; this re-renders the
     state-dependent labels (hint / seal caption) afterwards, so a language
     swap mid-preview never leaves stale English strings behind. */
  function applyLang() {
    if (!card) return;
    render();
    var active = meds ? meds.querySelector(".med.on") : null;
    setReadout(active ? (active.getAttribute("data-med") || "situation")
                      : "situation");
  }

  try {
    var origLoadLang = window.loadLang;
    if (typeof origLoadLang === "function" && !window.__authLangHooked) {
      window.__authLangHooked = true;
      window.loadLang = function () {
        var out = origLoadLang.apply(this, arguments);
        if (out && typeof out.then === "function") {
          return out.then(function (v) {
            try { applyLang(); } catch (e) { /* never break i18n */ }
            return v;
          });
        }
        try { applyLang(); } catch (e) { /* never break i18n */ }
        return out;
      };
    }
  } catch (e) { /* hooking is best-effort */ }

  /* first paint: the initial loadLang() call ran before this block existed,
     so wait for the pack to land, then render once (bounded, no polling leak) */
  var waited = 0;
  var iv = setInterval(function () {
    var ready = false;
    try { ready = !!(typeof dict !== "undefined" && dict && dict["auth.title"]); }
    catch (e) { ready = false; }
    if (ready || waited >= 8000) {
      clearInterval(iv);
      if (ready) applyLang();
    }
    waited += 120;
  }, 120);
}());

/* ------------------------------------------------- car V-4: away beacon ----
   The console is the WITNESS half of away mode: it is the only surface that
   knows whether a person is actually looking. One window, one id, one word
   per visibility change ("present" / "away"); the server turns those words
   into a presence document and the chat service reads it before it decides
   whether a finished turn needs to reach the phone.

   Rules this block keeps:
   - nothing is sent without the owner's token: an unauthenticated page cannot
     speak for the owner;
   - a beacon never blocks or breaks the page (keepalive + swallowed errors);
   - "hidden" is reported honestly: a closed tab sends "away" on pagehide, and
     the server expires silence on its own, so a crashed browser reads as
     absent instead of pretending someone is watching. */
(function wireAwayBeacon() {
  var CLIENT_KEY = "aidog_away_client";
  var RESTATE_MS = 25000;          /* a third of the server's 90s window */

  function clientId() {
    var id = "";
    try { id = sessionStorage.getItem(CLIENT_KEY) || ""; } catch (e) { id = ""; }
    if (/^[A-Za-z0-9_-]{6,40}$/.test(id)) return id;
    var bytes = new Uint8Array(9);
    try { crypto.getRandomValues(bytes); } catch (e) {
      for (var i = 0; i < bytes.length; i += 1) bytes[i] = Math.floor(Math.random() * 256);
    }
    id = "w";
    for (var j = 0; j < bytes.length; j += 1) id += bytes[j].toString(36);
    id = id.slice(0, 24);
    try { sessionStorage.setItem(CLIENT_KEY, id); } catch (e) { /* per-load id is fine */ }
    return id;
  }

  var cid = clientId();

  function tell(state) {
    var tok = "";
    try { tok = localStorage.getItem(TOKEN_KEY) || ""; } catch (e) { tok = ""; }
    if (!tok) return;
    try {
      fetch("/api/away", {
        method: "POST",
        cache: "no-store",
        keepalive: true,
        headers: { "Content-Type": "application/json", Authorization: "Bearer " + tok },
        body: JSON.stringify({ client: cid, state: state })
      }).catch(function () { /* a beacon never surfaces an error */ });
    } catch (e) { /* and never breaks the page */ }
  }

  function restate() { tell(document.hidden ? "away" : "present"); }

  document.addEventListener("visibilitychange", restate);
  window.addEventListener("pagehide", function () { tell("away"); });
  window.addEventListener("pageshow", restate);
  restate();
  setInterval(function () { if (!document.hidden) tell("present"); }, RESTATE_MS);
})();
