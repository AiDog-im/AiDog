/* AiDog Camera — on-demand local camera preview and still capture.
   Privacy: never starts on load; the stream is stopped on Stop, Close and
   page unload; frames stay in this page (canvas/snapshot only, no upload);
   saving is an explicit user click. English source per repo i18n policy. */
(function () {
  "use strict";
  const $ = (id) => document.getElementById(id);
  const state = { dict: {}, active: false, stream: null, shotUrl: "", lang: "en",
                  scanning: false, scanTimer: 0, scanFound: false,
                  shotData: "", asking: false };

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
  function setState(key, fallback) {
    const el = $("camState");
    if (el) el.textContent = t(key, fallback);
  }
  function setHint(text) {
    const el = $("camHint");
    if (el) el.textContent = text || "";
  }
  async function loadLang() {
    try {
      const sdoc = await fetch("/api/settings", { cache: "no-store" }).then((r) => r.ok ? r.json() : {});
      const fromUrl = new URLSearchParams(location.search).get("lang");
      const tag = fromUrl || (sdoc && sdoc.language) || navigator.language || "en";
      state.lang = /^zh\b/i.test(String(tag)) ? "zh" : "en";
      const res = await fetch("/static/i18n/" + state.lang + ".json");
      state.dict = res.ok ? await res.json() : {};
    } catch (e) { state.dict = {}; }
    applyI18n();
  }

  function stopScan() {
    state.scanning = false;
    if (state.scanTimer) { clearTimeout(state.scanTimer); state.scanTimer = 0; }
    const ov = $("camScan");
    if (ov) ov.classList.remove("on");
  }

  function stopCamera() {
    stopScan();
    state.scanFound = false;
    const qr = $("camQr");
    if (qr) { qr.hidden = true; qr.textContent = ""; qr.classList.remove("on"); }
    const again = $("camAgain");
    if (again) again.hidden = true;
    state.shotData = "";
    const askBox = $("camAskBox");
    if (askBox) askBox.hidden = true;
    const out = $("camOut");
    if (out) { out.hidden = true; out.textContent = ""; }
    try {
      if (state.stream) state.stream.getTracks().forEach((tr) => { try { tr.stop(); } catch (e) {} });
    } catch (e) { /* ignore */ }
    state.stream = null;
    state.active = false;
    const video = $("camVideo");
    if (video) {
      try { video.pause(); } catch (e) {}
      video.srcObject = null;
      video.hidden = true;
    }
    const off = $("camOff");
    if (off) off.hidden = false;
    const dw = $("camDeviceWrap");
    if (dw) dw.hidden = true;
    const privacy = $("camPrivacy");
    if (privacy) privacy.hidden = true;
    for (const id of ["camStop", "camShoot", "camSave", "camAgain"]) {
      const el = $(id);
      if (el) el.hidden = true;
    }
    const shot = $("camShot");
    if (shot) shot.hidden = true;
    if (state.shotUrl) {
      try { URL.revokeObjectURL(state.shotUrl); } catch (e) {}
      state.shotUrl = "";
    }
    setHint("");
    setState("cam.off", "Camera is off");
  }

  function qualityHint() {
    const video = $("camVideo");
    const canvas = $("camCanvas");
    if (!video || !canvas || !state.active) return;
    const w = video.videoWidth || 0, h = video.videoHeight || 0;
    if (!w || !h) return;
    try {
      const sw = 64, sh = Math.max(1, Math.round(64 * h / w));
      canvas.width = sw; canvas.height = sh;
      const ctx = canvas.getContext("2d", { willReadFrequently: true });
      if (!ctx) return;
      ctx.drawImage(video, 0, 0, sw, sh);
      const data = ctx.getImageData(0, 0, sw, sh).data;
      let sum = 0, n = 0;
      for (let i = 0; i < data.length; i += 4) {
        sum += 0.299 * data[i] + 0.587 * data[i + 1] + 0.114 * data[i + 2];
        n += 1;
      }
      const avg = n ? sum / n : 128;
      setHint(avg < 45 ? t("cam.dark", "Too dark — move closer or add light.")
        : avg > 220 ? t("cam.bright", "Too bright — avoid direct light.")
        : t("cam.good", "Looks clear."));
    } catch (e) { /* quality hint is best-effort */ }
  }

  function startScan() {
    if (!state.active) return;
    if (typeof window.jsQR !== "function") return;
    stopScan();
    state.scanning = true;
    state.scanFound = false;
    const qr = $("camQr");
    if (qr) { qr.hidden = true; qr.textContent = ""; qr.classList.remove("on"); }
    const again = $("camAgain");
    if (again) again.hidden = true;
    const ov = $("camScan");
    if (ov) ov.classList.add("on");
    setHint(t("cam.task.qrD", "Point at your phone's response code. Verification happens here."));
    const tick = () => {
      if (!state.scanning || !state.active) return;
      const video = $("camVideo"), canvas = $("camCanvas");
      const w = video ? (video.videoWidth || 0) : 0;
      const h = video ? (video.videoHeight || 0) : 0;
      if (video && canvas && w > 0 && h > 0) {
        try {
          const sw = Math.min(480, w);
          const sh = Math.max(1, Math.round(sw * h / w));
          canvas.width = sw; canvas.height = sh;
          const ctx = canvas.getContext("2d", { willReadFrequently: true });
          if (ctx) {
            ctx.drawImage(video, 0, 0, sw, sh);
            const img = ctx.getImageData(0, 0, sw, sh);
            const found = window.jsQR(img.data, sw, sh, { inversionAttempts: "attemptBoth" });
            if (found && found.data) {
              const data = String(found.data || "").trim();
              if (data && data.length <= 4096) {
                state.scanning = false;
                state.scanFound = true;
                if (ov) ov.classList.remove("on");
                setHint(t("cam.qrOk", "QR found"));
                if (qr) {
                  qr.dataset.value = data;
                  qr.textContent = t("cam.qrOk", "QR found");
                  qr.hidden = false;
                  qr.classList.add("on");
                }
                if (again) again.hidden = false;
                try {
                  if (window.aidogShell && typeof window.aidogShell.cameraQr === "function") {
                    window.aidogShell.cameraQr(data);
                  }
                  try {
                    if (typeof BroadcastChannel !== "undefined") {
                      const bc = new BroadcastChannel("aidog-camera");
                      bc.postMessage({ type: "qr", value: data });
                      bc.close();
                    }
                  } catch (e) { /* browser without BroadcastChannel uses paste */ }
                } catch (e) { /* optional desktop bridge */ }
                return;
              }
            }
          }
        } catch (e) { /* keep scanning; frame decode is best-effort */ }
      }
      state.scanTimer = setTimeout(tick, 220);
    };
    state.scanTimer = setTimeout(tick, 260);
  }

  async function listCameras() {
    const wrap = $("camDeviceWrap"), sel = $("camDevice");
    if (!wrap || !sel || !navigator.mediaDevices ||
        typeof navigator.mediaDevices.enumerateDevices !== "function") return;
    try {
      const all = await navigator.mediaDevices.enumerateDevices();
      const cams = (all || []).filter((d) => d && d.kind === "videoinput");
      if (!cams.length) { wrap.hidden = true; return; }
      const current = sel.value;
      sel.innerHTML = "";
      cams.forEach((d, i) => {
        const opt = document.createElement("option");
        opt.value = String(d.deviceId || "");
        opt.textContent = String(d.label || "") || (t("cam.title", "Camera") + " " + (i + 1));
        sel.appendChild(opt);
      });
      if (current && cams.some((d) => String(d.deviceId || "") === current)) sel.value = current;
      wrap.hidden = false;
    } catch (e) { wrap.hidden = true; }
  }

  async function restartForDevice(deviceId) {
    const stream = state.stream;
    try { if (stream) stream.getTracks().forEach((tr) => { try { tr.stop(); } catch (e) {} }); } catch (e) {}
    state.stream = null; state.active = false;
    const video = $("camVideo");
    if (video) { try { video.pause(); } catch (e) {} video.srcObject = null; }
    stopScan();
    const sel = $("camDevice");
    await startCamera();
    if (sel && deviceId) sel.value = deviceId;
  }

  async function startCamera() {
    if (state.active) return;
    if (!navigator.mediaDevices || typeof navigator.mediaDevices.getUserMedia !== "function") {
      setState("cam.unsupported", "No camera here.");
      return;
    }
    const start = $("camStart");
    if (start) start.disabled = true;
    try {
      const sel = $("camDevice");
      const wantId = sel ? String(sel.value || "") : "";
      const videoConstraints = { width: { ideal: 1280 }, height: { ideal: 720 } };
      if (wantId) videoConstraints.deviceId = { exact: wantId };
      const stream = await navigator.mediaDevices.getUserMedia({
        video: videoConstraints, audio: false });
      state.stream = stream;
      const video = $("camVideo");
      video.srcObject = stream;
      video.hidden = false;
      try { await video.play(); } catch (e) { /* autoplay may wait for data */ }
      state.active = true;
      const off = $("camOff");
      if (off) off.hidden = true;
      const privacy = $("camPrivacy");
      if (privacy) privacy.hidden = false;
      for (const id of ["camStop", "camShoot"]) {
        const el = $(id);
        if (el) el.hidden = false;
      }
      const save = $("camSave");
      if (save) save.hidden = true;
      const shot = $("camShot");
      if (shot) shot.hidden = true;
      setState("cam.on", "Camera is on — closes when you're done");
      void listCameras();
      setTimeout(qualityHint, 500);
      startScan();
      if (start) start.disabled = false;
    } catch (e) {
      if (start) start.disabled = false;
      const name = (e && e.name) || "";
      if (name === "NotAllowedError" || name === "SecurityError") {
        setState("cam.denied", "Camera permission is off — allow it in system settings.");
      } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
        setState("cam.none", "No camera found.");
      } else {
        setState("cam.unsupported", "No camera here.");
      }
      stopCamera();
      setStateFromError(name);
    }
  }
  function setStateFromError(name) {
    if (name === "NotAllowedError" || name === "SecurityError") {
      setState("cam.denied", "Camera permission is off — allow it in system settings.");
    } else if (name === "NotFoundError" || name === "DevicesNotFoundError") {
      setState("cam.none", "No camera found.");
    } else if (!state.active) {
      setState("cam.unsupported", "No camera here.");
    }
  }

  function shoot() {
    const video = $("camVideo"), canvas = $("camCanvas"), shot = $("camShot");
    if (!state.active || !video || !canvas || !shot) return;
    stopScan();
    const w = video.videoWidth || 0, h = video.videoHeight || 0;
    if (!w || !h) { setHint(t("cam.none", "No camera found.")); return; }
    qualityHint();
    canvas.width = w; canvas.height = h;
    const ctx = canvas.getContext("2d");
    if (!ctx) return;
    ctx.drawImage(video, 0, 0, w, h);
    const data = canvas.toDataURL("image/jpeg", 0.9);
    shot.src = data;
    shot.hidden = false;
    video.hidden = true;
    state.shotData = data;
    const save = $("camSave");
    if (save) {
      save.href = data;
      save.hidden = false;
    }
    const askBox = $("camAskBox");
    if (askBox) askBox.hidden = false;
    const out = $("camOut");
    if (out) { out.hidden = true; out.textContent = ""; }
    const q = $("camQuestion");
    if (q) q.value = "";
    const shootBtn = $("camShoot");
    if (shootBtn) shootBtn.hidden = true;
    setState("cam.taken", "Photo taken — not saved yet.");
  }

  async function askAiDog() {
    if (state.asking) return;
    const out = $("camOut"), askBtn = $("camAsk"), qEl = $("camQuestion");
    if (!state.shotData) return;
    const token = (function () {
      try { return localStorage.getItem("aidog_token") || ""; } catch (e) { return ""; }
    })();
    if (!token) {
      if (out) { out.hidden = false; out.textContent = t("cam.noToken", "Save the access token in the console first."); }
      return;
    }
    state.asking = true;
    if (askBtn) askBtn.disabled = true;
    if (out) { out.hidden = false; out.textContent = t("cam.asked", "AiDog is looking…"); }
    try {
      const question = qEl ? String(qEl.value || "").trim() : "";
      const res = await fetch("/api/camera/see", {
        method: "POST",
        headers: { "Content-Type": "application/json",
                   "Authorization": "Bearer " + token },
        body: JSON.stringify({ image: state.shotData, question: question || undefined }),
      });
      const doc = await res.json().catch(() => ({}));
      if (res.status === 401) {
        if (out) out.textContent = t("cam.noToken", "Save the access token in the console first.");
      } else if (!res.ok) {
        if (out) out.textContent = (doc && doc.error) ? String(doc.error)
          : t("cam.fail", "Could not ask AiDog — try again.");
      } else if (doc && doc.vision_rejected) {
        if (out) out.textContent = t("cam.visionNo", "This model cannot read pictures.");
      } else {
        const text = doc && doc.text ? String(doc.text) : "";
        if (out) out.textContent = text || t("cam.empty", "AiDog had nothing to say.");
      }
    } catch (e) {
      if (out) out.textContent = t("cam.fail", "Could not ask AiDog — try again.");
    } finally {
      state.asking = false;
      if (askBtn) askBtn.disabled = false;
    }
  }

  function closeCamera() {
    stopCamera();
    if (window.aidogShell && typeof window.aidogShell.hideWindow === "function") {
      window.aidogShell.hideWindow();
    } else {
      try { window.close(); } catch (e) { /* leave the tab open */ }
    }
  }

  function bind() {
    const start = $("camStart");
    if (start) start.addEventListener("click", startCamera);
    const stop = $("camStop");
    if (stop) stop.addEventListener("click", stopCamera);
    const dev = $("camDevice");
    if (dev) dev.addEventListener("change", () => {
      if (state.active) void restartForDevice(dev.value);
    });
    const shootBtn = $("camShoot");
    if (shootBtn) shootBtn.addEventListener("click", shoot);
    const again = $("camAgain");
    if (again) again.addEventListener("click", startScan);
    const askBtn = $("camAsk");
    if (askBtn) askBtn.addEventListener("click", askAiDog);
    const close = $("camClose");
    if (close) close.addEventListener("click", closeCamera);
    window.addEventListener("pagehide", stopCamera);
    window.addEventListener("beforeunload", stopCamera);
  }

  async function boot() {
    await loadLang();
    bind();
    stopCamera();
  }
  boot();

  // Final design G5-B: pick a task first, then open the camera on demand.
  (function wireCamTasks() {
    const btns = document.querySelectorAll("[data-cam-task]");
    btns.forEach((btn) => btn.addEventListener("click", () => {
      btns.forEach((b) => b.classList.toggle("is-sel", b === btn));
      const kind = btn.getAttribute("data-cam-task") || "";
      if (kind === "qr") {
        // QR scanning stays on the existing Scan flow.
        const scanBtn = document.getElementById("camStart");
        if (scanBtn) scanBtn.click();
        return;
      }
      const start = document.getElementById("camStart");
      if (start) start.click();
      if (kind === "ask") {
        // After the camera is on, guide the person to the one-photo ask box.
        setTimeout(() => {
          const box = document.getElementById("camAskBox");
          const q = document.getElementById("camQuestion");
          if (box && !box.hidden && q) q.focus();
        }, 500);
      }
    }));
  })();
})();
