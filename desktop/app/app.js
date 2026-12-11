/* AiDog Desktop — the window's own logic.

   One data layer, four layouts. Everything on screen comes from this machine's
   own loopback API (the same /api/* the console calls); nothing here invents a
   reading, and the reply modality is decided by the server (the turn's `done`
   frame carries `speak`), never re-derived from settings in the browser.

   The three iron rules this file follows:
     1. the transcript is never a live region — a streamed answer mutates once
        per token, so announcements go through ONE sr-only sentence writer;
     2. a tool that produced something never opens a panel or takes focus;
     3. mode is a choice (persisted in settings.desktop.mode), never automatic. */
"use strict";

const TOKEN_KEY = "aidog_token";
const MODE_KEY = "aidog_desktop_mode";
const MODES = ["presence", "cockpit", "deck", "studio"];
const $ = (id) => document.getElementById(id);

const state = {
  dict: {},
  lang: "en",
  settings: null,
  status: null,
  control: null,
  usage: null,
  voice: null,
  sessions: [],
  cron: [],
  mode: "presence",
  drawerTab: "tools",
  busy: false,
  startedAt: 0,
  tools: [],
  history: [],
  abort: null,
  recorder: null,
  chunks: [],
  search: "",
  palette: { items: [], index: 0, open: false },
  doorReason: "",
  paused: false,
};

/* ------------------------------------------------------------------ i18n */
function t(key, fallback) {
  const v = state.dict[key];
  return v === undefined || v === "" ? (fallback || key) : v;
}

function applyI18n() {
  for (const el of document.querySelectorAll("[data-i18n]")) {
    el.textContent = t(el.dataset.i18n, el.textContent);
  }
  for (const el of document.querySelectorAll("[data-i18n-ph]")) {
    el.placeholder = t(el.dataset.i18nPh, el.placeholder);
  }
  const pill = $("modePill");
  if (pill) pill.textContent = t("hub.mode." + state.mode, state.mode);
  document.documentElement.lang = state.lang;
}

/* ------------------------------------------------------------------- api */
async function api(path, opts) {
  const o = Object.assign({ headers: {} }, opts || {});
  const tok = localStorage.getItem(TOKEN_KEY) || "";
  if (tok) o.headers["Authorization"] = "Bearer " + tok;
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

function toast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { el.hidden = true; }, 3200);
}

function announce(msg) {
  const el = $("announce");
  el.textContent = "";          // a region whose text does not change is silence
  requestAnimationFrame(() => { el.textContent = msg; });
}

function esc(s) {
  return String(s).replace(/[&<>"']/g, (c) => (
    { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
}

function fmtInt(n) {
  return Number(n || 0).toLocaleString(state.lang === "zh" ? "zh-CN" : "en-US");
}

/* money: costs are computed in CNY and displayed with the usage read's own
   rate (a manual rate wins; 0 = auto, which the server already resolved). */
function fmtMoney(cny) {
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
  return String(d.getHours()).padStart(2, "0") + ":" +
         String(d.getMinutes()).padStart(2, "0");
}

function ago(sec) {
  const s = Math.max(0, Math.floor(sec));
  if (s < 60) return t("hub.ago.now", "{n}s").replace("{n}", s);
  if (s < 3600) return t("hub.ago.min", "{n}m").replace("{n}", Math.floor(s / 60));
  if (s < 86400) return t("hub.ago.hour", "{n}h").replace("{n}", Math.floor(s / 3600));
  return t("hub.ago.day", "{n}d").replace("{n}", Math.floor(s / 86400));
}

/* ------------------------------------------------------------------ boot */
async function boot() {
  const saved = localStorage.getItem(MODE_KEY) || "";
  state.mode = MODES.includes(saved) ? saved : "presence";
  document.documentElement.dataset.mode = state.mode;
  syncModeMenu();

  try {
    state.settings = await readJson(await api("/api/settings"));
  } catch (e) {
    state.settings = {};
  }
  state.lang = state.settings.language || "en";
  const mode = state.settings.desktop && state.settings.desktop.mode;
  if (MODES.includes(mode)) {
    state.mode = mode;
    document.documentElement.dataset.mode = mode;
    syncModeMenu();
  }
  await loadPack();
  applyI18n();
  renderOrb();

  await Promise.allSettled([pollCore(), pollLists(), loadHistory(), loadVoice()]);
  paintAll();

  const every = Math.max(5, Number(state.settings.refresh_sec) || 10) * 1000;
  setInterval(pollCore, every);
  setInterval(pollLists, 30000);
  setInterval(() => { if (!state.busy) paintClock(); }, 20000);

  $("input").addEventListener("input", autoGrow);
  $("composer").addEventListener("submit", (e) => { e.preventDefault(); sendTyped(); });
  $("input").addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); sendTyped(); }
  });
  $("stopBtn").addEventListener("click", stopTurn);
  $("micBtn").addEventListener("click", toggleMic);
  $("pauseBtn").addEventListener("click", () => setPaused(!state.paused));
  $("railSearch").addEventListener("input", (e) => {
    state.search = e.target.value.trim().toLowerCase();
    renderRailLists();
  });
  $("railConsole").addEventListener("click", (e) => { e.preventDefault(); openConsole(); });
  $("consoleLink").addEventListener("click", (e) => { e.preventDefault(); openConsole(); });

  $("brandBtn").addEventListener("click", (e) => { e.stopPropagation(); toggleMenu("modeMenu", $("brandBtn")); });
  $("chipModel").addEventListener("click", (e) => { e.stopPropagation(); toggleModelMenu(); });
  $("modeMenu").addEventListener("click", (e) => {
    const b = e.target.closest("[data-mode]");
    if (b) setMode(b.dataset.mode);
  });
  $("hintClear").addEventListener("click", clearConversation);
  $("hintModel").addEventListener("click", (e) => { e.stopPropagation(); toggleModelMenu(); });
  $("hintTurn").addEventListener("click", () => {
    document.documentElement.classList.remove("drawer-off");
    setDrawerTab("turn");
  });
  $("hintPause").addEventListener("click", () => setPaused(!state.paused));
  $("tabTools").addEventListener("click", () => setDrawerTab("tools"));
  $("tabTurn").addEventListener("click", () => setDrawerTab("turn"));
  $("drawerClose").addEventListener("click", () => {
    document.documentElement.classList.add("drawer-off");
    renderDrawer();
  });

  $("paletteBtn").addEventListener("click", openPalette);
  $("paletteInput").addEventListener("input", () => renderPalette());
  $("paletteInput").addEventListener("keydown", paletteKeys);
  $("palette").addEventListener("click", (e) => {
    if (e.target === $("palette")) closePalette();
  });
  $("paletteList").addEventListener("click", (e) => {
    const b = e.target.closest("[data-cmd]");
    if (b) runCommand(b.dataset.cmd);
  });

  $("doorGo").addEventListener("click", useToken);
  $("doorMint").addEventListener("click", mintToken);
  $("doorClose").addEventListener("click", closeDoor);
  $("doorInput").addEventListener("keydown", (e) => { if (e.key === "Enter") useToken(); });

  document.addEventListener("click", () => { hideMenu("modeMenu"); hideMenu("modelMenu"); });
  document.addEventListener("keydown", onKey);
}

async function loadPack() {
  try {
    const res = await fetch("/static/i18n/" + state.lang + ".json");
    state.dict = res.ok ? await res.json() : {};
  } catch (e) {
    state.dict = {};
  }
}

async function pollCore() {
  const jobs = [
    api("/api/status").then(readJson).then((d) => { state.status = d; }),
    api("/api/control").then(readJson).then((d) => {
      state.control = d;
      state.paused = !!(d && d.paused);
    }),
    api("/api/usage").then(readJson).then((d) => { state.usage = d; }),
  ];
  await Promise.allSettled(jobs);
  paintBar();
  paintRailAttention();
  paintFoot();
}

async function pollLists() {
  await Promise.allSettled([
    api("/api/sessions?limit=40").then(readJson).then((d) => {
      state.sessions = Array.isArray(d.sessions) ? d.sessions : [];
    }),
    api("/api/cron").then(readJson).then((d) => {
      state.cron = Array.isArray(d.jobs) ? d.jobs : [];
    }),
  ]);
  renderRailLists();
}

async function loadVoice() {
  // The mic needs a RECORDER (the browser's) and /api/stt; the TTS engine is
  // only consulted when a reply is spoken. Hiding the mic because synthesis is
  // absent would take away transcription the machine actually has.
  try {
    state.voice = await readJson(await api("/api/voice"));
  } catch (e) {
    state.voice = null;
  }
  const canRecord = !!(navigator.mediaDevices && window.MediaRecorder);
  $("micBtn").hidden = !canRecord;
  const engine = state.voice && state.voice.available;
  $("micBtn").title = engine
    ? t("hub.mic.tip", "Speak; I answer in kind when this window is set to voice.")
    : t("hub.mic.tipNoEngine", "Speak; answers stay on screen (no speech engine here).");
}

async function loadHistory() {
  try {
    const d = await readJson(await api("/api/chat/history?limit=60"));
    state.history = Array.isArray(d.messages) ? d.messages : [];
  } catch (e) {
    state.history = [];
  }
  renderLog();
}

/* ----------------------------------------------------------------- paint */
function paintAll() {
  paintBar();
  paintFoot();
  renderRailLists();
  paintRailAttention();
  renderLog();
  renderDrawer();
  renderOrb();
}

function paintBar() {
  const s = state.settings || {};
  const st = state.status || {};
  const mc = s.mycore || {};
  const model = (st.config && st.config.model_default) || mc.model || "—";
  $("chipModelText").textContent = model;
  $("footModel").textContent = model;
  $("dotModel").dataset.state = state.status ? "ok" : "unknown";

  const today = state.usage && state.usage.today;
  if (today) {
    const money = fmtMoney(today.cost);
    $("chipToday").textContent = t("hub.chip.today", "{cost} today").replace("{cost}", money);
    $("chipToday").title = t("hub.chip.today.title", "{n} requests · {tok} tokens")
      .replace("{n}", fmtInt(today.requests))
      .replace("{tok}", fmtInt((today.input_tokens || 0) + (today.output_tokens || 0)));
    $("footToday").textContent = money;
  } else {
    $("chipToday").textContent = "—";
    $("footToday").textContent = "—";
  }

  const c = state.control || {};
  let gateState = "ok";
  let gateWord = t("hub.gate.ready", "Ready");
  if (c.paused) { gateState = "warn"; gateWord = t("hub.gate.paused", "Paused"); }
  else if (c.gate && c.gate.allowed === false) { gateState = "bad"; gateWord = String(c.gate.code || "held"); }
  else if (!state.control) { gateState = "unknown"; gateWord = "—"; }
  $("dotGate").dataset.state = gateState;
  $("chipGateText").textContent = gateWord;
  $("footGate").textContent = gateWord;
  $("pauseBtn").setAttribute("aria-pressed", state.paused ? "true" : "false");
  $("pauseText").textContent = state.paused
    ? t("hub.act.resume", "Resume") : t("hub.act.pause", "Pause");
  $("pauseBtn").setAttribute("aria-label", state.paused
    ? t("hub.act.resume", "Resume") : t("hub.act.pause", "Pause"));
  const uses = document.querySelector("#pauseBtn use");
  if (uses) uses.setAttribute("href", state.paused ? "#i-play" : "#i-pause");

  paintClock();
  const ver = (st.version || (state.settings && state.settings.version) || "").trim();
  $("railVer").textContent = ver ? "v" + ver : "v—";
}

function paintClock() {
  const word = clock();
  $("chipClock").textContent = word;
  $("footClock").textContent = word;
}

function paintFoot() {
  const s = state.settings || {};
  const st = state.status || {};
  const model = (st.config && st.config.model_default) || (s.mycore || {}).model || "—";
  $("footModel").textContent = model;
}

/* the attention list is COMPUTED from readings, never a stored list */
function attentionItems() {
  const items = [];
  const c = state.control || {};
  const st = state.status || {};
  if (c.paused) {
    items.push({ k: "warn", text: t("hub.att.paused", "I am paused"), meta: c.reason || "",
                 action: "resume" });
  } else if (c.gate && c.gate.allowed === false) {
    items.push({ k: "bad", text: t("hub.att.held", "A new turn is held"), meta: String(c.gate.code || ""),
                 detail: c.gate.detail || "" });
  }
  const svc = st.mycore && st.mycore.service;
  if (svc && svc.state && svc.state !== "running") {
    items.push({ k: "bad", text: t("hub.att.service", "Kernel service is {state}").replace("{state}", svc.state), meta: "" });
  }
  const tg = (st.panels || []).find((p) => p.id === "telegram");
  if (tg && tg.state && tg.state !== "up") {
    items.push({ k: "warn", text: t("hub.att.channel", "Telegram is {state}").replace("{state}", tg.state), meta: "" });
  }
  const lost = state.cron.filter((j) => Number(j.lost_count || 0) > 0).length;
  if (lost) {
    items.push({ k: "warn", text: t("hub.att.cron", "{n} plan(s) fired with nowhere to go").replace("{n}", lost), meta: "" });
  }
  const budget = (c.budget && c.budget.usd) || null;
  if (budget && budget.state && budget.state !== "off" && budget.used != null && budget.limit) {
    const used = Number(budget.used), limit = Number(budget.limit);
    if (limit > 0 && used / limit >= 0.9) {
      items.push({ k: "warn", text: t("hub.att.budget", "Today's budget is nearly spent"), meta: Math.round(used / limit * 100) + "%" });
    }
  }
  return items;
}

function paintRailAttention() {
  const list = $("railRemind");
  const items = attentionItems();
  $("remindCount").hidden = items.length === 0;
  $("remindCount").textContent = String(items.length);
  if (!items.length) {
    list.innerHTML = '<li class="rail-empty">' + esc(t("hub.att.empty", "Nothing is waiting on you.")) + "</li>";
    return;
  }
  list.innerHTML = items.map((it, i) => (
    '<li><button class="rail-item" data-att="' + i + '">' +
      '<span class="flag" data-k="' + it.k + '"></span>' +
      '<span class="t">' + esc(it.text) + "</span>" +
      (it.meta ? '<span class="m">' + esc(it.meta) + "</span>" : "") +
    "</button></li>"
  )).join("");
  list.querySelectorAll("[data-att]").forEach((b) => {
    b.addEventListener("click", () => {
      const it = items[Number(b.dataset.att)];
      if (it.action === "resume") setPaused(false);
      else if (it.detail) toast(it.detail);
    });
  });
}

function dayStart() {
  const d = new Date();
  d.setHours(0, 0, 0, 0);
  return d.getTime() / 1000;
}

function todaySessions() {
  const from = dayStart();
  const q = state.search;
  let rows = state.sessions.filter((r) => Number(r.when || 0) >= from);
  if (!rows.length) rows = state.sessions.slice(0, 6);
  if (q) {
    rows = rows.filter((r) => String(r.summary || "").toLowerCase().includes(q) ||
                              String(r.id).toLowerCase().includes(q));
  }
  return rows.slice(0, 6);
}

function renderRailLists() {
  const today = todaySessions();
  $("todayCount").textContent = today.length ? String(today.length) : "";
  const card = state.mode === "studio";
  $("railToday").innerHTML = today.length ? today.map((r) => (
    '<li><button class="' + (card ? "rail-card" : "rail-item") + '" data-sid="' + esc(r.id) + '" title="' + esc(r.summary || r.id) + '">' +
      (card
        ? '<span class="s">' + esc(r.summary || r.id) + "</span>" +
          '<span class="sub">' + esc(String(r.terminal || "console")) + " · " +
            fmtInt(r.turns || 0) + " " + esc(t("hub.turns", "turns")) + "</span>" +
          '<span class="tm">' + esc(clock(Number(r.when) * 1000)) + "</span>"
        : '<span class="t">' + esc(r.summary || r.id) + "</span>" +
          '<span class="m">' + esc(clock(Number(r.when) * 1000)) + "</span>") +
    "</button></li>"
  )).join("") : '<li class="rail-empty">' + esc(t("hub.today.empty", "No conversation today.")) + "</li>";
  $("railToday").querySelectorAll("[data-sid]").forEach((b) => {
    b.addEventListener("click", () => resumeSession(b.dataset.sid, b));
  });

  const plans = state.cron.slice().sort((a, b) => (a.paused ? 1 : 0) - (b.paused ? 1 : 0)).slice(0, 4);
  $("railPlan").innerHTML = plans.length ? plans.map((j) => (
    '<li><div class="rail-item" title="' + esc(j.text || j.spec || "") + '">' +
      '<span class="flag" data-k="' + (j.paused ? "warn" : "info") + '"></span>' +
      '<span class="t">' + esc(j.name || j.text || j.spec || j.id) + "</span>" +
      '<span class="m">' + esc(j.paused ? t("hub.plan.paused", "paused") : (j.next || "")) + "</span>" +
    "</div></li>"
  )).join("") : '<li class="rail-empty">' + esc(t("hub.plan.empty", "Nothing scheduled.")) + "</li>";
}

/* ------------------------------------------------------------- transcript */
function rowHtml(role, text) {
  if (role === "user") {
    return '<div class="row me"><div class="who">' + esc(t("hub.me", "You")) + "</div>" +
           '<div class="txt">' + esc(text) + "</div></div>";
  }
  return '<div class="row ai"><div class="who"><svg class="ic" aria-hidden="true"><use href="#i-drop"></use></svg></div>' +
         '<div class="txt">' + esc(text) + "</div></div>";
}

function renderLog() {
  const log = $("log");
  if (!state.history.length) {
    log.innerHTML = '<div class="sep">' + esc(t("hub.log.new", "A new conversation")) + "</div>";
    return;
  }
  log.innerHTML = state.history.map((m) => rowHtml(m.role, m.content)).join("");
  // A layout switch rebuilds the transcript from history; this turn's tool
  // lines are not in history (they are not messages), so they are re-attached
  // rather than silently dropped — the panel and the log must agree.
  for (const t0 of state.tools) log.appendChild(toolLine(t0.name, t0.ok));
  scrollLog();
}

function toolLine(name, ok) {
  const line = document.createElement("div");
  line.className = "tool-line";
  line.dataset.ok = ok === null || ok === undefined ? "" : (ok ? "1" : "0");
  line.innerHTML = '<svg class="ic" aria-hidden="true"><use href="#i-tool"></use></svg>' +
    '<span class="nm">' + esc(name || "?") + "</span>" +
    '<span class="st">' + esc(ok === null || ok === undefined ? t("hub.tool.running", "running")
                                                             : ok ? t("hub.tool.ok", "ok") : t("hub.tool.fail", "failed")) + "</span>";
  return line;
}

function scrollLog() {
  const log = $("log");
  log.scrollTop = log.scrollHeight;
}

function pushRow(role, text) {
  const log = $("log");
  if (log.querySelector(".sep") && !log.querySelector(".row")) log.innerHTML = "";
  const wrap = document.createElement("div");
  wrap.innerHTML = rowHtml(role, text);
  const el = wrap.firstElementChild;
  log.appendChild(el);
  scrollLog();
  return el;
}

function pushTool(name, ok) {
  const line = toolLine(name, ok);
  $("log").appendChild(line);
  scrollLog();
  return line;
}

function renderDrawer() {
  const body = $("drawerBody");
  const tabTools = $("tabTools"), tabTurn = $("tabTurn");
  tabTools.classList.toggle("on", state.drawerTab === "tools");
  tabTurn.classList.toggle("on", state.drawerTab === "turn");
  tabTools.setAttribute("aria-selected", state.drawerTab === "tools" ? "true" : "false");
  tabTurn.setAttribute("aria-selected", state.drawerTab === "turn" ? "true" : "false");

  if (state.drawerTab === "tools") {
    body.innerHTML = state.tools.length ? state.tools.map((t0) => (
      '<div class="d-item"><svg class="ic" aria-hidden="true"><use href="#i-tool"></use></svg>' +
        '<span class="nm">' + esc(t0.name) + "</span>" +
        '<span class="ms">' + esc(t0.ok === null ? t("hub.tool.running", "running")
                                                 : t0.ok ? t("hub.tool.ok", "ok") : t("hub.tool.fail", "failed")) + "</span></div>"
    )).join("") : '<p class="d-empty">' + esc(t("hub.drawer.empty", "No tool action in this turn yet.")) + "</p>";
  } else {
    const elapsed = state.startedAt ? (Date.now() - state.startedAt) / 1000 : 0;
    body.innerHTML =
      '<dl class="d-kv">' +
      "<dt>" + esc(t("hub.turn.time", "Elapsed")) + "</dt><dd>" + (elapsed ? elapsed.toFixed(1) + "s" : "—") + "</dd>" +
      "<dt>" + esc(t("hub.turn.tools", "Tool calls")) + "</dt><dd>" + String(state.tools.length) + "</dd>" +
      "<dt>" + esc(t("hub.turn.model", "Model")) + "</dt><dd>" + esc($("chipModelText").textContent) + "</dd>" +
      "<dt>" + esc(t("hub.turn.mode", "Layout")) + "</dt><dd>" + esc(t("hub.mode." + state.mode, state.mode)) + "</dd>" +
      "</dl>";
  }
  const last = state.history.filter((m) => m.role === "assistant").slice(-1)[0];
  const chars = last ? String(last.content || "").length : 0;
  $("drawerSummary").textContent = chars
    ? (state.tools.length + " · " + fmtInt(chars) + " " + t("hub.chars", "chars"))
    : t("hub.drawer.idle", "This panel describes one turn only");
}

function setDrawerTab(tab) {
  state.drawerTab = tab;
  renderDrawer();
}

/* the orb: the presence mode's only voice, and the state of the dog */
function renderOrb() {
  const orb = $("orb");
  let word = t("hub.orb.idle", "Here. Nothing running.");
  let sub = "";
  if (state.busy) word = t("hub.orb.thinking", "Thinking about it…");
  if ($("micBtn").getAttribute("aria-pressed") === "true") word = t("hub.orb.listening", "Listening…");
  if (orb.dataset.audio === "1") word = t("hub.orb.speaking", "Saying it out loud…");
  orb.dataset.state = $("micBtn").getAttribute("aria-pressed") === "true" ? "listening"
    : orb.dataset.audio === "1" ? "speaking" : state.busy ? "thinking" : "idle";
  $("orbState").textContent = word;
  const last = state.history.filter((m) => m.role === "assistant").slice(-1)[0];
  const box = $("orbLast");
  if (last && last.content) {
    box.hidden = false;
    box.textContent = String(last.content);
  } else {
    box.hidden = true;
  }
  if (last && last.when) sub = ago(Date.now() / 1000 - Number(last.when));
  $("orbSub").textContent = sub;
}

/* ------------------------------------------------------------------ turns */
function autoGrow() {
  const el = $("input");
  el.style.height = "auto";
  el.style.height = Math.min(180, el.scrollHeight) + "px";
}

function sendTyped() {
  const el = $("input");
  const text = el.value.trim();
  if (!text || state.busy) return;
  el.value = "";
  autoGrow();
  sendTurn(text, "typed");
}

function appendHistory(role, text) {
  state.history.push({ role, content: text });
}

async function sendTurn(text, kind) {
  if (state.busy) return;
  state.busy = true;
  state.tools = [];
  state.startedAt = Date.now();
  const log = $("log");
  if (log.querySelector(".sep") && !log.querySelector(".row")) log.innerHTML = "";
  pushRow("user", text);
  appendHistory("user", text);
  const aiRow = pushRow("assistant", "");
  const bubble = aiRow.querySelector(".txt");
  bubble.classList.add("caret");
  $("sendBtn").hidden = true;
  $("stopBtn").hidden = false;
  renderOrb();
  renderDrawer();
  paintDrawerTick();

  const ctrl = new AbortController();
  state.abort = ctrl;
  try {
    const res = await api("/api/chat", {
      method: "POST",
      json: { text, surface: "desktop", input: kind },
      signal: ctrl.signal,
    });
    if (!res.ok) {
      const body = await readJson(res);
      throw new Error((body.details && body.details[0]) || body.error || ("HTTP " + res.status));
    }
    await stream(res, bubble, aiRow);
  } catch (err) {
    if (err.name === "AbortError") {
      bubble.classList.remove("caret");
      aiRow.classList.add("sys");
      bubble.textContent = t("hub.turn.stopped", "Stopped by you.");
    } else if (err.code === 401) {
      bubble.classList.remove("caret");
      bubble.textContent = t("hub.turn.locked", "I need this window's key before I can answer.");
      openDoor(t("hub.door.why401", "The token this window held was refused."));
    } else {
      bubble.classList.remove("caret");
      aiRow.classList.add("err");
      bubble.textContent = String(err.message || err).slice(0, 300);
      announce(t("hub.ann.error", "The turn failed.") + " " + bubble.textContent.slice(0, 120));
    }
  } finally {
    bubble.classList.remove("caret");
    state.busy = false;
    state.abort = null;
    $("sendBtn").hidden = false;
    $("stopBtn").hidden = true;
    renderOrb();
    renderDrawer();
    pollCore();
    pollLists();
  }
}

function stream(res, bubble, aiRow) {
  return new Promise((resolve, reject) => {
    const reader = res.body.getReader();
    const dec = new TextDecoder();
    let buf = "";
    let text = "";
    let done = null;
    const pump = () => reader.read().then(({ value, done: finished }) => {
      if (finished) {
        finish();
        return;
      }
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
        bubble.textContent = text;
        scrollLog();
      } else if (event === "tool") {
        state.tools.push({ name: String(payload.name || "?"), ok: payload.ok });
        pushTool(payload.name, payload.ok);
        renderDrawer();
      } else if (event === "done") {
        done = payload;
        if (payload.text) {
          text = String(payload.text);
          bubble.textContent = text;
        }
      } else if (event === "error") {
        reject(new Error(String(payload.error || "internal")));
      }
    }

    function finish() {
      if (!done) {
        appendHistory("assistant", text || "");
        resolve();
        return;
      }
      bubble.textContent = text || t("hub.turn.empty", "No output.");
      appendHistory("assistant", text || "");
      const chars = (text || "").length;
      announce(chars
        ? t("hub.ann.answer", "Answer ready.") + " " + fmtInt(chars) + " " + t("hub.chars", "chars")
        : t("hub.ann.empty", "No output."));
      renderDrawer();
      if (done.speak) speak(text, done.speak_lang);
      resolve();
    }

    pump();
  });
}

function paintDrawerTick() {
  if (state.drawerTab !== "turn" || !state.busy) return;
  renderDrawer();
  setTimeout(paintDrawerTick, 500);
}

function stopTurn() {
  if (state.abort) state.abort.abort();
}

async function clearConversation() {
  try {
    await api("/api/chat", { method: "POST", json: { action: "clear" } });
    state.history = [];
    state.tools = [];
    renderLog();
    renderDrawer();
    renderOrb();
    toast(t("hub.cleared", "Started a new conversation."));
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

async function resumeSession(id, btn) {
  try {
    const res = await api("/api/chat", { method: "POST", json: { action: "resume", id } });
    const body = await readJson(res);
    if (!res.ok) throw new Error((body.details && body.details[0]) || body.error || "failed");
    $("railToday").querySelectorAll(".rail-item").forEach((b) => b.classList.remove("on"));
    if (btn) btn.classList.add("on");
    await loadHistory();
    toast(t("hub.resumed", "Picked this conversation back up."));
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

/* ------------------------------------------------------------------ voice */
async function toggleMic() {
  if ($("micBtn").getAttribute("aria-pressed") === "true") { stopMic(); return; }
  if (!navigator.mediaDevices || !window.MediaRecorder) {
    toast(t("hub.mic.absent", "No speech engine here"));
    return;
  }
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.chunks = [];
    const mr = new MediaRecorder(stream);
    mr.ondataavailable = (e) => { if (e.data && e.data.size) state.chunks.push(e.data); };
    mr.onstop = () => {
      stream.getTracks().forEach((tr) => tr.stop());
      transcribe(new Blob(state.chunks, { type: mr.mimeType || "audio/webm" }));
    };
    mr.start();
    state.recorder = mr;
    $("micBtn").setAttribute("aria-pressed", "true");
    $("micBtn").setAttribute("aria-label", t("hub.mic.stop", "Stop listening"));
    renderOrb();
  } catch (e) {
    toast(t("hub.mic.denied", "I could not reach the microphone."));
  }
}

function stopMic() {
  $("micBtn").setAttribute("aria-pressed", "false");
  $("micBtn").setAttribute("aria-label", t("hub.mic.start", "Speak"));
  renderOrb();
  if (state.recorder && state.recorder.state !== "inactive") state.recorder.stop();
  state.recorder = null;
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
    if (!res.ok || !text) {
      toast(t("hub.mic.empty", "I did not catch that."));
      return;
    }
    $("input").value = text;
    autoGrow();
    sendTurn(text, "voice");
  } catch (e) {
    toast(t("hub.mic.failed", "Transcription failed."));
  }
}

async function speak(text, lang) {
  const clean = String(text || "").slice(0, 2000);
  if (!clean) return;
  const orb = $("orb");
  const sayLang = !lang || lang === "auto" ? (state.lang || "en") : lang;
  try {
    const res = await api("/api/say", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      json: { text: clean, lang: sayLang },
    });
    if (!res.ok) return;
    const buf = await res.arrayBuffer();
    const url = URL.createObjectURL(new Blob([buf], { type: "audio/mpeg" }));
    const audio = new Audio(url);
    audio.volume = Math.min(1, Math.max(0, Number((state.settings || {}).voice_volume ?? 80) / 100));
    orb.dataset.audio = "1";
    renderOrb();
    audio.onended = () => { orb.dataset.audio = "0"; URL.revokeObjectURL(url); renderOrb(); };
    audio.onerror = () => { orb.dataset.audio = "0"; URL.revokeObjectURL(url); renderOrb(); };
    await audio.play();
  } catch (e) {
    orb.dataset.audio = "0";
    renderOrb();
  }
}

/* ------------------------------------------------------------- pause/gate */
async function setPaused(on) {
  try {
    const res = await api("/api/control", { method: "POST", json: { action: on ? "pause" : "resume" } });
    const body = await readJson(res);
    if (!res.ok) throw new Error((body.details && body.details[0]) || body.error || "failed");
    state.paused = on;
    toast(on ? t("hub.paused", "I will not start a new turn until you resume me.")
             : t("hub.resumed.ok", "Back on."));
    await pollCore();
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

/* ------------------------------------------------------------------ modes */
function syncModeMenu() {
  for (const b of document.querySelectorAll("#modeMenu [data-mode]")) {
    b.setAttribute("aria-checked", b.dataset.mode === state.mode ? "true" : "false");
  }
  $("modePill").textContent = t("hub.mode." + state.mode, state.mode);
}

function setMode(mode) {
  if (!MODES.includes(mode)) return;
  state.mode = mode;
  document.documentElement.dataset.mode = mode;
  localStorage.setItem(MODE_KEY, mode);
  syncModeMenu();
  hideMenu("modeMenu");
  announce(t("hub.mode.switched", "Layout: ") + t("hub.mode." + mode, mode));
  renderRailLists();          // studio draws sessions as cards, the rest as rows
  if (mode !== "presence") {
    document.documentElement.classList.remove("drawer-off");
    renderLog();
    renderDrawer();
  } else {
    renderOrb();
  }
  saveMode(mode);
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
      toast(t("hub.mode.local.token", "Layout applied to this window. It is kept for next launch after a key is entered."));
    }
  }
}

/* ------------------------------------------------------------------ menus */
function toggleMenu(id, anchor) {
  const el = $(id);
  const open = el.hidden;
  hideMenu("modeMenu");
  hideMenu("modelMenu");
  if (!open) return;
  const r = anchor.getBoundingClientRect();
  el.style.top = Math.round(r.bottom + 4) + "px";
  el.style.left = Math.round(r.left) + "px";
  el.hidden = false;
  anchor.setAttribute("aria-expanded", "true");
}

function hideMenu(id) {
  const el = $(id);
  if (!el || el.hidden) return;
  el.hidden = true;
  const btn = id === "modeMenu" ? $("brandBtn") : $("chipModel");
  if (btn) btn.setAttribute("aria-expanded", "false");
}

function models() {
  const mc = (state.settings || {}).mycore || {};
  const rows = Array.isArray(mc.models) ? mc.models.slice() : [];
  if (mc.model && !rows.includes(mc.model)) rows.unshift(mc.model);
  if (!rows.length && state.status && state.status.config) rows.push(state.status.config.model_default);
  return rows.filter(Boolean);
}

function toggleModelMenu() {
  const menu = $("modelMenu");
  const open = menu.hidden;
  hideMenu("modeMenu");
  hideMenu("modelMenu");
  if (!open) return;
  const list = models();
  const current = $("chipModelText").textContent;
  menu.innerHTML = '<div class="m-title">' + esc(t("hub.model.title", "Model for this window")) + "</div>" +
    (list.length ? list.map((m) => (
      '<button role="menuitemradio" aria-checked="' + (m === current ? "true" : "false") + '" data-model="' + esc(m) + '">' +
        '<strong>' + esc(m) + "</strong>" +
      "</button>"
    )).join("") : '<button disabled><strong>' + esc(t("hub.model.none", "No model configured")) + "</strong></button>");
  const r = $("chipModel").getBoundingClientRect();
  menu.style.top = Math.round(r.bottom + 4) + "px";
  menu.style.left = Math.round(r.left) + "px";
  menu.hidden = false;
  $("chipModel").setAttribute("aria-expanded", "true");
  menu.querySelectorAll("[data-model]").forEach((b) => {
    b.addEventListener("click", () => switchModel(b.dataset.model));
  });
}

async function switchModel(model) {
  hideMenu("modelMenu");
  try {
    const res = await api("/api/settings", { method: "POST", json: { mycore: { model } } });
    const body = await readJson(res);
    if (!res.ok) throw new Error((body.details && body.details[0]) || body.error || "failed");
    state.settings.mycore = Object.assign({}, state.settings.mycore, { model });
    paintBar();
    renderDrawer();
    announce(t("hub.model.switched", "Model: ") + model);
    toast(t("hub.model.switched", "Model: ") + model);
  } catch (e) {
    if (e.code === 401) openDoor(t("hub.door.why401", "The token this window held was refused."));
    else toast(t("hub.failed", "That did not work.") + " " + (e.message || ""));
  }
}

/* ---------------------------------------------------------------- palette */
function commands() {
  const rows = [{
    id: "console", grp: t("hub.pal.go", "Go to"), name: t("hub.cmd.console", "Open the console"),
    icon: "i-console", keys: [],
  }, {
    id: "new", grp: t("hub.pal.chat", "Conversation"), name: t("hub.cmd.new", "Start a new conversation"),
    icon: "i-drop", keys: [],
  }];
  for (const m of MODES) {
    rows.push({ id: "mode:" + m, grp: t("hub.pal.layout", "Layout"),
                name: t("hub.mode." + m, m), icon: "i-drop", keys: ["⌘", String(MODES.indexOf(m) + 1)] });
  }
  rows.push({
    id: "pause", grp: t("hub.pal.leash", "Control"),
    name: state.paused ? t("hub.act.resume", "Resume") : t("hub.act.pause", "Pause"),
    icon: state.paused ? "i-play" : "i-pause", keys: [],
  });
  for (const m of models()) {
    rows.push({ id: "model:" + m, grp: t("hub.pal.model", "Model"), name: m, icon: "i-tool", keys: [] });
  }
  return rows;
}

function openPalette() {
  if (state.palette.open) return;
  state.palette.open = true;
  $("palette").hidden = false;
  $("paletteInput").value = "";
  renderPalette();
  requestAnimationFrame(() => $("paletteInput").focus());
}

function closePalette() {
  state.palette.open = false;
  $("palette").hidden = true;
}

function renderPalette() {
  const q = $("paletteInput").value.trim().toLowerCase();
  const all = commands();
  const rows = q ? all.filter((r) => r.name.toLowerCase().includes(q) || r.grp.toLowerCase().includes(q)) : all;
  state.palette.items = rows;
  if (state.palette.index >= rows.length) state.palette.index = 0;
  let html = "";
  let grp = "";
  rows.forEach((r, i) => {
    if (r.grp !== grp) {
      grp = r.grp;
      html += '<div class="grp">' + esc(grp) + "</div>";
    }
    html += '<button role="option" data-cmd="' + esc(r.id) + '" aria-selected="' + (i === state.palette.index ? "true" : "false") + '">' +
      '<svg class="ic" aria-hidden="true"><use href="#' + r.icon + '"></use></svg>' +
      "<span>" + esc(r.name) + "</span>" +
      (r.keys.length ? '<span class="key">' + r.keys.map((k) => "<kbd>" + esc(k) + "</kbd>").join("") + "</span>" : "") +
    "</button>";
  });
  $("paletteList").innerHTML = html || '<p class="d-empty">' + esc(t("hub.pal.none", "Nothing matches.")) + "</p>";
}

function paletteKeys(e) {
  const rows = state.palette.items;
  if (e.key === "ArrowDown") {
    e.preventDefault();
    state.palette.index = rows.length ? (state.palette.index + 1) % rows.length : 0;
    renderPalette();
  } else if (e.key === "ArrowUp") {
    e.preventDefault();
    state.palette.index = rows.length ? (state.palette.index - 1 + rows.length) % rows.length : 0;
    renderPalette();
  } else if (e.key === "Enter") {
    e.preventDefault();
    const row = rows[state.palette.index];
    if (row) runCommand(row.id);
  } else if (e.key === "Escape") {
    closePalette();
  }
}

function runCommand(id) {
  closePalette();
  if (id === "console") openConsole();
  else if (id === "new") clearConversation();
  else if (id === "pause") setPaused(!state.paused);
  else if (id.startsWith("mode:")) setMode(id.slice(5));
  else if (id.startsWith("model:")) switchModel(id.slice(6));
}

function openConsole() {
  window.location.href = "/";
}

/* ------------------------------------------------------------------- key */
function onKey(e) {
  const meta = e.metaKey || e.ctrlKey;
  if (meta && e.key.toLowerCase() === "k") {
    e.preventDefault();
    if (state.palette.open) closePalette(); else openPalette();
    return;
  }
  if (meta && ["1", "2", "3", "4"].includes(e.key)) {
    e.preventDefault();
    setMode(MODES[Number(e.key) - 1]);
    return;
  }
  if (e.key === "Escape") {
    if (state.palette.open) { closePalette(); return; }
    if (!$("modeMenu").hidden) { hideMenu("modeMenu"); return; }
    if (!$("modelMenu").hidden) { hideMenu("modelMenu"); return; }
    if (!$("door").hidden) { closeDoor(); return; }
    if (state.busy) stopTurn();
  }
}

/* ------------------------------------------------------------------ door */
function openDoor(reason) {
  state.doorReason = reason || "";
  $("doorNote").textContent = state.doorReason;
  $("doorNote").classList.toggle("err", false);
  $("doorInput").value = localStorage.getItem(TOKEN_KEY) || "";
  $("door").hidden = false;
  requestAnimationFrame(() => $("doorInput").focus());
}

function closeDoor() {
  $("door").hidden = true;
}

async function useToken() {
  const tok = $("doorInput").value.trim();
  if (!tok) return;
  localStorage.setItem(TOKEN_KEY, tok);
  try {
    const res = await api("/api/console");
    if (!res.ok) throw new Error("refused");
    closeDoor();
    toast(t("hub.door.ok", "This window is unlocked."));
    saveMode(state.mode);
    await pollCore();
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
      await pollCore();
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
  const log = $("log");
  if (log) log.innerHTML = '<div class="row err"><div class="txt">' + esc(String(err && err.message || err)) + "</div></div>";
});
