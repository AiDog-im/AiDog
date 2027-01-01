/* AiDog takeover overlay: golden edge glow (glow mode) and the top
   execution bar (bar mode). Text/state comes from the console renderer via
   the desktop bridge; buttons only ask the shell to forward the action. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const mode = String(new URLSearchParams(location.search).get("mode") || "bar");
  document.body.className = mode === "glow" ? "glow" : "bar";
  if (mode === "glow") {
    if ($("toBar")) $("toBar").style.display = "none";
  }
  let state = {};
  function paint(s) {
    state = s || {};
    const labels = (state && typeof state.labels === "object") ? state.labels : {};
    const title = $("toTitle"), step = $("toStep"), action = $("toAction");
    const pause = $("toPause"), resume = $("toResume"), stop = $("toStop");
    if (title) title.textContent = labels.title || state.title || "AiDog is working";
    if (step) step.textContent = labels.step || state.step || "";
    if (action) action.textContent = state.action || labels.action || "";
    const paused = state.paused === true || state.status === "paused";
    if (pause) pause.hidden = paused;
    if (resume) resume.hidden = !paused;
    if (stop) stop.hidden = labels.hideStop === true || state.status === "done";
    if (mode === "bar" && labels.status) {
      document.body.dataset.status = String(labels.status);
    }
    const tg = $("toTarget");
    if (tg) {
      const t = state.target;
      const dead = ["done", "cancelled", "unverified", "blocked", "failed",
                    "dry_run", "guide"].indexOf(String(state.status || "")) >= 0;
      if (t && typeof t.x === "number" && typeof t.y === "number"
          && isFinite(t.x) && isFinite(t.y) && !dead && state.active !== false) {
        let nx = Math.max(0, Math.min(1, t.x));
        let ny = Math.max(0, Math.min(1, t.y));
        const lay = state.display;
        if (lay && lay.union && lay.primary && lay.union.width > 0
            && lay.union.height > 0) {
          nx = (lay.primary.x - lay.union.x + nx * lay.primary.width) / lay.union.width;
          ny = (lay.primary.y - lay.union.y + ny * lay.primary.height) / lay.union.height;
        }
        tg.hidden = false;
        tg.style.left = (nx * 100) + "%";
        tg.style.top = (ny * 100) + "%";
      } else {
        tg.hidden = true;
      }
    }
  }
  window.renderTakeover = paint;
  function ask(action) {
    try {
      if (window.aidogShell && typeof window.aidogShell.takeoverControl === "function") {
        window.aidogShell.takeoverControl(action);
      } else {
        window.postMessage({ type: "takeover-control", action }, "*");
      }
    } catch (e) {}
  }
  const on = (id, act) => { const el = $(id); if (el) el.addEventListener("click", () => ask(act)); };
  on("toPause", "pause");
  on("toResume", "resume");
  on("toStop", "cancel");
  if (window.aidogShell && typeof window.aidogShell.onTakeoverState === "function") {
    window.aidogShell.onTakeoverState((s) => paint(s));
  }
  window.addEventListener("message", (ev) => {
    const d = ev.data;
    if (d && d.type === "takeover-state") paint(d.state || {});
  });
})();
