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
