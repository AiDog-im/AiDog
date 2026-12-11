/* The HUD bar (design D, collapsed state).

   It only reports: are you free, what did today cost, is the gateway up, and is
   something waiting for a nod. No focus stealing, no ringing, no modal. */
"use strict";

const TOKEN_KEY = "aidog_token";
const $ = (id) => document.getElementById(id);

const state = { dict: {}, lang: "en", note: false, expanded: false, busy: false };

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
}

async function loadPack() {
  try {
    const res = await fetch("/static/i18n/" + state.lang + ".json");
    state.dict = res.ok ? await res.json() : {};
  } catch (e) {
    state.dict = {};
  }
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
}

async function poll() {
  try {
    const [h, u, c] = await Promise.all([
      api("/api/health").then(readJson).catch(() => ({})),
      api("/api/usage").then(readJson).catch(() => ({})),
      api("/api/control").then(readJson).catch(() => ({})),
    ]);
    state.gwOk = h.status === "ok";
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
    paint(pending, u);
  } catch (e) {
    $("dHudState").textContent = t("hub.hud.offline", "No answer from the console");
    $("dHudDot").className = "dot bad";
  }
}

function bind() {
  $("dHudExpand").addEventListener("click", () => window.aidogShell?.expandFromHud?.());
  $("dHudMic").addEventListener("click", () => window.aidogShell?.expandFromHud?.("mic"));
  $("dHudShot").addEventListener("click", () => window.aidogShell?.captureWindow?.());
  $("dNoteBar").addEventListener("click", () => {
    const on = $("dNoteCard").classList.toggle("open");
    $("dNoteBar").setAttribute("aria-expanded", on ? "true" : "false");
  });
  $("dGo").addEventListener("click", () => window.aidogShell?.openConsole?.());
  $("dLater").addEventListener("click", () => {
    $("dNoteCard").classList.remove("open");
    $("dNoteBar").setAttribute("aria-expanded", "false");
    $("dNoteCard").hidden = true;
    window.aidogShell?.hudNote?.(false);
    state.note = false;
  });
}

(async function boot() {
  try {
    const s = await readJson(await api("/api/settings"));
    state.lang = (s && s.language) || "en";
  } catch (e) { /* keep en */ }
  await loadPack();
  applyI18n();
  bind();
  await poll();
  setInterval(poll, 10000);
})();
