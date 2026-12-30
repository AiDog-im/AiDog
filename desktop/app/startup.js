/* AiDog startup/upgrade progress page (SSOT Phase C E-SKY-5). */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const state = { dict: {}, skip: [], doc: null, lang: "en",
                  boot: new URLSearchParams(location.search).get("boot") === "1",
                  continued: false };
  function t(key, fallback) {
    const v = state.dict[key];
    return v === undefined || v === "" ? (fallback || key) : v;
  }
  function applyI18n() {
    document.querySelectorAll("[data-i18n]").forEach((el) => {
      el.textContent = t(el.dataset.i18n, el.textContent);
    });
    document.documentElement.lang = state.lang;
  }
  async function loadLang() {
    try {
      const sdoc = await fetch("/api/settings", { cache: "no-store" })
        .then((r) => r.ok ? r.json() : {});
      const tag = new URLSearchParams(location.search).get("lang")
        || (sdoc && sdoc.language) || navigator.language || "en";
      state.lang = /^zh\b/i.test(String(tag)) ? "zh" : "en";
      const res = await fetch("/static/i18n/" + state.lang + ".json");
      state.dict = res.ok ? await res.json() : {};
    } catch (e) { state.dict = {}; }
    applyI18n();
  }
  function line(cls, text) {
    const d = document.createElement("div");
    d.className = cls;
    d.textContent = text;
    return d;
  }
  function render(doc) {
    state.doc = doc || {};
    const box = $("startupSteps");
    if (!box) return;
    box.innerHTML = "";
    const steps = Array.isArray(state.doc.steps) ? state.doc.steps : [];
    for (const s of steps) {
      const li = document.createElement("li");
      const status = String(s.status || "failed");
      li.className = status;
      const head = document.createElement("div");
      head.className = "head";
      const nm = document.createElement("span");
      nm.className = "name";
      nm.textContent = t(s.label || "", s.id || "");
      const st = document.createElement("span");
      st.className = "st";
      st.textContent = t("startup.status." + status,
        status === "ok" ? "Ready" : status === "skipped" ? "Skipped" : "Needs attention");
      const ms = document.createElement("span");
      ms.className = "ms";
      ms.textContent = t("startup.ms", "{n} ms").replace("{n}", String(s.ms == null ? 0 : s.ms));
      head.appendChild(nm); head.appendChild(ms); head.appendChild(st);
      li.appendChild(head);
      if (s.detail) li.appendChild(line("detail", String(s.detail)));
      if (status === "failed") {
        if (s.repair) li.appendChild(line("repair", String(s.repair)));
        const acts = document.createElement("div");
        acts.className = "acts";
        const retry = document.createElement("button");
        retry.type = "button";
        retry.textContent = t("startup.retry", "Try again");
        retry.addEventListener("click", () => load());
        const skip = document.createElement("button");
        skip.type = "button";
        skip.className = "startup-skip";
        skip.dataset.id = String(s.id || "");
        skip.textContent = t("startup.skip", "Skip this step");
        skip.addEventListener("click", () => {
          if (s.id && !state.skip.includes(s.id)) state.skip.push(s.id);
          load();
        });
        acts.appendChild(retry); acts.appendChild(skip);
        li.appendChild(acts);
      }
      box.appendChild(li);
    }
    const verd = $("startupVerdict");
    const ready = state.doc.ready === true;
    if (verd) {
      verd.className = ready ? "" : "bad";
      verd.textContent = ready
        ? t("startup.ready", "All set — AiDog is ready.")
        : t("startup.notReady", "Some steps still need attention.");
    }
    const cont = $("startupContinue");
    if (cont) cont.hidden = !state.boot;
    if (state.boot && ready) setTimeout(continueBoot, 350);
  }
  function continueBoot() {
    if (state.continued) return;
    state.continued = true;
    try {
      if (window.aidogShell && typeof window.aidogShell.startupContinue === "function") {
        window.aidogShell.startupContinue();
      } else {
        window.postMessage({ type: "startup-continue" }, "*");
      }
    } catch (e) {}
  }
  async function load() {
    const q = state.skip.length ? ("?skip=" + encodeURIComponent(state.skip.join(","))) : "";
    try {
      const res = await fetch("/api/startup" + q, { cache: "no-store" });
      const doc = await res.json().catch(() => null);
      // Older consoles do not expose /api/startup (404) or answer a shape
      // without steps. During boot that must never trap the window on the
      // progress page -- continue straight to the console.
      if (!res.ok || !doc || typeof doc !== "object" || Array.isArray(doc) ||
          !Array.isArray(doc.steps) || !doc.steps.length) {
        render({ ready: true, steps: [] });
        if (state.boot) continueBoot();
        return;
      }
      render(doc);
    } catch (e) {
      if (state.boot) { render({ ready: true, steps: [] }); continueBoot(); }
      else render({ ready: false, steps: [] });
    }
  }
  const retry = $("startupRetry");
  if (retry) retry.addEventListener("click", load);
  const cont = $("startupContinue");
  if (cont) cont.addEventListener("click", continueBoot);
  (async () => { await loadLang(); await load(); })();
})();
