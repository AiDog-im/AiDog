'use strict';
// I'm AiDog desktop shell -- Electron entry point.
//
// Flow: resolve local install repo (repo.js) -> ensure local console
// (supervisor.js: attach if healthy, spawn if not) -> the same four-line
// next-steps card every install path ends with (nextsteps.js) -> main
// console window + HUD control window + system tray.
//
// Honest platform notes:
//   - Frameless transparent windows work on Windows and Linux (Linux needs
//     a compositor; verified here under WSLg). macOS not verified here.
//   - vibrancy is applied only on macOS (process.platform === 'darwin');
//     non-mac platforms fall back to plain alpha transparency.
//   - BrowserWindow.setOpacity is best-effort: the shell always remembers
//     the requested value per window (authoritative for getOpacity) and
//     applies it via setOpacity inside try/catch.

const {
  app,
  BrowserWindow,
  systemPreferences,
  Tray,
  Menu,
  ipcMain,
  screen,
  dialog,
  Notification,
  shell,
  nativeImage,
  globalShortcut,
} = require('electron');
const path = require('path');
const fs = require('fs');
const os = require('os');
const { spawn, spawnSync } = require('child_process');
const { resolveRepo, baseUrl, readPinnedPort } = require('./repo');
const { ensureConsole, stopSpawned } = require('./supervisor');
const { trayImage } = require('./trayimage.js');
const { syncDoor, loginItem, DOOR_NAME } = require('./door.js');
const trayhint = require('./trayhint.js');
const traychoice = require('./traychoice.js');
const traystate = require('./traystate.js');
const { trayCopy } = require('./traycopy.js');
const { ensureTray } = require('./trayonce.js');
const datadir = require('./datadir.js');
const { hudMenuCopy, hudMenuState } = require('./hudmenu.js');
const { coalesce } = require('./coalesce.js');
const {
  discoverInstall,
  consoleCommand,
  rememberInstall,
  readRemembered,
  isInstall,
  folderVersion,
} = require('./install');
const { nextSteps } = require('./nextsteps');
const { chromeOptions } = require('./chrome.js');
const { hudFrame, hudTween, tweenMs, REST_NEED, TWEEN_MS } = require('./hudframe.js');
const { plan: installPlan, install: installProduct, downloadTo } = require('./fetch.js');
const selfupdate = require('./selfupdate.js');
const resident = require('./resident.js');
const oldguard = require('./oldguard.js');

const argv = process.argv.slice(1);
const SELFTEST = argv.includes('--selftest');
// Some Windows machines (GPU drivers, remote sessions, VMs) paint Electron
// windows solid white when Chromium uses hardware acceleration. The Desktop
// is a text-and-card UI, not a game: software rendering costs nothing visible
// and starts reliably everywhere. Opt back in with AIDOG_HW_ACCEL=1.
const SOFTWARE_GL = process.platform === 'win32' && process.env.AIDOG_HW_ACCEL !== '1';
if (SOFTWARE_GL) app.disableHardwareAcceleration();
// One Desktop per OS user: the lock lives under Electron's userData, shared by
// versioned downloads and the stable resident exe alike. A second launch wakes
// the first window instead of growing a second tray icon.
const SINGLE_INSTANCE_LOCK = SELFTEST ? true : app.requestSingleInstanceLock();
if (!SINGLE_INSTANCE_LOCK) app.quit();
const NO_HUD = argv.includes('--no-hud');
const SELFTEST_LOAD_MS = 25000;
const SELFTEST_HARD_MS = 28000;

const state = {
  repo: null,
  base: null,
  console: null, // ensureConsole result: { mode, base, child? }
  mainWin: null,
  hudWin: null,
  guideWin: null,
  takeoverGlow: null,
  takeoverBar: null,
  takeoverState: null,
  cameraWin: null,
  guideReady: false,
  guideId: '',
  guidePending: null,
  guideHideTimer: null,
  guideTimer: null,
  tray: null,
  trayCopy: null,          // the page's own labels (car HUB-28)
  clickThrough: false,
  shellUpdating: false,
  setupOpen: false,
  quitting: false,
  mainLoad: null, // settle-timing promises for selftest
  hudLoad: null,
  hudNeed: null, // Car HUB-21: the {width, height} the HUD page last asked for
  hudAnchor: 'bottom', // 'bottom' (companion corner) or 'top' (assist compact bar)
  assistCompact: 'auto', // SSOT §4.2: auto | manual | off
  assistMode: false,
  assistFromMain: false,
  assistPrevAnchor: 'bottom',
  selftestTimer: null,
  selftestDone: false,
  activateRequested: false,
  rendererReloads: 0,
};

function log(msg) {
  if (SELFTEST) return; // keep selftest stdout to exactly one line
  console.error(`[aidog-desktop] ${msg}`);
  diagLog(msg);
}

function diagLog(msg) {
  if (SELFTEST) return;
  const line = `[${new Date().toISOString()}] ${msg}\n`;
  const targets = [];
  if (state.repo) targets.push(path.join(state.repo, 'state', 'desktop.log'));
  try {
    if (!state.repo) targets.push(path.join(app.getPath('userData'), 'desktop.log'));
  } catch { /* userData unavailable very early */ }
  for (const file of targets) {
    try {
      fs.mkdirSync(path.dirname(file), { recursive: true });
      fs.appendFileSync(file, line);
    } catch { /* diagnostics must never break boot */ }
  }
}

// Record renderer failures (crashes, failed loads, console errors) into
// state/desktop.log so a white window on a remote machine leaves a readable
// cause instead of silence. A crashed renderer gets one automatic reload.
function attachRendererDiagnostics(win, which) {
  try {
    win.webContents.on('console-message', (event, level, message, line, sourceId) => {
      let lvl = level;
      let msg = message;
      let src = sourceId;
      if (event && typeof event === 'object' && typeof event.message === 'string') {
        lvl = event.level;
        msg = event.message;
        src = event.sourceId;
      }
      const isErr = lvl === 3 || lvl === 'error';
      if (isErr) diagLog(`renderer[${which}] ${String(msg).slice(0, 500)} ${src || ''}:${line || 0}`);
    });
    win.webContents.on('did-fail-load', (_event, code, desc, url, isMainFrame) => {
      if (isMainFrame === false) return;
      diagLog(`load-fail[${which}] code=${code} desc=${desc} url=${url || ''}`);
    });
    win.webContents.on('unresponsive', () => diagLog(`unresponsive[${which}]`));
    win.webContents.on('render-process-gone', (_event, details) => {
      const reason = (details && details.reason) || 'unknown';
      const exitCode = (details && details.exitCode) || 0;
      diagLog(`renderer-gone[${which}] reason=${reason} exit=${exitCode}`);
      if (state.quitting || !isAlive(win)) return;
      if (state.rendererReloads >= 3) {
        diagLog(`renderer-reload-limit[${which}]`);
        return;
      }
      state.rendererReloads += 1;
      setTimeout(() => {
        if (!isAlive(win) || state.quitting) return;
        diagLog(`renderer-reload[${which}] attempt=${state.rendererReloads}`);
        try { win.webContents.reload(); } catch { /* window closed meanwhile */ }
      }, 600);
    });
  } catch { /* diagnostics are best-effort */ }
}

function isAlive(win) {
  return !!(win && !win.isDestroyed());
}

// ---------------------------------------------------------------------------
// IPC
// ---------------------------------------------------------------------------

function windowOf(event) {
  try {
    return BrowserWindow.fromWebContents(event.sender);
  } catch {
    return null;
  }
}

function send(win, channel, value) {
  if (isAlive(win)) {
    try {
      win.webContents.send(channel, value);
    } catch {
      /* window may be mid-destroy */
    }
  }
}

function clampOpacity(v) {
  const x = Number(v);
  if (!Number.isFinite(x)) return 1.0;
  return Math.min(1.0, Math.max(0.2, x));
}

// Download the Electron shell artifact (win portable exe / mac app zip). The
// same two roads as the product downloader: version/latest GitHub URL first,
// then the release API asset endpoint (a different host when github.com is
// blocked), with every failure reported together rather than masked.
async function downloadShellAsset(asset, version, dest, onProgress) {
  const failures = [];
  for (const url of selfupdate.shellDownloadUrls(asset, version)) {
    try {
      await downloadTo(url, dest, onProgress, { fetch: globalThis.fetch });
      return;
    } catch (err) {
      failures.push((err && err.message) || String(err));
      try { fs.rmSync(dest, { force: true }); } catch { /* next road */ }
    }
  }
  try {
    const list = await globalThis.fetch(
      'https://api.github.com/repos/AiDog-im/AiDog/releases/latest',
      { headers: { Accept: 'application/vnd.github+json' } }
    );
    if (!list.ok) throw new Error(`HTTP ${list.status}`);
    const data = await list.json();
    const hit = (data.assets || []).find((a) => a.name === asset);
    if (!hit || !hit.url) throw new Error(`${asset} is not in the latest release`);
    await downloadTo(hit.url, dest, onProgress, {
      fetch: globalThis.fetch,
      headers: { Accept: 'application/octet-stream' },
    });
    return;
  } catch (err) {
    failures.push(`api: ${(err && err.message) || String(err)}`);
  }
  throw new Error(failures.join(' | '));
}

function setupIpc() {
  // The shell's own version (used by the window footer and the shell-update
  // check). The product folder version comes from the local console.
  ipcMain.handle('shell:get-version', () => ({
    version: app.getVersion(),
    portable: !!portableFile(),
  }));
  // Opacity -- per window (main window and HUD each have their own).
  ipcMain.handle('shell:get-opacity', (event) => {
    const win = windowOf(event);
    if (!win) return 1.0;
    return typeof win._aidogOpacity === 'number' ? win._aidogOpacity : 1.0;
  });
  ipcMain.handle('shell:set-opacity', (event, value) => {
    const win = windowOf(event);
    const x = clampOpacity(value);
    if (win) {
      win._aidogOpacity = x;
      try {
        win.setOpacity(x);
      } catch (err) {
        log(`setOpacity unsupported here: ${err.message}`);
      }
      send(win, 'shell:opacity-changed', x);
    }
    return x;
  });

  // Always on top -- for the MAIN window preload it controls the main window,
  // for the HUD preload it controls the HUD window.
  ipcMain.handle('shell:get-always-on-top', (event) => {
    const win = windowOf(event);
    return isAlive(win) ? !!win.isAlwaysOnTop() : false;
  });
  ipcMain.handle('shell:set-always-on-top', (event, flag) => {
    const win = windowOf(event);
    const on = !!flag;
    if (isAlive(win)) win.setAlwaysOnTop(on);
    syncTrayChecks();
    send(win, 'shell:always-on-top-changed', on);
    return on;
  });

  // Click-through -- ALWAYS targets the HUD window (the main console window
  // stays fully interactive no matter who asks).
  ipcMain.handle('shell:get-click-through', () => state.clickThrough);
  ipcMain.handle('shell:set-click-through', (_event, flag) => {
    state.clickThrough = !!flag;
    if (isAlive(state.hudWin)) {
      try {
        if (state.clickThrough) {
          state.hudWin.setIgnoreMouseEvents(true, { forward: true });
        } else {
          state.hudWin.setIgnoreMouseEvents(false);
        }
      } catch (err) {
        log(`setIgnoreMouseEvents failed: ${err.message}`);
      }
    }
    send(state.mainWin, 'shell:click-through-changed', state.clickThrough);
    send(state.hudWin, 'shell:click-through-changed', state.clickThrough);
    return state.clickThrough;
  });

  // v0.5.214: console health for the update preflight test. The page asks
  // whether the attached console answers before it offers an update; the
  // answer is a shape only (status/version), never a credential.
  ipcMain.handle('shell:console-health', async () => {
    const base = state.base;
    if (!base) return { ok: false, error: 'no console' };
    try {
      const res = await globalThis.fetch(base + '/api/health',
        { signal: AbortSignal.timeout(3000) });
      if (!res.ok) return { ok: false, status: res.status };
      const doc = await res.json().catch(() => ({}));
      return { ok: doc && doc.status === 'ok', status: res.status,
               version: String((doc && doc.version) || '') };
    } catch (err) {
      return { ok: false, error: String((err && err.message) || err).slice(0, 80) };
    }
  });

  // openConsole -- show + focus the main window (create it if missing).
  ipcMain.handle('shell:open-console', () => {
    openConsole();
    return true;
  });
  ipcMain.handle('shell:open-camera', () => openCameraWindow());
  ipcMain.on('startup:continue', (event) => {
    try {
      if (!isAlive(state.mainWin) || !state.base) return;
      if (event.sender !== state.mainWin.webContents) return;
      const cur = String(state.mainWin.webContents.getURL() || '');
      if (!cur.startsWith(state.base + '/app/startup.html')) return;
      state.mainWin.loadURL(state.base + '/').catch((err) => log(err.message));
    } catch { /* ignore */ }
  });
  ipcMain.handle('shell:takeover-state', (_event, payload) => {
    applyTakeoverState(payload);
    return { ok: true };
  });
  ipcMain.on('takeover:control', (_event, action) => {
    if (isAlive(state.mainWin)) {
      try { state.mainWin.webContents.send('shell:takeover-control', String(action || '')); } catch { /* ignore */ }
    }
  });
  ipcMain.on('camera:qr', (_event, value) => {
    const data = String(value == null ? '' : value).slice(0, 8192);
    if (isAlive(state.mainWin)) {
      try { state.mainWin.webContents.send('shell:camera-qr', data); } catch { /* ignore */ }
    }
  });

  // Window chrome -- every one of these acts on the window that owns the
  // calling preload, never on a different one (the HUD cannot close the
  // console and the console cannot fold itself into the HUD by accident).
  ipcMain.handle('shell:hide-window', (event) => {
    const win = windowOf(event);
    if (!isAlive(win)) return false;
    win.hide();
    return true;
  });
  ipcMain.handle('shell:minimize', (event) => {
    const win = windowOf(event);
    if (!isAlive(win)) return false;
    win.minimize();
    return true;
  });
  ipcMain.handle('shell:toggle-maximize', (event) => {
    const win = windowOf(event);
    if (!isAlive(win)) return false;
    if (win.isMaximized()) win.unmaximize();
    else win.maximize();
    return win.isMaximized();
  });

  // Fold: the console hides and the HUD becomes the whole window. Expand is
  // the exact inverse -- the HUD keeps running (click-through state survives)
  // so folding back and forth never loses the operator's setting.
  ipcMain.handle('shell:collapse-to-hud', () => {
    if (!isAlive(state.mainWin)) return false;
    if (!isAlive(state.hudWin)) createHudWindow(`${state.base}/app/hud.html`);
    else state.hudWin.show();
    state.mainWin.hide();
    return true;
  });
  ipcMain.handle('shell:expand-from-hud', () => {
    openConsole();
    return true;
  });
  ipcMain.handle('shell:hud-note', (_event, payload) => {
    send(state.hudWin, 'shell:hud-note', payload || null);
    return true;
  });

  // Car HUB-29: the HUD's right-click menu (display modes, auto-hide, open the
  // console, hide the bar). The page resolves every word from its locale pack
  // and sends the current mode/flag; the shell renders the native menu (it can
  // extend beyond the 44px HUD window) and sends the pick back as a command.
  ipcMain.handle('shell:hud-menu', (event, payload) => {
    const win = state.hudWin;
    if (!isAlive(win)) return false;
    const copy = hudMenuCopy(payload);
    const cur = hudMenuState(payload);
    const pick = (command) => () => send(win, 'shell:hud-command', command);
    const items = [
      { label: copy.title, enabled: false },
      { type: 'separator' },
      { label: copy.modeOpen, type: 'radio', checked: cur.mode === 'open', click: pick('mode:open') },
      { label: copy.modeRest, type: 'radio', checked: cur.mode === 'rest', click: pick('mode:rest') },
      { label: copy.modeDot, type: 'radio', checked: cur.mode === 'dot', click: pick('mode:dot') },
      { type: 'separator' },
      { label: copy.dockTop, type: 'checkbox', checked: cur.dockTop, click: pick('anchor:toggle') },
      { label: copy.autoHideLabel, type: 'checkbox', checked: cur.autoHide, click: pick('autoHide:toggle') },
      { type: 'separator' },
      { label: copy.openConsole, click: pick('open-console') },
      { label: copy.hideHud, click: pick('hide-hud') },
    ];
    try {
      Menu.buildFromTemplate(items).popup({ window: BrowserWindow.fromWebContents(event.sender) || win });
      return true;
    } catch (err) {
      log(`hud menu failed: ${err.message}`);
      return false;
    }
  });

  // SSOT Phase A (E-UX-5): when the dog operates this computer, show the
  // compact bar at top center and hide the main window; restore it on exit.
  ipcMain.handle('shell:assist-enter', () => {
    if (!isAlive(state.mainWin)) return false;
    if (state.assistCompact !== 'auto') return false;
    if (state.assistMode) return true;
    state.assistMode = true;
    state.assistFromMain = !!(state.mainWin.isVisible && state.mainWin.isVisible());
    state.assistPrevAnchor = state.hudAnchor === 'top' ? 'top' : 'bottom';
    const tk = state.takeoverState || {};
    const takeoverActive = !!(tk.working === true || tk.active === true || tk.status === 'running' || tk.status === 'paused');
    if (takeoverActive) {
      // Takeover already has its own top control bar; do not stack the HUD badge.
      state.assistHudShown = false;
      if (state.assistFromMain) { try { state.mainWin.hide(); } catch { /* ignore */ } }
      return true;
    }
    state.assistHudShown = true;
    let mainBounds = null;
    try { mainBounds = state.mainWin.getBounds(); } catch { /* ignore */ }
    if (!isAlive(state.hudWin)) createHudWindow(`${state.base}/app/hud.html`);
    const hud = state.hudWin;
    if (!isAlive(hud)) return false;
    try {
      const disp = mainBounds ? screen.getDisplayMatching(mainBounds) : screen.getPrimaryDisplay();
      const frame = hudFrame((disp && disp.workArea) || screen.getPrimaryDisplay().workArea,
                             REST_NEED, 'top');
      state.hudAnchor = 'top';
      state.hudNeed = '';
      hud.setBounds(frame);
    } catch (err) { log('assist place failed: ' + err.message); }
    try { hud.show(); } catch { /* ignore */ }
    const tell = () => {
      send(hud, 'shell:hud-command', 'anchor:top');
      send(hud, 'shell:hud-command', 'assist:on');
    };
    try {
      if (hud.webContents.isLoading()) hud.webContents.once('did-finish-load', () => setTimeout(tell, 120));
      else tell();
    } catch { /* ignore */ }
    if (state.assistFromMain) {
      try { state.mainWin.hide(); } catch { /* ignore */ }
    }
    return true;
  });
  ipcMain.handle('shell:assist-exit', () => {
    if (!state.assistMode) return false;
    const fromMain = state.assistFromMain;
    const prev = state.assistPrevAnchor === 'top' ? 'top' : 'bottom';
    state.assistMode = false;
    state.assistFromMain = false;
    state.assistHudShown = false;
    const hud = state.hudWin;
    if (isAlive(hud)) {
      send(hud, 'shell:hud-command', prev === 'top' ? 'anchor:top' : 'anchor:bottom');
      send(hud, 'shell:hud-command', 'assist:off');
      if (fromMain) { try { hud.hide(); } catch { /* ignore */ } }
    }
    state.hudAnchor = prev;
    state.hudNeed = '';
    if (fromMain) openConsole();
    return true;
  });

  // Car HUB-18: the page reports the size it actually needs and the shell moves
  // the frame. Car HUB-21 widened that to BOTH axes (the resting bar is shorter
  // than the open one) and made the page the single authority: the shell clamps
  // the answer to the display, it never re-derives a height from the bar's
  // nominal size plus a guess about padding -- that guess is what cut the bar's
  // rounded top corners off by ten pixels.
  ipcMain.handle('shell:hud-resize', (_event, need) => {
    const win = state.hudWin;
    if (!isAlive(win)) return null;
    const want = {
      width: Math.round(Number(need && need.width) || REST_NEED.width),
      height: Math.round(Number(need && need.height) || REST_NEED.height),
    };
    const anchor = need && need.anchor === 'top' ? 'top' : 'bottom';
    const key = want.width + 'x' + want.height + '@' + anchor;
    if (key === state.hudNeed) return win.getBounds();
    state.hudAnchor = anchor;
    const frame = hudApplyFrame(win, want, anchor);
    state.hudNeed = key;
    // Car HUB-22: the bar slides instead of jumping. A widget that loses 208px
    // in one frame reads as a glitch; the same widget moving over ~170ms reads
    // as something being put away. The arithmetic lives in hudframe.js (pure,
    // tested); this only applies frames and cancels the previous tween so two
    // clicks in quick succession cannot fight over the window.
    tweenHud(win, frame, anchor);
    return frame;
  });

  // Car HUB-7: the desktop is a client, so "no install" is a state the window
  // must be able to talk its way out of -- pick the folder, remember it, retry
  // the whole boot. Nothing here installs anything.
  ipcMain.handle('shell:choose-install', async () => {
    const picked = await pickInstallFolder();
    if (!picked) return { ok: false, reason: 'cancelled' };
    const userData = app.getPath('userData');
    const prev = otherDataDir(picked, userData);
    if (prev && !(await confirmSwitchDir(prev, picked))) {
      return { ok: false, reason: 'cancelled' };
    }
    rememberInstall(userData, picked);
    await boot();
    return { ok: true, dir: picked };
  });
  // Car HUB-28: the page owns the words, so it hands the tray its labels and
  // the shell repaints the menu. Nothing is stored on disk: the page re-sends
  // this on every locale load, which is also how a language switch reaches the
  // tray without a restart.
  ipcMain.handle('shell:tray-lang', (_event, payload) => {
    state.trayCopy = trayCopy(payload);
    buildTrayMenu();
    return true;
  });
  ipcMain.handle('shell:open-download', async () => {
    const url = 'https://aidog.im/download';
    try {
      await shell.openExternal(url);
      return { ok: true, url };
    } catch (err) {
      return { ok: false, error: err.message };
    }
  });
  ipcMain.handle('shell:retry-boot', async () => {
    await boot();
    return { ok: isAlive(state.mainWin) && !state.setupOpen };
  });
  ipcMain.handle('shell:quit', async () => {
    quitApp();
    return { ok: true };
  });

  // Car HUB-12: the window installs the product itself.
  //
  // HUB-7's rule stands -- the desktop carries no console and copies none; the
  // install this produces is the ordinary portable folder, fetched once into
  // `~/AiDog` (the place discovery already looks first) and then followed like
  // any other install. Progress is streamed to the install screen so a 20 MB
  // download is not a silent button, and a refusal (the folder already has
  // files) is reported as a refusal rather than retried into someone's home.
  ipcMain.handle('shell:install-product', async (event) => {
    const win = windowOf(event);
    const target = installPlan({
      platform: process.platform,
      arch: process.arch,
      env: process.env,
    });
    // 20 MB arrives in 16 KiB chunks: ~1200 repaints is not smoothness, it is
    // noise. Bytes are coalesced to one message per 100 ms (newest wins, so
    // the bar never runs backwards); every stage change is an answer and goes
    // out immediately. Car HUB-15.
    const progress = coalesce((payload) => send(win, 'shell:install-progress', payload), 100);
    const onStage = (payload) => {
      if (payload && payload.stage === 'download-bytes') progress(payload);
      else progress.flush(payload);
    };
    if (isInstall(target.dir, fs)) {
      rememberInstall(app.getPath('userData'), target.dir);
      setTimeout(() => { boot().catch((err) => log(`install boot failed: ${err.message}`)); }, 120);
      return { ok: true, dir: target.dir, reused: true };
    }
    const result = await installProduct({ plan: target, onStage });
    if (!result.ok) return result;
    rememberInstall(app.getPath('userData'), result.dir);
    // Let the answer reach the install screen before it is replaced by the app.
    setTimeout(() => {
      boot().catch((err) => log(`install boot failed: ${err.message}`));
    }, 120);
    return result;
  });

  // Car HUB-7: a reply that lands while the window is docked or unfocused is
  // exactly the thing a companion exists to say. One notification per reply,
  // the answer's first line only (never a tool argument), and clicking it
  // brings the window back. Nothing is sent when the window already has focus
  // -- a notification for something the person is reading is noise.
  ipcMain.handle('shell:notify', (_event, payload) => {
    const body = String((payload && payload.body) || '').trim();
    if (!body) return { ok: false, reason: 'empty' };
    const focused = isAlive(state.mainWin) && state.mainWin.isFocused();
    if (focused) return { ok: false, reason: 'focused' };
    if (state.notificationsOff) return { ok: false, reason: 'off' };
    try {
      if (!Notification.isSupported()) return { ok: false, reason: 'unsupported' };
      const note = new Notification({
        title: String((payload && payload.title) || "I'm AiDog"),
        body: body.slice(0, 240),
        silent: false,
      });
      note.on('click', () => openConsole());
      note.show();
      return { ok: true };
    } catch (err) {
      log(`notification failed: ${err.message}`);
      return { ok: false, error: err.message };
    }
  });

  // Self-update the Electron shell itself (win portable exe / mac app).
  // The renderer has already updated the product folder; this replaces the
  // shell after THIS process exits through a detached helper that relaunches
  // the new app. Progress streams over shell:update-progress.
  ipcMain.handle('shell:self-update', async (event, payload) => {
    if (state.shellUpdating) return { ok: false, error: 'busy' };
    const want = String((payload && payload.version) || '').trim();
    if (!/^\d+\.\d+\.\d+$/.test(want)) {
      return { ok: false, error: 'bad version' };
    }
    if (!selfupdate.needsShellUpdate(app.getVersion(), want)) {
      return { ok: false, skipped: true, reason: 'current' };
    }
    const asset = selfupdate.shellAsset(process.platform, process.arch, want);
    if (!asset) return { ok: false, skipped: true, reason: 'unsupported' };
    const win = windowOf(event) || state.mainWin;
    const progress = coalesce((p) => send(win, 'shell:update-progress', p), 120);
    state.shellUpdating = true;
    let tmp = '';
    try {
      tmp = await fs.promises.mkdtemp(path.join(os.tmpdir(), 'aidog-shell-update-'));
      const file = path.join(tmp, process.platform === 'win32' ? 'AiDog Desktop.exe' : asset);
      progress({ phase: 'shell-download', bytes: 0, total: null, percent: 0 });
      await downloadShellAsset(asset, want, file,
        (got, total) => progress({
          phase: 'shell-download', bytes: got, total: total || null,
          percent: total > 0 ? Math.min(100, Math.round(got * 100 / total)) : null,
        }));
      progress({ phase: 'shell-install' });
      if (process.platform === 'darwin') {
        const extract = path.join(tmp, 'extracted');
        await fs.promises.mkdir(extract, { recursive: true });
        const un = spawnSync('ditto', ['-x', '-k', file, extract],
          { timeout: 180000, stdio: 'ignore' });
        if (un.status !== 0) throw new Error('could not unpack the new app');
        const entries = await fs.promises.readdir(extract, { withFileTypes: true });
        const appEntry = entries.find((e) => e.isDirectory() && e.name.endsWith('.app'));
        if (!appEntry) throw new Error('the update has no .app bundle');
        const newApp = path.join(extract, appEntry.name);
        const target = selfupdate.bundlePathFromExec(process.execPath);
        const script = path.join(tmp, 'swap.sh');
        await fs.promises.writeFile(script, selfupdate.macHelperScript({
          pid: process.pid, target, newApp,
        }), { mode: 0o700 });
        const child = spawn('/bin/sh', [script], {
          detached: true, stdio: 'ignore', cwd: tmp,
        });
        child.unref();
      } else if (process.platform === 'win32') {
        const target = selfUpdateTarget();
        const rpaths = residentPaths();
        const versionFile = rpaths && rpaths.version ? rpaths.version : '';
        const script = path.join(tmp, 'swap.ps1');
        await fs.promises.writeFile(script, selfupdate.winHelperScript({
          pid: process.pid, target, newExe: file,
          versionFile, version: want,
        }), 'utf8');
        const sysRoot = process.env.SystemRoot || process.env.WINDIR || 'C:\\Windows';
        const psAbs = path.join(sysRoot, 'System32', 'WindowsPowerShell', 'v1.0', 'powershell.exe');
        const psExe = fs.existsSync(psAbs) ? psAbs : 'powershell.exe';
        // Spawn through `cmd /c start`: a direct detached PowerShell child
        // was observed dying before its first line when Electron exited.
        const child = spawn('cmd.exe',
          ['/c', 'start', '', '/min', psExe, '-NoProfile',
           '-ExecutionPolicy', 'Bypass', '-WindowStyle', 'Hidden', '-File', script],
          { detached: true, stdio: 'ignore', cwd: tmp, windowsHide: true });
        let spawned;
        try {
          spawned = await new Promise((resolve) => {
            let settled = false;
            const done = (ok, why) => {
              if (settled) return;
              settled = true;
              if (!ok) log(`update helper spawn failed: ${why || 'unknown'}`);
              resolve(ok);
            };
            child.once('spawn', () => done(true));
            child.once('error', (err) => done(false, err.message));
            setTimeout(() => done(!!child.pid, 'spawn timeout'), 2000);
          });
        } catch (err) {
          spawned = false;
          log(`update helper exception: ${err.message}`);
        }
        if (!spawned) {
          state.shellUpdating = false;
          try { fs.rmSync(tmp, { recursive: true, force: true }); } catch { /* best effort */ }
          const why = 'update helper could not start';
          progress({ phase: 'shell-error', error: why });
          return { ok: false, error: why };
        }
        try { child.unref(); } catch { /* already unref */ }
      } else {
        state.shellUpdating = false;
        return { ok: false, skipped: true, reason: 'unsupported' };
      }
      progress({ phase: 'shell-restart' });
      setTimeout(() => { state.quitting = true; app.quit(); }, 900);
      return { ok: true, restarting: true };
    } catch (err) {
      state.shellUpdating = false;
      if (tmp) {
        try { fs.rmSync(tmp, { recursive: true, force: true }); } catch { /* best effort */ }
      }
      const detail = String((err && err.message) || err).slice(0, 160);
      progress({ phase: 'shell-error', error: detail });
      return { ok: false, error: detail };
    }
  });

  // Auto-start switch (login item) for the settings surface; the tray menu
  // has carried the same OS control since HUB-25.
  ipcMain.handle('shell:get-auto-start', () => ({
    ok: true,
    supported: process.platform === 'darwin' || process.platform === 'win32',
    on: autoStartOn(),
  }));
  ipcMain.handle('shell:set-auto-start', (_event, flag) => {
    if (process.platform !== 'darwin' && process.platform !== 'win32') {
      return { ok: false, supported: false, on: false };
    }
    const on = setAutoStart(!!flag);
    buildTrayMenu();
    return { ok: true, supported: true, on };
  });

  // One screenshot of the desktop window, written beside the app's temp
  // state. The path is returned so the operator can paste it into a turn;
  // nothing is uploaded and no credential is touched.
  ipcMain.handle('shell:capture-window', async (event) => {
    const win = windowOf(event);
    if (!isAlive(win)) return { ok: false, error: 'no window' };
    try {
      const image = await win.webContents.capturePage();
      const dir = path.join(app.getPath('temp'), 'aidog-desktop');
      await fs.promises.mkdir(dir, { recursive: true });
      const stamp = new Date().toISOString().replace(/[:.]/g, '-').slice(0, 19);
      const file = path.join(dir, `shot-${stamp}.png`);
      await fs.promises.writeFile(file, image.toPNG());
      return { ok: true, path: file };
    } catch (err) {
      log(`capture failed: ${err.message}`);
      return { ok: false, error: err.message };
    }
  });
}

function openConsole() {
  if (!isAlive(state.mainWin)) {
    createMainWindow();
  }
  const win = state.mainWin;
  if (win.isMinimized()) win.restore();
  win.show();
  win.focus();
}

// ---------------------------------------------------------------------------
// Windows
// ---------------------------------------------------------------------------

function commonWebPrefs() {
  return {
    preload: path.join(__dirname, 'preload.js'),
    contextIsolation: true,
    nodeIntegration: false,
  };
}

// Attach the load-tracking listeners BEFORE load starts so a fast
// did-finish-load cannot be missed.
function trackLoad(win, which) {
  const promise = new Promise((resolve, reject) => {
    const timer = setTimeout(() => {
      cleanup();
      reject(new Error(`${which} window load timeout`));
    }, SELFTEST_LOAD_MS);
    const onDone = () => {
      cleanup();
      resolve();
    };
    const onFail = (_event, code, desc, _url, isMainFrame) => {
      if (isMainFrame === false) return; // subframe failures are not ours
      cleanup();
      reject(new Error(`${which} window did-fail-load ${code} ${desc}`));
    };
    const cleanup = () => {
      clearTimeout(timer);
      win.webContents.removeListener('did-finish-load', onDone);
      win.webContents.removeListener('did-fail-load', onFail);
    };
    win.webContents.on('did-finish-load', onDone);
    win.webContents.on('did-fail-load', onFail);
  });
  if (which === 'main') state.mainLoad = promise;
  else state.hudLoad = promise;
  return promise;
}

function protectFromCapture(win) {
  // AiDog's own windows must never appear inside a desktop screenshot the
  // dog takes of the screen (it would see itself and could click itself).
  // Electron maps this to NSWindowSharingNone on macOS. Windows is excluded
  // only during the capture itself by the Python screenshot helper: asking
  // DWM for permanent WDA_EXCLUDEFROMCAPTURE on every window rendered some
  // Windows GPU stacks / remote sessions solid white (report 2026-12-28,
  // v0.5.233), so the shell no longer opts Windows into that window state.
  if (process.platform !== 'darwin') return;
  try { win.setContentProtection(true); } catch (err) { log('content protection unavailable'); }
}

async function checkConsoleUpdate() {
  if (!state.base || state.shellUpdating) return null;
  try {
    const res = await fetch(`${state.base}/api/version?fresh=1`, { cache: 'no-store' });
    if (!res.ok) return null;
    const d = await res.json();
    if (!d || typeof d !== 'object') return null;
    const shellOld = !!(d.latest && selfupdate.needsShellUpdate(app.getVersion(), d.latest));
    if (d.update_available === true || d.restart_required === true || shellOld) {
      send(state.mainWin, 'shell:update-available', d);
    }
    return d;
  } catch (err) {
    log(`update probe failed: ${err.message}`);
    return null;
  }
}

async function healStaleConsole() {
  if (!state.repo || !state.base) return;
  let expected = '';
  try { expected = folderVersion(state.repo, fs) || ''; } catch (e) { expected = ''; }
  if (!expected) return;
  try {
    const hres = await fetch(`${state.base}/api/health`, { cache: 'no-store' });
    const h = hres.ok ? await hres.json() : {};
    if (h && String(h.version || '') === expected) return;
    log(`console version ${h && h.version ? h.version : '?'} != folder ${expected}; refreshing stale console`);
    let token = '';
    try { token = (require('./secretstore').inspectWebToken(state.repo, process.env) || {}).token || ''; } catch (e) { token = ''; }
    let restartAsked = false;
    if (token) {
      try {
        const rr = await fetch(`${state.base}/api/service/restart`, {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'Authorization': 'Bearer ' + token },
          body: JSON.stringify({ target: 'console' }),
        });
        restartAsked = !!(rr && rr.ok);
      } catch (e) { /* console may die before answering */ }
    }
    if (!restartAsked) return;
    const deadline = Date.now() + 12000;
    while (Date.now() < deadline) {
      await new Promise((r) => setTimeout(r, 700));
      try {
        const r = await fetch(`${state.base}/api/health`, { cache: 'no-store' });
        if (r.ok) {
          const d = await r.json();
          if (String(d && d.version || '') === expected) return;
        }
      } catch (e) { /* restarting */ }
    }
  } catch (err) {
    log(`stale console check failed: ${err.message}`);
  }
}

function createMainWindow(url) {
  const win = new BrowserWindow({
    width: 1280,
    height: 860,
    show: false,
    backgroundColor: '#fcfcfa',
    // Car HUB-11: ONE frame per window, and it is the platform's own.
    //
    // The main window used to keep the OS frame (so macOS drew its title bar)
    // and the page also drew a 38px title row with three painted dots — two
    // bars on macOS, and a set of macOS-coloured dots inside a Windows frame.
    // Now the page's title row IS the frame: on darwin the native traffic
    // lights float inside it (`hiddenInset` + an explicit position that
    // centres them in the 38px row) and the page reserves their space; on
    // every other platform the window is frameless and the page draws that
    // platform's own controls. The page reads the platform from the preload
    // bridge, so CSS decides the look — no per-layout branching.
    // (Which platforms this chooses between is explained in chrome.js.)
    ...chromeOptions(process.platform),
    ...(appIcon() ? { icon: appIcon() } : {}),
    webPreferences: { ...commonWebPrefs(), backgroundThrottling: false },
  });
  win._aidogOpacity = 1.0;
  attachRendererDiagnostics(win, 'main');
  protectFromCapture(win);
  win.on('close', (event) => {
    // The setup screen has no app behind it: closing it must quit, not
    // disappear into a tray icon a beginner will never find.
    if (!state.quitting) {
      if (state.setupOpen) {
        event.preventDefault();
        quitApp();
        return;
      }
      const cp = traychoice.choicePath(app.getPath('userData'));
      let mode = traychoice.readChoice(fs, cp);
      if (!mode) {
        try {
          const pick = dialog.showMessageBoxSync(win, {
            type: 'question',
            title: 'Close AiDog',
            message: 'Keep AiDog running in the tray, or quit?',
            detail: 'In the tray AiDog keeps listening for you and the HUD keeps working. You can quit any time from its tray menu.',
            buttons: ['Keep in tray', 'Quit'],
            defaultId: 0,
            cancelId: 0,
            noLink: true,
          });
          mode = pick === 1 ? 'quit' : 'tray';
        } catch { mode = 'tray'; }
        traychoice.writeChoice(fs, cp, mode);
      }
      const act = traychoice.closeAction({ remembered: mode, setupOpen: state.setupOpen, quitting: state.quitting });
      if (act === 'quit') {
        event.preventDefault();
        quitApp();
        return;
      }
      // Closing the main window hides it to the tray instead of quitting.
      event.preventDefault();
      win.hide();
      tellStillRunning();
    }
  });
  const icon = appIcon();
  if (icon) {
    try { win.setIcon(icon); } catch { /* older Electron */ }
  }
  applyTaskbarIdentity(win);
  if (url) trackLoad(win, 'main').catch((err) => log(err.message));
  state.mainWin = win;
  return win;
}

// Car HUB-18: the HUD's geometry, in one function, so the bar and the note
// cannot disagree about it. `stacked` is the height the page actually needs
// (bar + note), which the page reports after it paints.
function hudDisplayPrefPath() {
  try { return path.join(app.getPath('userData'), 'hud-display.json'); }
  catch { return ''; }
}

function readHudDisplayId() {
  try {
    const doc = JSON.parse(fs.readFileSync(hudDisplayPrefPath(), 'utf8'));
    return doc && typeof doc.id === 'number' ? doc.id : null;
  } catch { return null; }
}

function writeHudDisplayId(id) {
  try {
    if (typeof id !== 'number') return;
    const file = hudDisplayPrefPath();
    if (!file) return;
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify({ id }));
  } catch { /* display preference is best-effort */ }
}

function hudPreferredArea() {
  const saved = readHudDisplayId();
  if (saved !== null) {
    try {
      const hit = screen.getAllDisplays().find((d) => d && d.id === saved);
      if (hit && hit.workArea) return hit.workArea;
    } catch { /* fall through to the primary display */ }
  }
  try { return screen.getPrimaryDisplay().workArea; }
  catch { return null; }
}

function hudDisplayFor(win) {
  try {
    if (win && win.getBounds) {
      const b = win.getBounds();
      const d = screen.getDisplayMatching(b);
      if (d && d.workArea) return d.workArea;
    }
  } catch (err) {
    /* a closed display: fall through to the primary one */
  }
  return screen.getPrimaryDisplay().workArea;
}

function hudApplyFrame(win, need, anchor) {
  return hudFrame(hudDisplayFor(win), need || REST_NEED, anchor || state.hudAnchor);
}

/* Car HUB-22: apply a frame over time, anchored to the target's corner.
   `hudTween` owns the shape of the motion; this owns the clock. One timer per
   window, always cancelled before a new one starts -- a note arriving mid-fold
   must not leave two loops writing bounds in different directions. A hidden or
   destroyed window is left alone, and a bounds write that fails (a display
   that went away) stops the tween instead of throwing inside a timer. */
/** Does this machine ask for less motion? Only macOS/Windows answer; every
 *  other platform (and every failure) says no, which is the shipped motion. */
function prefersReducedMotion() {
  try {
    if (process.platform !== 'darwin' && process.platform !== 'win32') return false;
    const s = systemPreferences.getAnimationSettings();
    return !!(s && s.prefersReducedMotion === true);
  } catch {
    return false;
  }
}

function tweenHud(win, frame, anchor) {
  // `bad` also forgets the size we asked for: the dedupe key must not claim a
  // frame the window refused, or the next report would return early and leave
  // the bar at the wrong size for good.
  const halt = (bad) => {
    clearInterval(win._hudTween);
    win._hudTween = null;
    if (bad) state.hudNeed = '';
  };
  if (win._hudTween) halt(false);
  if (!isAlive(win)) return;
  const from = win.getBounds();
  const anchorChanged = win._hudAnchor && win._hudAnchor !== anchor;
  if (anchorChanged) {
    // Changing which edge the bar docks to is a teleport, not a stretch across
    // the desktop: put the window straight at the new edge.
    win._hudAnchor = anchor;
    try { win.setBounds(frame); } catch (err) { log('hud anchor failed: ' + err.message); }
    return;
  }
  win._hudAnchor = anchor;
  const same = from.width === frame.width && from.height === frame.height
    && from.x === frame.x && from.y === frame.y;
  if (same) return;
  const apply = (box) => {
    try {
      win.setBounds(box);
      return true;
    } catch (err) {
      log('hud resize failed: ' + err.message);
      return false;
    }
  };
  // A hidden window has no motion to show; give it the answer at once.
  if (typeof win.isVisible === 'function' && !win.isVisible()) {
    apply(frame);
    return;
  }
  // Car HUB-26: the person's own accessibility setting decides the duration.
  // A zero duration is not a special case anywhere below -- the first frame IS
  // the target, and the interval is never started.
  const ms = tweenMs(prefersReducedMotion(), TWEEN_MS);
  const started = Date.now();
  const step = () => {
    if (!isAlive(win)) { halt(false); return; }
    const elapsed = Date.now() - started;
    if (!apply(hudTween(from, frame, ms, elapsed, anchor))) { halt(true); return; }
    if (elapsed >= ms) halt(false);
  };
  if (ms === 0) {
    step();
    return;
  }
  step();                       // the first frame now, not 16ms from now
  win._hudTween = setInterval(step, 16);
}

function createHudWindow(url) {
  // Car HUB-18: one place decides where this window sits (hudframe.js), because
  // the previous answer came from a 1280x860 design canvas and put the bar 26px
  // outside itself. `hudApplyFrame` is reused when a note arrives.
  const frame = hudFrame(hudPreferredArea(), REST_NEED, state.hudAnchor);
  const win = new BrowserWindow({
    width: frame.width,
    height: frame.height,
    frame: false,
    transparent: true,
    // Explicit fully-transparent background: without it Windows paints the
    // window rect (default #FFF) behind the rounded pill, leaving square
    // corner remnants, and macOS `vibrancy` paints a square vibrant panel
    // behind the rounded corners. The page draws the pill surface itself.
    backgroundColor: '#00000000',
    // No native window shadow: with a window the size of the pill, any OS
    // shadow paints a square block behind the rounded corners.
    hasShadow: false,
    resizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    show: false,
    alwaysOnTop: true,
    ...(appIcon() ? { icon: appIcon() } : {}),
    webPreferences: commonWebPrefs(),
  });
  win._aidogOpacity = 1.0;
  attachRendererDiagnostics(win, 'hud');
  protectFromCapture(win);
  win.setAlwaysOnTop(true);
  // Default position: bottom-right of the primary display work area. Car
  // HUB-7 (owner ruling): the companion lives in that corner, where Windows
  // users keep trays and docks, and stays above other windows.
  win.setBounds(frame);
  // The corner is wherever the person last left it: after the first frame the
  // display under the bar decides, not "the primary one".
  win.on('moved', () => {
    const b = win.getBounds();
    state.hudCorner = b;
    try {
      const d = screen.getDisplayMatching(b);
      if (d && typeof d.id === 'number') writeHudDisplayId(d.id);
    } catch { /* ignore */ }
  });
  win.on('close', (event) => {
    if (!state.quitting) {
      event.preventDefault();
      win.hide();
    }
  });
  trackLoad(win, 'hud').catch((err) => log(err.message));
  state.hudWin = win;
  if (url) {
    let target = url;
    if (state.assistMode && !/[?&]assist=1\b/.test(target)) {
      target += (target.includes('?') ? '&' : '?') + 'assist=1';
    }
    win.loadURL(target);
  }
  return win;
}

// ---------------------------------------------------------------------------
// Camera window (SSOT Phase B E-VIS-1): on-demand local preview / stills
// ---------------------------------------------------------------------------
function openCameraWindow() {
  if (!state.base) return false;
  if (isAlive(state.cameraWin)) {
    try { state.cameraWin.show(); state.cameraWin.focus(); } catch { /* ignore */ }
    return true;
  }
  const win = new BrowserWindow({
    width: 900,
    height: 740,
    minWidth: 420,
    minHeight: 480,
    show: false,
    backgroundColor: '#fcfcfa',
    title: 'AiDog Camera',
    autoHideMenuBar: true,
    webPreferences: commonWebPrefs(),
  });
  attachRendererDiagnostics(win, 'camera');
  win.on('close', (event) => {
    if (!state.quitting) {
      event.preventDefault();
      win.hide();
    }
  });
  win.on('closed', () => { state.cameraWin = null; });
  win.once('ready-to-show', () => { try { win.show(); } catch { /* ignore */ } });
  state.cameraWin = win;
  win.loadURL(`${state.base}/app/camera.html`).catch((err) => log(err.message));
  return true;
}

// ---------------------------------------------------------------------------
// ---------------------------------------------------------------------------
// Takeover overlay (SSOT Phase C E-SKY-3): golden edge glow + top bar
// ---------------------------------------------------------------------------
function hideTakeoverWindows() {
  for (const key of ['takeoverGlow', 'takeoverBar']) {
    const win = state[key];
    if (isAlive(win)) { try { win.hide(); } catch { /* ignore */ } }
  }
}

function ensureTakeoverWindows() {
  if (!state.base) return;
  const { screen } = require('electron');
  const disp = screen.getPrimaryDisplay();
  const b = disp.bounds;
  const gb = guideBounds();
  if (!isAlive(state.takeoverGlow)) {
    const glow = new BrowserWindow({
      x: gb.x, y: gb.y, width: gb.width, height: gb.height,
      frame: false, transparent: true, backgroundColor: '#00000000',
      alwaysOnTop: true, skipTaskbar: true, focusable: false,
      resizable: false, hasShadow: false, show: false, enableLargerThanScreen: true,
      webPreferences: commonWebPrefs(),
    });
    try { glow.setIgnoreMouseEvents(true, { forward: true }); } catch { /* ignore */ }
    try { glow.setIgnoreMouseEvents(true); } catch { /* ignore */ }
    try { glow.setFocusable(false); } catch { /* ignore */ }
    try { protectFromCapture(glow); } catch { /* privacy capture exclusion is best-effort */ }
    glow.setAlwaysOnTop(true, 'screen-saver');
    glow.on('closed', () => { state.takeoverGlow = null; });
    glow.loadURL(`${state.base}/app/takeover.html?mode=glow`).catch(() => {});
    state.takeoverGlow = glow;
  }
  if (!isAlive(state.takeoverBar)) {
    const bw = 640, bh = 76;
    const bar = new BrowserWindow({
      x: Math.round(b.x + (b.width - bw) / 2), y: b.y + 16,
      width: bw, height: bh, frame: false, transparent: true,
      backgroundColor: '#00000000', alwaysOnTop: true, skipTaskbar: true,
      resizable: false, hasShadow: false, show: false,
      webPreferences: commonWebPrefs(),
    });
    bar.setAlwaysOnTop(true, 'screen-saver');
    try { protectFromCapture(bar); } catch { /* privacy capture exclusion is best-effort */ }
    try { bar.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true }); } catch { /* older Electron */ }
    bar.on('closed', () => { state.takeoverBar = null; });
    bar.loadURL(`${state.base}/app/takeover.html?mode=bar`).catch(() => {});
    state.takeoverBar = bar;
  }
}

function takeoverDisplayLayout() {
  try {
    const all = screen.getAllDisplays();
    let x1 = Infinity, y1 = Infinity, x2 = -Infinity, y2 = -Infinity;
    for (const d of all) {
      const b = d && d.bounds;
      if (!b) continue;
      x1 = Math.min(x1, b.x); y1 = Math.min(y1, b.y);
      x2 = Math.max(x2, b.x + b.width); y2 = Math.max(y2, b.y + b.height);
    }
    const pb = screen.getPrimaryDisplay().bounds;
    if (!Number.isFinite(x1)) return null;
    return { union: { x: x1, y: y1, width: x2 - x1, height: y2 - y1 },
             primary: { x: pb.x, y: pb.y, width: pb.width, height: pb.height } };
  } catch { return null; }
}

function broadcastTakeoverState() {
  const base = state.takeoverState || {};
  const layout = takeoverDisplayLayout();
  const payload = layout ? Object.assign({}, base, { display: layout }) : base;
  for (const key of ['takeoverGlow', 'takeoverBar']) {
    const win = state[key];
    if (isAlive(win)) {
      try { win.webContents.send('takeover:state', payload); } catch { /* ignore */ }
    }
  }
}

function applyTakeoverState(payload) {
  const s = (payload && typeof payload === 'object') ? payload : {};
  state.takeoverState = s;
  if (typeof s.assist_compact === 'string' &&
      ['auto', 'manual', 'off'].includes(s.assist_compact)) {
    state.assistCompact = s.assist_compact;
  }
  const working = s.working === true || s.active === true || s.status === 'running' || s.status === 'paused';
  const active = working && s.overlay !== false;
  try {
    if (state.tray) {
      state.tray.setToolTip(traystate.labelFor(working ? s.status : 'idle'));
      if (process.platform === 'darwin' && typeof state.tray.setTitle === 'function') {
        state.tray.setTitle(traystate.titleFor(s.status, working));
      }
    }
  } catch { /* tray status is best-effort */ }
  if (!active) {
    hideTakeoverWindows();
    if (working && state.assistMode && isAlive(state.hudWin)) {
      try { state.hudWin.hide(); } catch { /* ignore */ }
      state.assistHudShown = false;
    }
    return;
  }
  ensureTakeoverWindows();
  const show = (win) => {
    if (!isAlive(win)) return;
    try { win.showInactive(); } catch { /* ignore */ }
  };
  show(state.takeoverGlow);
  show(state.takeoverBar);
  if (state.assistMode && isAlive(state.hudWin)) {
    try { state.hudWin.hide(); } catch { /* ignore */ }
    state.assistHudShown = false;
  }
  setTimeout(broadcastTakeoverState, 180);
}

// Guide highlight overlay (mark without clicking)
// ---------------------------------------------------------------------------

const GUIDE_POLL_MS = 350;

function guideBounds() {
  let left = Infinity, top = Infinity, right = -Infinity, bottom = -Infinity;
  try {
    for (const d of screen.getAllDisplays()) {
      const b = d && (d.bounds || d.workArea);
      if (!b) continue;
      left = Math.min(left, b.x);
      top = Math.min(top, b.y);
      right = Math.max(right, b.x + b.width);
      bottom = Math.max(bottom, b.y + b.height);
    }
  } catch { /* display query unavailable: fall through */ }
  if (!Number.isFinite(left) || !Number.isFinite(top)) {
    return { x: 0, y: 0, width: 800, height: 600 };
  }
  return { x: left, y: top,
           width: Math.max(1, right - left),
           height: Math.max(1, bottom - top) };
}

function ensureGuideWindow() {
  if (isAlive(state.guideWin)) return state.guideWin;
  if (!state.base) return null;
  const bounds = guideBounds();
  const win = new BrowserWindow({
    x: bounds.x,
    y: bounds.y,
    width: bounds.width,
    height: bounds.height,
    frame: false,
    transparent: true,
    backgroundColor: '#00000000',
    resizable: false,
    movable: false,
    minimizable: false,
    maximizable: false,
    fullscreenable: false,
    skipTaskbar: true,
    show: false,
    alwaysOnTop: true,
    focusable: false,
    hasShadow: false,
    acceptFirstMouse: false,
    webPreferences: commonWebPrefs(),
  });
  win._aidogOpacity = 1.0;
  attachRendererDiagnostics(win, 'guide');
  protectFromCapture(win);
  win.setIgnoreMouseEvents(true);
  win.setAlwaysOnTop(true, 'screen-saver');
  try { win.setVisibleOnAllWorkspaces(true, { visibleOnFullScreen: true }); } catch { /* older Electron */ }
  state.guideReady = false;
  win.webContents.on('did-finish-load', () => {
    state.guideReady = true;
    if (state.guidePending) renderGuideNow(state.guidePending);
  });
  win.on('closed', () => {
    state.guideWin = null;
    state.guideReady = false;
  });
  state.guideWin = win;
  win.loadURL(`${state.base}/app/guide.html`).catch((err) => log(err.message));
  return win;
}

function renderGuideNow(ev) {
  const win = state.guideWin;
  if (!isAlive(win) || !state.guideReady) return;
  const payload = JSON.stringify(ev);
  win.webContents.executeJavaScript(
    `window.renderGuide(${payload});`
  ).catch((err) => log('guide render failed: ' + err.message));
  try { win.showInactive(); } catch (err) { log('guide show failed: ' + err.message); }
  state.guidePending = null;
}

function hideGuide() {
  if (state.guideHideTimer) {
    clearTimeout(state.guideHideTimer);
    state.guideHideTimer = null;
  }
  state.guideId = '';
  state.guidePending = null;
  const win = state.guideWin;
  if (!isAlive(win)) return;
  try {
    win.webContents.executeJavaScript('window.renderGuide(null);').catch(() => {});
  } catch { /* renderer gone */ }
  try { win.hide(); } catch { /* already hidden */ }
}

function applyGuideEvent(ev) {
  if (!ev || typeof ev !== 'object' || !ev.id) {
    hideGuide();
    return;
  }
  const expMs = Number(ev.expires || 0) * 1000;
  if (Number.isFinite(expMs) && expMs > 0 && expMs <= Date.now()) {
    hideGuide();
    return;
  }
  if (state.guideId === ev.id) {
    const win = state.guideWin;
    if (isAlive(win) && !win.isVisible()) {
      try { win.showInactive(); } catch { /* hidden */ }
    }
    return;
  }
  state.guideId = String(ev.id);
  const win = ensureGuideWindow();
  if (!win) return;
  if (state.guideReady) renderGuideNow(ev);
  else state.guidePending = ev;
  const ttlMs = Math.max(200, expMs - Date.now());
  if (state.guideHideTimer) clearTimeout(state.guideHideTimer);
  state.guideHideTimer = setTimeout(() => hideGuide(), ttlMs + 150);
}

async function pollGuideOnce() {
  if (!state.base) return;
  try {
    const res = await fetch(`${state.base}/api/guide/active`, { cache: 'no-store' });
    if (!res.ok) return;
    const doc = await res.json();
    const active = (doc && doc.ok && doc.active) ? doc.active : null;
    applyGuideEvent(active);
  } catch { /* console unreachable: nothing to draw */ }
}

function startGuideWatch() {
  if (state.guideTimer || !state.base) return;
  state.guideTimer = setInterval(() => { void pollGuideOnce(); }, GUIDE_POLL_MS);
  void pollGuideOnce();
}

// Ask the operator where the product is. Accepts the folder itself or the
// folder that holds it (a person who unzipped "aidog-portable-windows-x64"
// into Downloads will pick Downloads). Nothing is written except the
// remembered path; no file inside the install is touched.
async function pickInstallFolder() {
  const res = await dialog.showOpenDialog({
    title: "Where is I'm AiDog installed?",
    properties: ['openDirectory'],
  });
  if (!res || res.canceled || !res.filePaths || !res.filePaths.length) return null;
  const picked = res.filePaths[0];
  if (isInstall(picked, fs)) return picked;
  try {
    for (const name of fs.readdirSync(picked)) {
      const child = path.join(picked, name);
      if (isInstall(child, fs)) return child;
    }
  } catch {
    /* unreadable folder: the honest answer below */
  }
  return null;
}

// Switching to a different product folder that holds no data while an earlier
// folder still holds settings, secrets or chat sessions is surprising: the
// console just looks empty. Name the folder that kept the data and ask before
// switching; a person with one folder never sees this.
function otherDataDir(target, userData) {
  try {
    const seen = datadir.previousDataDir(target, userData, fs);
    if (seen) return seen;
    const candidates = [readRemembered(userData), state.repo];
    for (const c of candidates) {
      if (!c || datadir.sameDir(c, target)) continue;
      if (datadir.isInstallDir(c, fs) && datadir.dataSummary(c, fs).hasData) return c;
    }
    return '';
  } catch (e) {
    return '';
  }
}

async function askUsePreviousDir(prev, current) {
  try {
    const opts = {
      type: 'question',
      title: 'AiDog Desktop',
      message: 'Your previous AiDog folder still holds your console data',
      detail: 'Earlier settings and chat sessions stay in:\n' + prev +
        '\n\nThe folder selected now has no console data:\n' + current +
        '\n\nUse the previous folder instead?',
      buttons: ['Use the previous folder', 'Keep the current folder'],
      defaultId: 0,
      cancelId: 1,
      noLink: true,
    };
    const win = winOrNull();
    const res = win ? await dialog.showMessageBox(win, opts)
      : await dialog.showMessageBox(opts);
    return res && res.response === 0;
  } catch (e) {
    return false;
  }
}

async function confirmSwitchDir(prev, target) {
  try {
    const opts = {
      type: 'warning',
      title: 'AiDog Desktop',
      message: 'Another AiDog folder still holds your console data',
      detail: 'Earlier settings and chat sessions stay in:\n' + prev +
        '\n\nThe folder you picked (' + target + ') has no chat data yet.\n' +
        'Switch anyway? You can switch back later; nothing is deleted.',
      buttons: ['Keep current folder', 'Switch anyway'],
      defaultId: 0,
      cancelId: 0,
    };
    const win = winOrNull();
    const note = win ? dialog.showMessageBoxSync(win, opts)
      : dialog.showMessageBoxSync(opts);
    return note === 1;
  } catch (e) {
    return false;
  }
}

function winOrNull() {
  return isAlive(state.mainWin) ? state.mainWin : null;
}

// The install screen: a real page, not an error dialog. It states the one
// rule of this build (a local install is required), shows the supervisor's
// own sentence, and offers the two moves that can actually succeed.
function showSetupPage(detail, hint, opts = {}) {
  state.setupOpen = true;
  // Reuse the one setup window. A failed boot after "install" used to create
  // a second identical window while the first stayed open.
  let win = isAlive(state.mainWin) ? state.mainWin : createMainWindow();
  if (!isAlive(state.mainWin)) state.mainWin = win;
  win.loadFile(path.join(__dirname, 'setup.html')).then(() => {
    const payload = JSON.stringify({
      detail: String(detail || ''),
      hint: String(hint || ''),
      remembered: String(readRemembered(app.getPath('userData')) || ''),
      installed: opts.installed === true,
      platform: process.platform,
    });
    win.webContents
      .executeJavaScript(`window.aidogSetup && window.aidogSetup(${payload})`)
      .catch(() => {});
  });
  win.show();
  return win;
}

// Self-heal the native stack on every Desktop launch, regardless of whether
// the browser has a token in localStorage: the Python activation script reads
// the folder's own store and starts console/service/watchdog idempotently.
function activateStackNative() {
  if (!state.repo || !state.base) return;
  try {
    const cmd = consoleCommand(state.repo, { platform: process.platform });
    const script = path.join(state.repo, 'deploy', 'aidog_activate.py');
    if (!fs.existsSync(script)) return;
    let port = '';
    try { port = new URL(state.base).port || ''; } catch { /* keep default */ }
    const env = { ...process.env, PYTHONUTF8: '1', PYTHONIOENCODING: 'utf-8' };
    delete env.PYTHONHOME;
    if (port) env.AIDOG_WEB_PORT = port;
    const child = spawn(cmd.cmd, [script, 'start'], {
      cwd: state.repo, env, stdio: 'ignore', windowsHide: true,
    });
    child.on('error', (err) => log(`native activate failed: ${err.message}`));
    try { child.unref(); } catch { /* keep */ }
  } catch (err) {
    log(`native activate failed: ${err.message}`);
  }
}

// ---------------------------------------------------------------------------
// "It is still running" — the one close that explains itself
// ---------------------------------------------------------------------------
// Car HUB-27: closing the everyday window hides it to the tray, which is right
// for a companion and wrong for a person who has never met it: the window
// vanishes and from their side the app quit or broke. The first close says so
// once (trayhint.js decides when), then never again.

function tellStillRunning() {
  try {
    const p = trayhint.hintPath(app.getPath('userData'));
    if (!p) return false;
    const supported = typeof Notification.isSupported === 'function'
      ? Notification.isSupported()
      : true;
    const asked = trayhint.askedBefore(fs, p);
    if (!trayhint.shouldTell({ askedBefore: asked, selftest: SELFTEST, supported })) {
      return false;
    }
    const note = new Notification({ title: trayhint.HINT_TITLE, body: trayhint.HINT_BODY });
    note.on('click', () => openConsole());
    note.show();
    trayhint.markAsked(fs, p);
    return true;
  } catch (err) {
    log(`tray hint failed: ${err.message}`);
    return false;
  }
}

// The door on the desktop + "start with my computer"
// ---------------------------------------------------------------------------
// Owner decree (2026-12-15): after install the desktop software must be
// reachable by double-clicking something on the person's own desktop -- a
// window you can only reach through the tray is a window you forget. The door
// is automatic (door.js decides when NOT to write one); starting itself at
// login is NOT automatic: it is a checkbox in the tray menu, off until a
// person says otherwise. Both are best-effort and never fatal.

/** PORTABLE_EXECUTABLE_FILE when this build is the portable single exe. */
function portableFile() {
  return process.env.PORTABLE_EXECUTABLE_FILE || '';
}

function residentPaths() {
  try {
    return resident.pathsFor({
      platform: process.platform, env: process.env, home: os.homedir(),
    });
  } catch {
    return null;
  }
}

/** The stable installed exe when it exists (Windows only). */
function residentExe() {
  const p = residentPaths();
  if (!p || !p.exe) return '';
  try { return fs.existsSync(p.exe) ? p.exe : ''; } catch { return ''; }
}

function selfUpdateTarget() {
  const stable = residentExe();
  if (process.platform === 'win32' && stable) return stable;
  return portableFile() || process.execPath;
}

/* Legacy Desktop guard (v0.5.214): builds before 0.5.213 never requested the
   single-instance lock, so a stale old exe or backup .app could still grow a
   second tray. Poll for exact legacy AiDog Desktop artifacts only and stop
   them; also sweep our own legacy backup folders once at boot. */
function legacyGuardTick() {
  try {
    if (process.platform === 'win32') {
      const r = spawnSync('powershell.exe', ['-NoProfile', '-Command',
        "Get-CimInstance Win32_Process -Filter \"Name LIKE 'aidog-desktop-%'\" | " +
        "Select-Object ProcessId,Name,CommandLine | ConvertTo-Json -Compress"],
        { encoding: 'utf8', timeout: 8000, windowsHide: true });
      if (r && r.status === 0 && r.stdout) {
        const rows = oldguard.parsePsJson(r.stdout);
        for (const target of oldguard.legacyWindowsTargets(rows, process.pid)) {
          try {
            spawnSync('taskkill', ['/PID', String(target.pid), '/T', '/F'],
              { timeout: 8000, windowsHide: true });
          } catch { /* already gone */ }
          log(`legacy desktop stopped pid=${target.pid} version=${target.version}`);
        }
      }
    } else if (process.platform === 'darwin') {
      const r = spawnSync('ps', ['-axo', 'pid,command'],
        { encoding: 'utf8', timeout: 8000 });
      if (r && r.status === 0 && r.stdout) {
        const rows = oldguard.parsePsOutput(r.stdout);
        const versions = {};
        for (const row of rows) {
          const bundle = oldguard.macBundleFromCommand(row.command);
          if (!bundle || versions[bundle] !== undefined) continue;
          try {
            versions[bundle] = oldguard.plistVersion(
              fs.readFileSync(path.join(bundle, 'Contents', 'Info.plist'), 'utf8'));
          } catch { versions[bundle] = ''; }
        }
        for (const target of oldguard.legacyMacTargets(rows, versions, process.pid)) {
          try { process.kill(target.pid); } catch { /* already gone */ }
          log(`legacy desktop stopped pid=${target.pid} version=${target.version}`);
        }
      }
    }
  } catch (err) {
    log(`legacy guard failed: ${err.message}`);
  }
}

let legacyGuardTimer = null;
function startLegacyGuard() {
  if (SELFTEST || legacyGuardTimer) return;
  try {
    const removed = oldguard.cleanupArtifacts({
      platform: process.platform,
      home: os.homedir(),
      localAppData: process.env.LOCALAPPDATA || '',
      fs,
    });
    if (removed.length) log(`legacy artifacts removed=${removed.length}`);
  } catch { /* best effort */ }
  legacyGuardTimer = setInterval(legacyGuardTick, 15000);
  if (legacyGuardTimer.unref) legacyGuardTimer.unref();
  legacyGuardTick();
}

/* Windows bootstrap: a versioned download (or a newer build) installs the
   stable resident exe once, then relaunches it. Old downloads never downgrade
   a newer resident; any second launch hits the single-instance lock above. */
function bootstrapResident() {
  if (SELFTEST || process.platform !== 'win32' || !app.isPackaged) return false;
  const paths = residentPaths();
  if (!paths || !paths.exe) return false;
  let plan;
  try {
    plan = resident.planBootstrap({
      platform: process.platform,
      isPackaged: app.isPackaged,
      version: app.getVersion(),
      portableFile: portableFile(),
      execPath: process.execPath,
      paths,
      fs,
    });
  } catch (err) {
    log(`resident plan failed: ${err.message}`);
    return false;
  }
  if (plan.action === 'run-here') {
    if (plan.syncVersion) resident.writeVersion(paths, app.getVersion(), fs);
    return false;
  }
  try {
    if (plan.action === 'install-and-restart') {
      resident.installResident({
        source: plan.source, paths, version: plan.version, fs,
      });
      log(`resident installed ${plan.version} at ${paths.exe}`);
    }
    ensureDoor();
    const args = process.argv.slice(1).filter((a) => a !== '--selftest');
    app.relaunch({ execPath: paths.exe, args });
    state.quitting = true;
    app.quit();
    return true;
  } catch (err) {
    log(`resident handoff failed: ${err.message}`);
    return false;
  }
}

function desktopDir() {
  try {
    return app.getPath('desktop');
  } catch {
    return '';
  }
}

function doorIcon() {
  // Windows takes the .ico, everything else the PNG; both ship in assets/.
  // A packaged app lives inside app.asar, and Windows Explorer cannot read an
  // icon out of an asar path. Copy the real bytes beside userData and point
  // the shortcut at that stable on-disk file (car ICON-1).
  const file = process.platform === 'win32' ? 'icon.ico' : 'icon.png';
  const src = path.join(__dirname, 'assets', file);
  try {
    if (!fs.existsSync(src)) return '';
    const dir = app.getPath('userData');
    const dst = path.join(dir, file);
    const data = fs.readFileSync(src);
    let same = false;
    try { same = Buffer.compare(fs.readFileSync(dst), data) === 0; } catch { same = false; }
    if (!same) {
      fs.mkdirSync(dir, { recursive: true });
      fs.writeFileSync(dst, data);
    }
    return dst;
  } catch {
    return '';
  }
}

function appIcon() {
  const candidates = [];
  if (process.platform === 'win32') {
    const disk = doorIcon();
    if (disk) candidates.push(disk);
  }
  candidates.push(path.join(__dirname, 'assets', process.platform === 'win32' ? 'icon.ico' : 'icon.png'));
  for (const p of candidates) {
    try {
      const img = nativeImage.createFromPath(p);
      if (img && !img.isEmpty()) return img;
    } catch { /* try the next source */ }
  }
  return undefined;
}

// Windows taskbar identity: the AppUserModelID must match the icon resource,
// and the icon must be a real on-disk file (Explorer cannot read app.asar).
function applyTaskbarIdentity(win) {
  // No explicit AppUserModelID: on Windows an explicit AUMID without a
  // matching Start Menu shortcut makes the taskbar button render a blank
  // page icon even though the window HICON is correct. The portable exe
  // carries the real embedded AiDog icon, so the default identity uses it.
  if (process.platform !== 'win32' || !isAlive(win)) return;
  try {
    const iconPath = doorIcon();
    if (iconPath) win.setIcon(iconPath);
  } catch (err) {
    log(`taskbar identity failed: ${err.message}`);
  }
}

function ensureDoor() {
  try {
    return syncDoor({
      platform: process.platform,
      isPackaged: app.isPackaged,
      desktopDir: desktopDir(),
      execPath: process.execPath,
      portableFile: residentExe() || portableFile(),
      residentExe: residentExe(),
      iconPath: doorIcon(),
      startMenuDir: process.env.APPDATA
        ? path.join(process.env.APPDATA, 'Microsoft', 'Windows', 'Start Menu', 'Programs')
        : '',
      fs,
      shell,
      log,
    });
  } catch (err) {
    log(`desktop door: failed — ${err.message}`);
    return { action: 'failed', path: null, reason: err.message };
  }
}

function loginSpec(enabled) {
  return loginItem({
    isPackaged: app.isPackaged,
    execPath: process.execPath,
    portableFile: residentExe() || portableFile(),
    enabled,
  });
}

function autoStartOn() {
  try {
    const spec = loginSpec(false);
    return !!app.getLoginItemSettings(spec.path ? { path: spec.path } : {}).openAtLogin;
  } catch {
    return false;
  }
}

function setAutoStart(on) {
  try {
    app.setLoginItemSettings(loginSpec(on));
    return !!on;
  } catch (err) {
    log(`start with my computer: ${err.message}`);
    return !on;
  }
}

// Tray
// ---------------------------------------------------------------------------

function syncTrayChecks() {
  buildTrayMenu();
}

function buildTrayMenu(trayArg) {
  const target = trayArg || state.tray;
  if (!target) return;
  const hasHud = isAlive(state.hudWin);
  // Car HUB-28: the words are the page's (it owns the locale packs); the shell
  // renders them and falls back to English until the page has said something.
  const copy = trayCopy(state.trayCopy);
  const menu = Menu.buildFromTemplate([
    { label: copy.app, click: () => openConsole() },
    {
      label: copy.console,
      click: () => {
        if (isAlive(state.mainWin)) {
          state.mainWin.show();
          state.mainWin.focus();
          state.mainWin.loadURL(state.base + '/').catch((err) => log(err.message));
        } else {
          openConsole();
        }
      },
    },
    {
      label: copy.hud,
      enabled: hasHud,
      click: () => {
        if (!isAlive(state.hudWin)) return;
        state.hudWin.show();
        state.hudWin.focus();
      },
    },
    { type: 'separator' },
    {
      label: copy.onTop,
      type: 'checkbox',
      checked: isAlive(state.mainWin) ? !!state.mainWin.isAlwaysOnTop() : false,
      click: (item) => {
        const on = !!item.checked;
        if (isAlive(state.mainWin)) state.mainWin.setAlwaysOnTop(on);
        send(state.mainWin, 'shell:always-on-top-changed', on);
      },
    },
    { type: 'separator' },
    ...(process.platform === 'darwin'
      ? []
      : [{
        label: copy.shortcut,
        click: () => {
          const res = ensureDoor();
          if (res.action === 'failed') log(`desktop door: ${res.reason}`);
        },
      }]),
    ...(process.platform === 'darwin' || process.platform === 'win32'
      ? [{
        label: copy.autostart,
        type: 'checkbox',
        checked: autoStartOn(),
        click: (item) => setAutoStart(!!item.checked),
      }]
      : []),
    { type: 'separator' },
    { label: copy.quit, click: () => quitApp() },
  ]);
  target.setContextMenu(menu);
}

function createTray() {
  // One icon per app, even when a failed boot is retried: reuse the live tray
  // instead of constructing another Tray on every call.
  return ensureTray(state, () => {
    let tray;
    try {
      // Car HUB-15 (owner report): the menu bar drew the 128px mark at its own
      // pixel width, clipped to bar height -- a logo several logos wide. The
      // status area expects a bar-sized image (18pt on macOS, with @2x), so that
      // is what it gets; the artwork is the ruled one, untouched.
      tray = new Tray(trayImage({
        platform: process.platform,
        nativeImage,
        // The glyph, not the ruled PNG: that file is the artwork on the page's
        // own white with no alpha, so a menu bar would draw a visible white tile
        // (near-black appearance especially). `deploy/tray_glyph.py` derives the
        // same artwork with the background keyed out.
        source: path.join(__dirname, 'assets', 'tray-glyph.png'),
      }));
    } catch (err) {
      log(`tray unavailable: ${err.message}`);
      return null;
    }
    tray.setToolTip("AiDog Desktop");
    try {
      tray.on('click', () => openConsole());
    } catch {
      /* click-to-open is not supported on every platform */
    }
    buildTrayMenu(tray);
    return tray;
  });
}

// ---------------------------------------------------------------------------
// Quit
// ---------------------------------------------------------------------------

function quitApp() {
  state.quitting = true;
  app.quit();
}

function finishSelftest(ok, payload) {
  if (state.selftestDone) return;
  state.selftestDone = true;
  if (state.selftestTimer) clearTimeout(state.selftestTimer);
  process.stdout.write(`SELFTEST ${JSON.stringify(payload)}\n`);
  state.quitting = true;
  stopSpawned(state.console); // only kills a child we spawned; attached = no-op
  app.exit(ok ? 0 : 1);
}

// ---------------------------------------------------------------------------
// Boot
// ---------------------------------------------------------------------------

async function boot() {
  if (SELFTEST) {
    state.selftestTimer = setTimeout(() => {
      finishSelftest(false, { ok: false, stage: 'timeout', error: `>${SELFTEST_HARD_MS}ms` });
    }, SELFTEST_HARD_MS);
  }

  const userData = app.getPath('userData');
  const resolved = resolveRepo({
    env: process.env,
    devDir: path.join(__dirname, '..'),
    cwd: process.cwd(),
    cacheDir: userData,
  });
  state.repo = resolved.repo;
  state.base = resolved.base;

  // Car HUB-7 (owner ruling, 2026-12-11): the desktop is a CLIENT. It does
  // not carry a console, it does not copy one, and it does not decide a
  // second settings file into existence. It finds the install that is
  // already on this machine, starts THAT install's console if nothing is
  // listening, and when there is no install it says so and offers the two
  // honest next moves: point at the folder, or download the product.
  let found =
    discoverInstall({
      env: process.env,
      exeDir: path.dirname(app.getPath('exe')),
      userData,
      platform: process.platform,
    }) || (state.repo ? { dir: state.repo, version: folderVersion(state.repo, fs) } : null);

  // Folder-switch guard: if this window has successfully attached to another
  // folder before and that folder still holds settings/secrets/sessions while
  // the folder selected now is empty, ask before silently showing an empty
  // console. The data stays in the old folder either way; nothing is deleted.
  if (!SELFTEST) {
    try {
      const current = (found && found.dir) || state.repo;
      const previous = datadir.readHistory(userData, fs)[0] || '';
      if (current && previous && !datadir.sameDir(previous, current)
          && datadir.isInstallDir(previous, fs)
          && datadir.dataSummary(previous, fs).hasData
          && !datadir.dataSummary(current, fs).hasData
          && await askUsePreviousDir(previous, current)) {
        rememberInstall(userData, previous);
        state.repo = previous;
        state.base = baseUrl(process.env, readPinnedPort(previous));
        found = { dir: previous, version: folderVersion(previous, fs) };
      }
    } catch (e) { /* guard is advisory: never block boot */ }
  }

  const spawnSpecs = [];
  if (found) {
    const cmd = consoleCommand(found.dir, { platform: process.platform });
    spawnSpecs.push({ ...cmd, name: `AiDog ${found.version || ''} (${cmd.runtime})`.trim() });
  }
  // A development tree next to this window stays a legitimate brain too -- as
  // a fallback, never as a preference (an installed product outranks a repo).
  if (state.repo && (!found || found.dir !== state.repo)) {
    const cmd = consoleCommand(state.repo, { platform: process.platform });
    spawnSpecs.push({ ...cmd, name: 'local repo' });
  }
  // A bundled portable install carries its own interpreter; if that runtime
  // cannot start on this Windows machine (missing dependency/blocked binary),
  // a system Python is a legitimate second attempt -- never a silent fake.
  if (found) {
    const cmd0 = consoleCommand(found.dir, { platform: process.platform });
    if (cmd0.runtime === 'bundled') {
      const sysCmd = process.platform === 'win32' ? 'python' : 'python3';
      spawnSpecs.push({ cmd: sysCmd, args: ['server.py'],
                        cwd: path.join(found.dir, 'web'), runtime: 'system',
                        name: 'system python' });
    }
  }

  if (!state.repo && !found) {
    showSetupPage(
      'No local I\'m AiDog install found.',
      'The folder is wherever you unzipped the product (it contains web/server.py).',
      { installed: false }
    );
    createTray();
    if (SELFTEST) {
      finishSelftest(false, { ok: false, stage: 'install', repo: null });
    }
    return;
  }

  let consoleState;
  try {
    consoleState = await ensureConsole({
      repo: state.repo || (found && found.dir),
      base: state.base,
      spawnSpecs,
    });
  } catch (err) {
    showSetupPage(
      err.message,
      err.code === 'no-install'
        ? 'Install the product first, then point this window at its folder.'
        : 'The install was found but its console did not answer. Its log is in state/console.log.',
      { installed: !!(state.repo || found) }
    );
    createTray();
    if (SELFTEST) {
      finishSelftest(false, { ok: false, stage: 'console', repo: state.repo, error: err.message });
    }
    return;
  }
  state.console = consoleState;
  state.base = consoleState.base;
  if (!SELFTEST) { void healStaleConsole().catch((e) => log(`stale heal failed: ${e.message}`)); }
  startGuideWatch();
  diagLog(`boot version=${app.getVersion()} platform=${process.platform} electron=${process.versions.electron} softwareGL=${SOFTWARE_GL} base=${state.base}`);
  try {
    datadir.rememberDir(app.getPath('userData'),
      (found && found.dir) || state.repo || '', fs);
  } catch (e) { /* best effort history for the folder-switch guard */ }
  activateStackNative();

  // A retry from the install screen replaces that screen with the app.
  if (state.setupOpen && isAlive(state.mainWin)) {
    const stale = state.mainWin;
    state.mainWin = null;
    try {
      stale.destroy();
    } catch {
      /* already gone */
    }
  }
  state.setupOpen = false;

  nextSteps(log, state.base);

  const main = createMainWindow();
  const loadMain = trackLoad(main, 'main'); // listeners before loadURL
  // Car HUB-2: the main window is AiDog Desktop (the owner's everyday face),
  // served from the same loopback origin as the console (so the token, the
  // locale packs and every /api route are shared). The console keeps its own
  // URL and stays one click away from inside the app.
  main.loadURL(SELFTEST ? state.base + '/app' : state.base + '/app/startup.html?boot=1');
  setTimeout(() => { void checkConsoleUpdate(); }, 2500);
  main.once('ready-to-show', () => main.show());
  if (state.activateRequested) {
    state.activateRequested = false;
    setTimeout(() => openConsole(), 100);
  }

  let loadHud = Promise.resolve();
  if (!NO_HUD || SELFTEST) {
    const hud = createHudWindow(`${state.base}/app/hud.html`);
    loadHud = state.hudLoad;
    void hud;
  }
  createTray();
  registerVoiceHotkey();

  if (SELFTEST) {
    try {
      await Promise.all([loadMain, loadHud]); // 25s total load budget
      const preloadOk = await state.hudWin.webContents.executeJavaScript(
        `typeof window.aidogShell === 'object' && window.aidogShell !== null`
      );
      const roundtrip = await state.hudWin.webContents.executeJavaScript(`(async () => {
        await window.aidogShell.setOpacity(0.7);
        return await window.aidogShell.getOpacity();
      })()`);
      const ipcOk = Math.abs(Number(roundtrip) - 0.7) < 1e-6;
      const ok = preloadOk === true && ipcOk;
      finishSelftest(ok, {
        ok,
        repo: state.repo,
        console: consoleState.mode,
        preload: preloadOk === true,
        ipc: ipcOk,
      });
    } catch (err) {
      finishSelftest(false, {
        ok: false,
        stage: 'selftest',
        repo: state.repo,
        console: consoleState.mode,
        error: err.message,
      });
    }
  }
}


// One-key wake: a system-wide shortcut toggles the full-duplex voice session
// from anywhere (works while the window is hidden in the tray). The renderer
// owns the mic/session; the shell only shows/focuses the window and forwards
// the toggle. Default: Ctrl+Shift+Space (Cmd+Shift+Space on macOS).
function registerVoiceHotkey() {
  if (SELFTEST) return;
  const candidates = process.platform === 'darwin'
    ? ['Command+Shift+Space', 'Command+Alt+Space']
    : ['CommandOrControl+Shift+Space', 'CommandOrControl+Alt+Space',
       'Alt+Shift+Space'];
  const handler = () => {
    try {
      if (isAlive(state.mainWin)) {
        if (state.mainWin.isMinimized()) state.mainWin.restore();
        state.mainWin.show();
        state.mainWin.focus();
        state.mainWin.webContents.send('shell:toggle-voice');
      } else {
        openConsole();
      }
    } catch { /* ignore */ }
  };
  for (const acc of candidates) {
    try {
      if (globalShortcut.register(acc, handler)) {
        log(`voice hotkey registered: ${acc}`);
        return;
      }
      log(`voice hotkey refused: ${acc}`);
    } catch (err) {
      log(`voice hotkey failed: ${acc} ${err.message}`);
    }
  }
}

if (SINGLE_INSTANCE_LOCK) {
  app.on('second-instance', () => {
    // A second click (or an older downloaded exe) wakes the one running app.
    if (state.base && isAlive(state.mainWin)) {
      if (state.mainWin.isMinimized()) state.mainWin.restore();
      state.mainWin.show();
      state.mainWin.focus();
    } else if (state.base) {
      openConsole();
    } else {
      state.activateRequested = true;
    }
  });
}

app.whenReady().then(() => {
  if (!SINGLE_INSTANCE_LOCK) return;
  setupIpc();
  if (bootstrapResident()) return;
  // The door first: it must exist even when the console never answers, because
  // "double-click it again" is exactly what a person tries when it does not.
  ensureDoor();
  startLegacyGuard();
  boot().catch((err) => {
    if (SELFTEST) {
      finishSelftest(false, { ok: false, stage: 'boot', error: err.message });
    } else {
      log(`boot failed: ${err.message}`);
      showSetupPage(err.message, 'AiDog Desktop could not start. The install folder was not modified.');
      createTray();
    }
  });
});

// macOS: recreate/focus the console window on dock click.
app.on('activate', () => {
  if (SINGLE_INSTANCE_LOCK) openConsole();
});

// Windows/Linux: keep running in the tray; nothing to do on all-closed.
app.on('window-all-closed', () => {
  /* hidden-to-tray model -- Quit comes from the tray menu */
});

app.on('will-quit', () => {
  try { globalShortcut.unregisterAll(); } catch { /* ignore */ }
  if (state.guideTimer) clearInterval(state.guideTimer);
  state.guideTimer = null;
  if (state.guideHideTimer) clearTimeout(state.guideHideTimer);
  state.guideHideTimer = null;
  // Kill a spawned child (and only that) on quit too.
  stopSpawned(state.console);
});
