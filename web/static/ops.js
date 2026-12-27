/* Operations panel (P3): owner-facing doors for the backend features that
   otherwise only had HTTP routes — cache state, rate-limit continuations,
   machines, self-repair, automation reviews, job suggestions, skill review +
   revoked list, computer-use batches, mission continue/unblock, new settings
   blocks and a half-duplex voice session. It is an additive overlay so the
   eleven-view console contract stays untouched. */
(function () {
  "use strict";
  var TOKEN_KEY = "aidog_token";
  function tr(k, f) {
    try { if (typeof t === "function") return t(k, f); } catch (e) {}
    return f || k;
  }
  function esc(v) {
    return String(v == null ? "" : v).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function token() { try { return localStorage.getItem(TOKEN_KEY) || ""; } catch (e) { return ""; } }
  async function call(path, opts) {
    opts = opts || {};
    var headers = Object.assign({}, opts.headers || {});
    if (!opts.raw) headers["Content-Type"] = "application/json";
    var tok = token();
    if (tok) headers["Authorization"] = "Bearer " + tok;
    var init = { method: opts.method || "GET", headers: headers };
    if (opts.body !== undefined) init.body = JSON.stringify(opts.body);
    if (opts.signal) init.signal = opts.signal;
    var res = await fetch(path, init);
    var body = await res.json().catch(function () { return {}; });
    if (!res.ok) throw new Error((body && (body.error || (body.details && body.details[0]))) || ("HTTP " + res.status));
    return body || {};
  }
  var state = { open: false, data: {}, busy: false, voice: null, voiceTimer: null, voiceSeq: 0, voiceStream: null, voiceRec: null, voiceChunks: [], lastFocus: null };

  function styleOnce() {
    if (document.getElementById("opsStyle")) return;
    var st = document.createElement("style");
    st.id = "opsStyle";
    st.textContent = [
      "#opsLayer{position:fixed;inset:0;z-index:9999;background:rgba(0,0,0,.45);display:flex;align-items:center;justify-content:center;padding:24px;box-sizing:border-box}",
      "#opsLayer[hidden]{display:none}",
      ".ops-card{background:#fcfcfa;color:#001633;width:min(980px,96vw);max-height:92vh;overflow:auto;border-radius:14px;padding:20px 22px;box-shadow:0 12px 48px rgba(0,0,0,.28);font:14px/1.5 system-ui,sans-serif}",
      ".ops-head{display:flex;align-items:center;gap:10px;border-bottom:1px solid #d7e0ea;padding-bottom:10px;margin-bottom:12px}",
      ".ops-head h2{margin:0;font-size:19px;flex:1}",
      ".ops-sec{border:1px solid #d7e0ea;border-radius:10px;padding:12px;margin:12px 0;background:#fff}",
      ".ops-sec h3{margin:0 0 8px;font-size:15px}",
      ".ops-row{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:5px 0}",
      ".ops-item{border-top:1px solid #eef2f6;padding:8px 0}",
      ".ops-item:first-of-type{border-top:0}",
      ".ops-muted{color:#52657a;font-size:12.5px}",
      ".ops-pre{background:#f4f7fa;border-radius:6px;padding:8px;white-space:pre-wrap;word-break:break-word;font:12px/1.45 ui-monospace,Consolas,monospace;max-height:220px;overflow:auto}",
      ".ops-card input,.ops-card select,.ops-card textarea{font:inherit;border:1px solid #a5b7ca;border-radius:6px;padding:4px 7px;background:#fff;color:#001633}",
      ".ops-card textarea{width:100%;box-sizing:border-box;font-family:ui-monospace,Consolas,monospace;font-size:12px}",
      ".ops-card button{border:1px solid #a5b7ca;background:#fff;color:#001633;border-radius:6px;padding:4px 10px;cursor:pointer;min-height:28px}",
      ".ops-card button.primary{background:#2892ff;color:#fff;border-color:#2892ff}",
      ".ops-msg{margin:6px 0;color:#0a5a2a}",
      ".ops-msg:empty{display:none}",
      ".ops-err{color:#9b1c1c}",
      ".ops-card:focus{outline:none}",
      ".ops-card button:focus-visible,.ops-card input:focus-visible,.ops-card select:focus-visible,.ops-card textarea:focus-visible{outline:2px solid #2892ff;outline-offset:2px}",
      ".ops-card button:disabled{opacity:.55;cursor:default}",
      ".ops-msg[role=alert]{color:#9b1c1c;font-weight:600}",
      "@media (max-width:640px){#opsLayer{padding:0;align-items:stretch}.ops-card{width:100vw;max-width:100vw;max-height:100vh;height:100%;border-radius:0;padding:14px}.ops-head h2{font-size:17px}.ops-row{gap:8px}.ops-card button{min-height:36px}}",
      "@media (prefers-reduced-motion: reduce){.ops-card *{transition:none!important;animation:none!important}}",
      ".a-ver{cursor:default}"
    ].join("\n");
    document.head.appendChild(st);
  }

  function layer() {
    var el = document.getElementById("opsLayer");
    if (el) return el;
    styleOnce();
    el = document.createElement("div");
    el.id = "opsLayer";
    el.hidden = true;
    el.innerHTML = '<div class="ops-card" role="dialog" aria-modal="true" aria-labelledby="opsTitle" tabindex="-1">' +
      '<div class="ops-head"><h2 id="opsTitle"></h2><button type="button" id="opsClose"></button></div>' +
      '<div class="ops-msg" id="opsMsg" role="status" aria-live="polite"></div><div id="opsBody"></div></div>';
    document.body.appendChild(el);
    el.addEventListener("click", function (e) { if (e.target === el) closeOps(); });
    return el;
  }

  function setMsg(text, err) {
    var el = document.getElementById("opsMsg");
    if (!el) return;
    el.textContent = text || "";
    el.className = "ops-msg" + (err ? " ops-err" : "");
    el.setAttribute("role", err ? "alert" : "status");
  }
  function setExpanded(open) {
    ["opsBtn", "aOps"].forEach(function (id) {
      var b = document.getElementById(id);
      if (b) b.setAttribute("aria-expanded", open ? "true" : "false");
    });
  }
  function focusables(root) {
    if (!root) return [];
    return Array.prototype.slice.call(root.querySelectorAll(
      'a[href],button:not([disabled]),input:not([disabled]),select:not([disabled]),textarea:not([disabled]),[tabindex]:not([tabindex="-1"])'
    )).filter(function (n) { return n.offsetParent !== null || n === document.activeElement; });
  }
  function el(id) { return document.getElementById(id); }
  function sec(title, id) {
    return '<section class="ops-sec" id="' + id + '"><h3>' + esc(title) + '</h3><div class="ops-slot">' +
      tr("ops.loading", "loading…") + '</div></section>';
  }

  async function loadSection(id, fn) {
    var root = document.getElementById(id);
    if (!root) return;
    var slot = root.querySelector(".ops-slot");
    try { await fn(slot); }
    catch (e) { if (slot) slot.innerHTML = '<div class="ops-err">' + esc(e.message || String(e)) + '</div>'; }
  }

  function bindDelegated(root) {
    root.onclick = function (e) {
      var b = e.target && e.target.closest ? e.target.closest("button[data-ops]") : null;
      if (b) { void onAction(b.dataset.ops, b.dataset).catch(function (err) { setMsg(err.message || String(err), true); }); return; }
      var l = e.target && e.target.closest ? e.target.closest('[data-fill]') : null;
      if (l) {
        var area = el("opsSettingsJson");
        if (area && state.data.settings && state.data.settings[l.dataset.block]) {
          area.value = JSON.stringify(state.data.settings[l.dataset.block], null, 2);
        }
      }
    };
    root.onchange = function (e) {
      if (e.target && e.target.id === "opsSettingsBlock") {
        var area = el("opsSettingsJson");
        var blk = e.target.value;
        if (area && state.data.settings) area.value = JSON.stringify(state.data.settings[blk] || {}, null, 2);
      }
    };
  }

  async function refreshAll() {
    if (state.busy) return;
    state.busy = true;
    setMsg("");
    try {
      var p = await Promise.allSettled([
        call("/api/cache"), call("/api/rate-limit"), call("/api/machines"),
        call("/api/selfrepair"), call("/api/automation-reviews"),
        call("/api/job-suggestions"), call("/api/computer/capability"),
        call("/api/mission"), call("/api/settings"), call("/api/skills")
      ]);
      state.data = {
        cache: p[0].value || null, rate: p[1].value || null, machines: p[2].value || null,
        repair: p[3].value || null, reviews: p[4].value || null, jobs: p[5].value || null,
        computer: p[6].value || null, mission: p[7].value || null,
        settings: (p[8].value && (p[8].value.settings || p[8].value)) || {},
        skills: p[9].value || null
      };
      renderAll();
    } finally { state.busy = false; }
  }

  function renderAll() {
    var body = document.getElementById("opsBody");
    if (!body) return;
    body.innerHTML = [
      sec("Prompt cache", "opsCache"),
      sec("Usage-limit continuations", "opsRate"),
      sec("Machines", "opsMachines"),
      sec("Scheduled-job self-repair", "opsRepair"),
      sec("Automation instruction reviews", "opsReviews"),
      sec("Conversation schedule suggestions", "opsJobs"),
      sec("Skill pre-install review + revoked list", "opsSkills"),
      sec("Computer use (desktop batches)", "opsComputer"),
      sec("Missions", "opsMission"),
      sec("Voice session (realtime half-duplex)", "opsVoice"),
      sec("Advanced settings (new blocks)", "opsSettings")
    ].join("");
    loadSection("opsCache", renderCache);
    loadSection("opsRate", renderRate);
    loadSection("opsMachines", renderMachines);
    loadSection("opsRepair", renderRepair);
    loadSection("opsReviews", renderReviews);
    loadSection("opsJobs", renderJobs);
    loadSection("opsSkills", renderSkills);
    loadSection("opsComputer", renderComputer);
    loadSection("opsMission", renderMission);
    loadSection("opsVoice", renderVoice);
    loadSection("opsSettings", renderSettings);
  }

  function renderCache(slot) {
    var d = state.data.cache || {};
    slot.innerHTML = '<div class="ops-row"><b>' + esc(d.state || "unknown") + '</b>' +
      '<span>' + tr("ops.cacheHit", "hit rate") + ': ' + esc(d.hit_rate == null ? "—" : (Math.round(d.hit_rate * 1000) / 10) + "%") + '</span>' +
      '<span>' + tr("ops.cacheSaved", "saved tokens") + ': ' + esc(d.estimated_saved_tokens == null ? "—" : d.estimated_saved_tokens) + '</span>' +
      '<span>' + tr("ops.cacheTtl", "TTL s") + ': ' + esc(d.ttl_sec == null ? "—" : d.ttl_sec) + '</span></div>' +
      '<div class="ops-row ops-muted">' + esc(d.note || "") + '</div>';
  }
  function renderRate(slot) {
    var rows = (state.data.rate && state.data.rate.pending) || [];
    if (!rows.length) { slot.innerHTML = '<div class="ops-muted">' + esc(tr("ops.rateNone", "no pending continuations")) + '</div>'; return; }
    slot.innerHTML = rows.map(function (r) {
      return '<div class="ops-item"><div class="ops-row"><code>' + esc(r.key) + '</code>' +
        ' <span>' + tr("ops.rateWait", "wait") + ' ' + esc(Math.round(r.due_in || 0)) + 's</span>' +
        ' <span>partial ' + esc(r.partial_chars || 0) + ' chars</span>' +
        ' <button data-ops="rate-cancel" data-key="' + esc(r.key) + '">' + esc(tr("ops.cancel", "Cancel")) + '</button></div></div>';
    }).join("") + '<div class="ops-row"><button data-ops="rate-cancel-all">' + esc(tr("ops.cancelAll", "Cancel all")) + '</button></div>';
  }
  function renderMachines(slot) {
    var d = state.data.machines || {};
    var hosts = d.hosts || [];
    var html = hosts.length ? hosts.map(function (h) {
      var st = h.status || {};
      return '<div class="ops-item"><div class="ops-row"><b>' + esc(h.name) + '</b><code>' + esc(h.user + "@" + h.host + ":" + h.port) + '</code>' +
        '<span>' + esc(h.policy || d.default || "ask") + '</span>' +
        '<span>' + tr("ops.credential", "credential") + ': ' + (h.credential_present ? 'yes' : 'no') + '</span>' +
        '<span>' + tr("ops.hostKey", "host key") + ': <code>' + esc(String(h.host_key || "").slice(0, 26)) + '…</code></span></div>' +
        '<div class="ops-row ops-muted">' + tr("ops.status", "status") + ': ' + esc(st.state || (st.reachable === true ? "reachable" : st.reachable === false ? (st.reason || "unreachable") : "not probed")) +
        (st.agent_version ? ' · agent ' + esc(st.agent_version) : '') + (st.os ? ' · ' + esc(st.os) : '') + '</div>' +
        '<div class="ops-row"><button data-ops="machine-probe" data-name="' + esc(h.name) + '">' + esc(tr("ops.probe", "Probe")) + '</button>' +
        '<button data-ops="machine-rotate" data-name="' + esc(h.name) + '">' + esc(tr("ops.rotateKey", "Rotate host key")) + '</button>' +
        '<button data-ops="machine-remove" data-name="' + esc(h.name) + '">' + esc(tr("ops.remove", "Remove")) + '</button></div></div>';
    }).join("") : '<div class="ops-muted">' + esc(tr("ops.machinesEmpty", "no machines registered")) + '</div>';
    html += '<div class="ops-row" style="margin-top:8px">' +
      '<input id="opmName" placeholder="name" maxlength="32">' +
      '<input id="opmUser" placeholder="user" maxlength="32">' +
      '<input id="opmHost" placeholder="host" maxlength="253">' +
      '<input id="opmPort" placeholder="22" value="22" size="5">' +
      '<input id="opmSlot" placeholder="credential slot" maxlength="64">' +
      '<input id="opmKey" placeholder="host key pin (optional)" maxlength="80">' +
      '<button class="primary" data-ops="machine-add">' + esc(tr("ops.addMachine", "Add machine")) + '</button></div>';
    slot.innerHTML = html;
  }
  function renderRepair(slot) {
    var rows = (state.data.repair && state.data.repair.plans) || [];
    if (!rows.length) { slot.innerHTML = '<div class="ops-muted">' + esc(tr("ops.repairNone", "no repair plans")) + '</div>'; return; }
    slot.innerHTML = rows.map(function (p) {
      var diag = p.diagnosis || {}, fix = p.fix || {};
      return '<div class="ops-item"><div class="ops-row"><b>' + esc(p.id) + '</b><span>job ' + esc(p.job_id) + '</span><span>' + esc(p.status) + '</span></div>' +
        '<div>' + esc((diag.summary || "") + " · " + (fix.label || "")) + '</div>' +
        '<div class="ops-muted">' + esc(p.job_label || "") + (p.verify && p.verify.result ? " · verify=" + esc(p.verify.result) : "") + '</div>' +
        (p.status === "pending" ? '<div class="ops-row"><button class="primary" data-ops="repair-approve" data-id="' + esc(p.id) + '">' + esc(tr("ops.approve", "Approve")) + '</button>' +
          '<button data-ops="repair-reject" data-id="' + esc(p.id) + '">' + esc(tr("ops.reject", "Reject")) + '</button>' +
          '<button data-ops="repair-cancel" data-id="' + esc(p.id) + '">' + esc(tr("ops.cancel", "Cancel")) + '</button></div>' : '') + '</div>';
    }).join("");
  }
  function renderReviews(slot) {
    var rows = (state.data.reviews && state.data.reviews.reviews) || [];
    if (!rows.length) { slot.innerHTML = '<div class="ops-muted">' + esc(tr("ops.reviewNone", "no instruction reviews")) + '</div>'; return; }
    slot.innerHTML = rows.map(function (r) {
      return '<div class="ops-item"><div class="ops-row"><b>' + esc(r.id) + '</b><span>job ' + esc(r.job_id) + '</span><span>' + esc(r.status) + '</span><span class="ops-muted">' + esc(r.reason || "") + '</span></div>' +
        '<div class="ops-pre">' + esc(r.suggested_text || "") + '</div>' +
        (r.status === "pending" ? '<div class="ops-row"><button class="primary" data-ops="review-approve" data-id="' + esc(r.id) + '">' + esc(tr("ops.approve", "Approve")) + '</button>' +
          '<button data-ops="review-reject" data-id="' + esc(r.id) + '">' + esc(tr("ops.reject", "Reject")) + '</button></div>' : '') + '</div>';
    }).join("");
  }
  function renderJobs(slot) {
    var rows = (state.data.jobs && state.data.jobs.suggestions) || [];
    if (!rows.length) { slot.innerHTML = '<div class="ops-muted">' + esc(tr("ops.jobNone", "no schedule suggestions")) + '</div>'; return; }
    slot.innerHTML = rows.map(function (c) {
      return '<div class="ops-item"><div class="ops-row"><b>' + esc(c.id) + '</b><code>' + esc(c.spec) + '</code><span>' + esc(c.kind) + '</span><span>' + esc(c.status) + '</span></div>' +
        '<div>' + esc(c.job_text || c.text_preview || "") + '</div>' +
        (c.status === "pending" ? '<div class="ops-row"><button class="primary" data-ops="job-approve" data-id="' + esc(c.id) + '">' + esc(tr("ops.approve", "Approve")) + '</button>' +
          '<button data-ops="job-dismiss" data-id="' + esc(c.id) + '">' + esc(tr("ops.dismiss", "Dismiss")) + '</button></div>' : '') + '</div>';
    }).join("");
  }
  function renderSkills(slot) {
    var settings = (state.data.settings || {});
    var revoked = ((settings.skills || {}).revoked) || [];
    var disabled = ((settings.skills || {}).disabled) || [];
    slot.innerHTML = '<div class="ops-row"><input id="opSkillSlug" placeholder="skill-slug" maxlength="64">' +
      '<button data-ops="skill-preview">' + esc(tr("ops.review", "Review")) + '</button></div>' +
      '<div id="opSkillResult"></div>' +
      '<div class="ops-item"><div><b>' + esc(tr("ops.revoked", "Revoked skills")) + '</b> (' + revoked.length + ')</div>' +
      (revoked.length ? revoked.map(function (s) {
        return '<span style="display:inline-block;margin:3px"><code>' + esc(s) + '</code> <button data-ops="skill-unrevoke" data-slug="' + esc(s) + '">' + esc(tr("ops.unrevoke", "Unrevoke")) + '</button></span>';
      }).join("") : '<div class="ops-muted">' + esc(tr("ops.revokedNone", "none")) + '</div>') +
      '<div class="ops-row"><input id="opRevokeSlug" placeholder="slug to revoke" maxlength="64">' +
      '<button data-ops="skill-revoke">' + esc(tr("ops.revoke", "Revoke")) + '</button></div></div>';
    state.data.__revoked = revoked.slice();
    state.data.__disabled = disabled.slice();
  }
  function renderComputer(slot) {
    var cap = state.data.computer || {};
    var sample = JSON.stringify([
      { op: "check", window: "Notepad", role: "Edit", name: "Text editor" },
      { op: "mouse", action: "click", x: 400, y: 300 },
      { op: "type_text", text: "hello" },
      { op: "key", combo: "CTRL+S" },
      { op: "process", action: "list", limit: 20 }
    ], null, 2);
    var inp = cap.input || {};
    slot.innerHTML = '<div class="ops-row ops-muted">' + tr("ops.capability", "capability") + ': ' +
      esc((cap.platform || "?") + " · " + (cap.backend || "none") + " · " + (cap.available ? "available" : (cap.why || "unavailable"))) + '</div>' +
      '<div class="ops-row ops-muted">' + tr("ops.inputCapability", "desktop input") + ': ' +
      esc((inp.backend || "none") + " · " + (inp.available ? "available" : (inp.why || "unavailable"))) + ' · ' +
      esc(cap.input_enabled ? "ON" : "OFF") + '</div>' +
      '<div class="ops-muted">' + esc(tr("ops.inputHint", "High-risk steps (coordinate mouse, global keyboard/type, process kill) always need an owner-approved plan id. Enable computer_use.input_enabled first.")) + '</div>' +
      '<textarea id="opCuSteps" rows="8">' + esc(sample) + '</textarea>' +
      '<div class="ops-row"><button data-ops="cu-plan">' + esc(tr("ops.plan", "Plan")) + '</button>' +
      '<input id="opCuApproval" placeholder="approval plan id (for high-risk)" maxlength="120">' +
      '<button class="primary" data-ops="cu-run">' + esc(tr("ops.run", "Run batch")) + '</button></div>' +
      '<div class="ops-pre" id="opCuResult"></div>';
  }
  function renderMission(slot) {
    var board = state.data.mission || {};
    var a = board.active;
    if (!a) { slot.innerHTML = '<div class="ops-muted">' + esc(tr("ops.missionNone", "no active mission")) + '</div>'; return; }
    var prog = a.progress || {};
    slot.innerHTML = '<div class="ops-row"><b>' + esc(a.id) + '</b><span>' + esc(a.state) + '</span><span>' + esc(a.goal || "") + '</span></div>' +
      '<div class="ops-row ops-muted">' + tr("ops.progress", "progress") + ': ' + esc((prog.done || 0) + "/" + (prog.total || 0)) +
      ' · continues ' + esc(a.continue_used || 0) + ' · queued ' + esc(a.continue_slices || 0) + '</div>' +
      '<div class="ops-row"><input id="opMisN" type="number" min="1" max="25" value="1" style="width:70px">' +
      '<button data-ops="mission-continue" data-id="' + esc(a.id) + '">' + esc(tr("ops.continue", "Continue N slices")) + '</button>' +
      '<button data-ops="mission-unblock" data-id="' + esc(a.id) + '">' + esc(tr("ops.unblock", "Clear blockers / unblock")) + '</button></div>';
  }
  function renderVoice(slot) {
    var v = state.voice || {};
    var hasMic = !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
    slot.innerHTML = '<div class="ops-row ops-muted">' + esc(tr("ops.voiceHint", "Half-duplex voice session: start, record one sentence, the transcript runs one turn and reply events are spoken.")) + '</div>' +
      '<div class="ops-row"><button class="primary" data-ops="voice-start">' + esc(tr("ops.voiceStart", "Start voice session")) + '</button>' +
      '<button data-ops="voice-record"' + (v.id && hasMic ? '' : ' disabled') + '>' + esc(tr("ops.voiceRecord", "Record / stop")) + '</button>' +
      '<button data-ops="voice-barge"' + (v.id ? '' : ' disabled') + '>' + esc(tr("ops.voiceBarge", "Interrupt / listen")) + '</button>' +
      '<button data-ops="voice-cancel"' + (v.id ? '' : ' disabled') + '>' + esc(tr("ops.cancel", "Cancel")) + '</button>' +
      '<button data-ops="voice-close"' + (v.id ? '' : ' disabled') + '>' + esc(tr("ops.close", "Close")) + '</button></div>' +
      '<div class="ops-muted">' + esc(hasMic ? (v.status || "") : (tr("ops.voiceNoMic", "microphone/MediaRecorder unavailable in this browser"))) + '</div>' +
      '<div class="ops-pre" id="opVoiceOut">' + esc(v.log || "") + '</div><div id="opVoiceApproval"></div>';
    if (state.voice && state.voice.pendingApproval) {
      var p = state.voice.pendingApproval;
      el("opVoiceApproval").innerHTML = '<div class="ops-row"><b>' + esc(tr("ops.voiceApproval", "Approval requested")) + ':</b> <code>' + esc(p.plan_id || "") + '</code> ' + esc(p.summary || "") +
        '<button class="primary" data-ops="voice-approve">' + esc(tr("ops.approve", "Approve")) + '</button>' +
        '<button data-ops="voice-reject">' + esc(tr("ops.reject", "Reject")) + '</button></div>';
    }
  }
  function renderSettings(slot) {
    var s = state.data.settings || {};
    var blocks = ["delegation", "scheduler", "routinereview", "suggestions", "computer_use", "cache_life", "compaction", "mission", "machines", "skills"];
    slot.innerHTML = '<div class="ops-row"><select id="opsSettingsBlock">' + blocks.map(function (b) {
      return '<option value="' + b + '">' + esc(b) + '</option>';
    }).join("") + '</select><button data-ops="settings-load">' + esc(tr("ops.load", "Load block")) + '</button>' +
      '<button class="primary" data-ops="settings-save">' + esc(tr("ops.save", "Save block")) + '</button></div>' +
      '<textarea id="opsSettingsJson" rows="10">' + esc(JSON.stringify(s.delegation || {}, null, 2)) + '</textarea>';
  }

  async function onAction(op, data) {
    data = data || {};
    try {
      if (op === "rate-cancel") { await call("/api/rate-limit", { method: "POST", body: { action: "cancel", key: data.key } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "rate-cancel-all") { await call("/api/rate-limit", { method: "POST", body: { action: "cancel-all" } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "machine-add") {
        var host = {}; ["name", "user", "host", "port", "slot", "key"].forEach(function (k) { var v = el("opm" + k.charAt(0).toUpperCase() + k.slice(1)).value.trim(); if (v) host[k === "slot" ? "credential_slot" : k === "key" ? "host_key" : k] = k === "port" ? Number(v) : v; });
        await call("/api/machines", { method: "POST", body: Object.assign({ action: "add" }, host) });
        setMsg(tr("ops.machineAdded", "Machine verified and saved."));
      } else if (op === "machine-probe") { await call("/api/machines", { method: "POST", body: { action: "probe", name: data.name } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "machine-rotate") { if (!window.confirm(tr("ops.rotateConfirm", "Verify and replace the pinned host key for this machine?"))) return; await call("/api/machines", { method: "POST", body: { action: "rotate", name: data.name } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "machine-remove") { if (!window.confirm(tr("ops.removeConfirm", "Remove this machine from the registry?"))) return; await call("/api/machines", { method: "POST", body: { action: "remove", name: data.name } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "repair-approve") { await call("/api/selfrepair", { method: "POST", body: { action: "approve", id: data.id } }); setMsg(tr("ops.approved", "Approved.")); }
      else if (op === "repair-reject") { await call("/api/selfrepair", { method: "POST", body: { action: "reject", id: data.id } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "repair-cancel") { await call("/api/selfrepair", { method: "POST", body: { action: "cancel", id: data.id } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "review-approve") { await call("/api/automation-reviews", { method: "POST", body: { action: "approve", id: data.id } }); setMsg(tr("ops.approved", "Approved.")); }
      else if (op === "review-reject") { await call("/api/automation-reviews", { method: "POST", body: { action: "reject", id: data.id } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "job-approve") { await call("/api/job-suggestions", { method: "POST", body: { action: "approve", id: data.id } }); setMsg(tr("ops.approved", "Approved.")); }
      else if (op === "job-dismiss") { await call("/api/job-suggestions", { method: "POST", body: { action: "dismiss", id: data.id } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "skill-preview") {
        var slug = (el("opSkillSlug") || {}).value.trim();
        var r = await call("/api/skills/preview", { method: "POST", body: { slug: slug } });
        var rv = (r && r.review) || {};
        var out = el("opSkillResult");
        if (out) {
          out.innerHTML = '<div class="ops-pre">' + esc(JSON.stringify({ slug: rv.slug, ok: rv.ok, reason: rv.reason, name: rv.name, description: rv.description, source: rv.source, revoked: rv.revoked, files: rv.files, findings: rv.findings }, null, 2)) + '</div>';
          if (rv.ok) { var ib = document.createElement("button"); ib.className = "primary"; ib.textContent = tr("ops.install", "Install staged skill"); ib.dataset.ops = "skill-install"; ib.dataset.slug = slug; out.appendChild(ib); }
        }
        return;
      } else if (op === "skill-install") { await call("/api/skills/install", { method: "POST", body: { slug: data.slug } }); setMsg(tr("ops.installed", "Installed.")); }
      else if (op === "skill-revoke") {
        var rs = (el("opRevokeSlug") || {}).value.trim();
        var list = (state.data.__revoked || []).slice();
        if (rs && list.indexOf(rs) < 0) list.push(rs);
        await call("/api/settings", { method: "POST", body: { skills: { disabled: state.data.__disabled || [], revoked: list } } });
        setMsg(tr("ops.done", "Done."));
      } else if (op === "skill-unrevoke") {
        var list2 = (state.data.__revoked || []).filter(function (x) { return x !== data.slug; });
        await call("/api/settings", { method: "POST", body: { skills: { disabled: state.data.__disabled || [], revoked: list2 } } });
        setMsg(tr("ops.done", "Done."));
      } else if (op === "cu-plan" || op === "cu-run") {
        var steps;
        try { steps = JSON.parse(el("opCuSteps").value); } catch (e) { throw new Error("steps must be valid JSON"); }
        var out2 = el("opCuResult");
        if (op === "cu-plan") {
          var pr = await call("/api/computer/plan", { method: "POST", body: { steps: steps } });
          if (out2) out2.textContent = JSON.stringify(pr, null, 2);
          return;
        }
        var rr = await call("/api/computer/run", { method: "POST", body: { steps: steps, approval: (el("opCuApproval") || {}).value.trim() } });
        if (out2) out2.textContent = JSON.stringify(rr, null, 2);
        setMsg(tr("ops.done", "Done."));
      } else if (op === "mission-continue") {
        var n = Number((el("opMisN") || {}).value || 1);
        await call("/api/mission", { method: "POST", body: { action: "continue", id: data.id, n: n } });
        setMsg(tr("ops.done", "Done."));
      } else if (op === "mission-unblock") { await call("/api/mission", { method: "POST", body: { action: "unblock", id: data.id, note: "cleared from operations panel" } }); setMsg(tr("ops.done", "Done.")); }
      else if (op === "settings-load") {
        var blk = (el("opsSettingsBlock") || {}).value;
        if (el("opsSettingsJson")) {
          el("opsSettingsJson").value = JSON.stringify((state.data.settings || {})[blk] || {}, null, 2);
        }
      }
      else if (op === "settings-save") {
        var block = (el("opsSettingsBlock") || {}).value;
        var parsed;
        try { parsed = JSON.parse((el("opsSettingsJson") || {}).value || "{}"); } catch (e) { throw new Error("JSON is invalid"); }
        var body = {}; body[block] = parsed;
        await call("/api/settings", { method: "POST", body: body });
        setMsg(tr("ops.saved", "Saved."));
      } else if (op.indexOf("voice-") === 0) {
        await onVoiceAction(op, data);
        return;
      }
      await refreshAll();
    } catch (e) {
      setMsg((e && e.message) || String(e), true);
    }
  }

  async function onVoiceAction(op) {
    var v = state.voice || (state.voice = { id: "", status: "", log: "", pendingApproval: null });
    if (op === "voice-start") {
      var r = await call("/api/voice/session", { method: "POST", body: { action: "start" } });
      v.id = r.session_id || ""; v.log = tr("ops.voiceStarted", "session started") + "\n"; v.status = tr("ops.voiceReady", "session ready — record a sentence"); v.pendingApproval = null;
    } else if (op === "voice-close" || op === "voice-cancel") {
      if (v.id) {
        try { await call("/api/voice/session", { method: "POST", body: { id: v.id, action: op === "voice-close" ? "close" : "cancel" } }); } catch (e) {}
        stopVoicePump();
        v.id = ""; v.status = tr("ops.voiceClosed", "session closed");
      }
    } else if (op === "voice-barge") {
      if (!v.id) return;
      await call("/api/voice/session", { method: "POST", body: { id: v.id, action: "barge_in" } });
      v.log += tr("ops.voiceBargeSent", "barge-in sent") + "\n";
      startVoicePump();
    } else if (op === "voice-record") {
      await toggleVoiceRecord();
    } else if (op === "voice-approve" || op === "voice-reject") {
      if (!v.id) return;
      var dec = op === "voice-approve" ? "approve" : "reject";
      await call("/api/voice/session", { method: "POST", body: { id: v.id, action: "approval", decision: dec } });
      v.pendingApproval = null;
    }
    renderVoiceRefresh();
  }

  function renderVoiceRefresh() {
    var root = document.getElementById("opsVoice");
    if (!root) return;
    var slot = root.querySelector(".ops-slot");
    if (slot) renderVoice(slot);
  }
  async function toggleVoiceRecord() {
    var v = state.voice || (state.voice = {});
    if (!v.id) throw new Error("start a voice session first");
    if (state.voiceRec && state.voiceRec.state !== "inactive") {
      state.voiceRec.stop();
      return;
    }
    state.voiceStream = await navigator.mediaDevices.getUserMedia({ audio: true });
    state.voiceChunks = [];
    var rec = new MediaRecorder(state.voiceStream);
    state.voiceRec = rec;
    rec.ondataavailable = function (e) { if (e.data && e.data.size) state.voiceChunks.push(e.data); };
    rec.onstop = async function () {
      try {
        if (state.voiceStream) state.voiceStream.getTracks().forEach(function (t) { try { t.stop(); } catch (e) {} });
        state.voiceStream = null;
        var blob = new Blob(state.voiceChunks, { type: rec.mimeType || "audio/webm" });
        var tok = token();
        var sr = await fetch("/api/stt", { method: "POST", headers: { "Content-Type": blob.type, "Authorization": "Bearer " + tok }, body: blob });
        var sd = await sr.json().catch(function () { return {}; });
        if (!sr.ok || !sd.text) throw new Error(sd.error || "transcription failed");
        v.log += tr("ops.voiceHeard", "heard: ") + sd.text + "\n";
        await call("/api/voice/session", { method: "POST", body: { id: v.id, action: "transcript", text: sd.text } });
        v.status = tr("ops.voiceThinking", "thinking…");
        renderVoiceRefresh();
        startVoicePump();
      } catch (e) {
        v.status = (e && e.message) || String(e);
        renderVoiceRefresh();
      }
    };
    rec.start();
    v.status = tr("ops.voiceRecording", "recording — press Record / stop to finish");
    renderVoiceRefresh();
  }
  function stopVoicePump() {
    if (state.voiceTimer) { clearTimeout(state.voiceTimer); state.voiceTimer = null; }
  }
  function startVoicePump() {
    stopVoicePump();
    var poll = async function () {
      var v = state.voice || {};
      if (!v.id) return;
      try {
        var r = await call("/api/voice/session?id=" + encodeURIComponent(v.id) + "&since=" + encodeURIComponent(String(state.voiceSeq || 0)));
        if (typeof r.last_seq === "number") state.voiceSeq = r.last_seq;
        if (r.pending_approval && r.pending_approval.plan_id) v.pendingApproval = r.pending_approval;
        for (const ev of (r.events || [])) {
          if (ev.type === "reply" || ev.type === "speak") {
            var txt = (ev.data && ev.data.text) || "";
            if (ev.type === "reply" && txt) v.log += "assistant: " + txt + "\n";
            if (ev.type === "speak" && txt && !v._spoke) {
              v._spoke = true;
              try {
                var say = await fetch("/api/say", { method: "POST", headers: { "Content-Type": "application/json", "Authorization": "Bearer " + token() }, body: JSON.stringify({ text: txt, lang: (state.lang || "en") }) });
                if (say.ok) { var url = URL.createObjectURL(await say.blob()); var a = new Audio(url); a.play().catch(function () {}); }
              } catch (e) {}
            }
          } else if (ev.type === "progress") {
            v.status = tr("ops.voiceThinking", "thinking…");
          } else if (ev.type === "approval_request") {
            v.pendingApproval = ev.data || {};
          } else if (ev.type === "approval_decision") {
            v.pendingApproval = null;
            if ((ev.data && ev.data.decision) === "timeout") {
              v.log += tr("ops.voiceApprovalExpired", "This request expired before a decision was recorded.") + "\n";
            }
          } else if (ev.type === "error") {
            v.log += "error: " + ((ev.data && ev.data.error) || "failed") + "\n";
          } else if (ev.type === "state" && ev.data && ev.data.state === "listening") {
            v._spoke = false;
            v.status = tr("ops.voiceReady", "session ready — record a sentence");
          }
        }
        renderVoiceRefresh();
        if (r.state !== "closed") state.voiceTimer = setTimeout(poll, 350);
      } catch (e) {
        v.status = (e && e.message) || String(e);
        renderVoiceRefresh();
      }
    };
    state.voiceTimer = setTimeout(poll, 150);
  }

  async function openOps() {
    var l = layer();
    state.lastFocus = document.activeElement;
    l.hidden = false;
    state.open = true;
    setExpanded(true);
    el("opsTitle").textContent = tr("ops.title", "Operations");
    el("opsClose").textContent = tr("ops.close", "Close");
    el("opsClose").setAttribute("aria-label", tr("ops.close", "Close"));
    bindDelegated(document.getElementById("opsBody"));
    await refreshAll();
    setTimeout(function () {
      var c = el("opsClose");
      if (c && state.open) { try { c.focus(); } catch (e) {} }
    }, 0);
  }
  function closeOps() {
    var l = document.getElementById("opsLayer");
    if (l) l.hidden = true;
    state.open = false;
    setExpanded(false);
    stopVoicePump();
    if (state.lastFocus && state.lastFocus.isConnected && state.lastFocus.focus) {
      try { state.lastFocus.focus(); } catch (e) {}
    }
    state.lastFocus = null;
  }

  function wireButton(id) {
    var b = document.getElementById(id);
    if (!b) return;
    b.setAttribute("aria-haspopup", "dialog");
    b.setAttribute("aria-expanded", "false");
    b.addEventListener("click", function (e) { e.preventDefault(); void openOps(); });
  }
  wireButton("opsBtn");
  wireButton("aOps");
  document.addEventListener("keydown", function (e) {
    if (!state.open) return;
    if (e.key === "Escape") { closeOps(); return; }
    if (e.key !== "Tab") return;
    var card = document.querySelector("#opsLayer .ops-card");
    var list = focusables(card);
    if (!list.length) return;
    var first = list[0], last = list[list.length - 1];
    if (e.shiftKey && (document.activeElement === first || document.activeElement === card)) {
      e.preventDefault(); last.focus();
    } else if (!e.shiftKey && document.activeElement === last) {
      e.preventDefault(); first.focus();
    }
  });
  // close button lives in the overlay created on first open
  document.addEventListener("click", function (e) {
    if (e.target && e.target.id === "opsClose") closeOps();
  });
  window.AidogOps = { open: openOps, close: closeOps, refresh: refreshAll };
})();
