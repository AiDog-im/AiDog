'use strict';
// Preload bridge for the I'm AiDog desktop shell.
// Loaded by BOTH the main console window and the HUD window
// (contextIsolation: true, nodeIntegration: false).
//
// Contract (window.aidogShell, all Promise/callback based):
//   isElectron, platform, getOpacity, setOpacity, getAlwaysOnTop,
//   setAlwaysOnTop, getClickThrough, setClickThrough, openConsole,
//   hideWindow, minimize, toggleMaximize, collapseToHud, expandFromHud,
//   hudNote, captureWindow, chooseInstall, openDownload, retryBoot,
//   installProduct, notify, setTrayLang,
//   onOpacityChange, onAlwaysOnTopChange, onClickThroughChange,
//   onInstallProgress
//
// Window chrome (car HUB-2): the window draws its own title bar, so the three
// traffic lights and the HUD fold go through this bridge. Each one targets the
// window that owns this preload; captureWindow writes one PNG into the app's
// temp folder and returns { ok, path }.
//
// Window targeting (documented behavior):
//   - opacity: applies to the window that owns this preload (main or HUD).
//   - always-on-top: for the MAIN window preload it controls the main
//     window; for the HUD preload it controls the HUD window.
//   - click-through: ALWAYS targets the HUD window (the main window is a
//     normal interactive console and is never click-through).
//   - openConsole: shows + focuses the main window (creating it if hidden).

const { contextBridge, ipcRenderer } = require('electron');

function subscribe(channel) {
  return (cb) => {
    if (typeof cb !== 'function') return () => {};
    const listener = (_event, value) => cb(value);
    ipcRenderer.on(channel, listener);
    return () => ipcRenderer.removeListener(channel, listener);
  };
}

contextBridge.exposeInMainWorld('aidogShell', {
  isElectron: true,
  platform: process.platform,
  // Version of the Desktop shell itself (the running exe/app), never the
  // product folder's version — they can differ on purpose while an update
  // is in flight or after a manual folder swap.
  getVersion: () => ipcRenderer.invoke('shell:get-version'),
  // v0.5.214: update preflight test — is the attached console answering?
  consoleHealth: () => ipcRenderer.invoke('shell:console-health'),

  getOpacity: () => ipcRenderer.invoke('shell:get-opacity'),
  setOpacity: (value) => ipcRenderer.invoke('shell:set-opacity', value),

  getAlwaysOnTop: () => ipcRenderer.invoke('shell:get-always-on-top'),
  setAlwaysOnTop: (flag) => ipcRenderer.invoke('shell:set-always-on-top', !!flag),

  getClickThrough: () => ipcRenderer.invoke('shell:get-click-through'),
  setClickThrough: (flag) => ipcRenderer.invoke('shell:set-click-through', !!flag),

  openConsole: () => ipcRenderer.invoke('shell:open-console'),
  openCamera: () => ipcRenderer.invoke('shell:open-camera'),
  cameraQr: (value) => ipcRenderer.send('camera:qr', String(value || '')),
  onCameraQr: subscribe('shell:camera-qr'),
  takeoverState: (payload) => ipcRenderer.invoke('shell:takeover-state', payload || {}),
  takeoverControl: (action) => ipcRenderer.send('takeover:control', String(action || '')),
  onTakeoverState: subscribe('takeover:state'),
  onTakeoverControl: subscribe('shell:takeover-control'),
  // Global wake hotkey (Ctrl+Shift+Space / Cmd+Shift+Space): toggles the
  // console's full-duplex voice session.
  onToggleVoice: subscribe('shell:toggle-voice'),
  startupContinue: () => ipcRenderer.send('startup:continue'),

  hideWindow: () => ipcRenderer.invoke('shell:hide-window'),
  quitApp: () => ipcRenderer.invoke('shell:quit'),
  minimize: () => ipcRenderer.invoke('shell:minimize'),
  toggleMaximize: () => ipcRenderer.invoke('shell:toggle-maximize'),
  collapseToHud: () => ipcRenderer.invoke('shell:collapse-to-hud'),
  expandFromHud: () => ipcRenderer.invoke('shell:expand-from-hud'),
  assistEnter: () => ipcRenderer.invoke('shell:assist-enter'),
  assistExit: () => ipcRenderer.invoke('shell:assist-exit'),
  hudNote: (payload) => ipcRenderer.invoke('shell:hud-note', payload),
  // Car HUB-29: the HUD's right-click menu. The page resolves the words; the
  // shell renders the native menu and answers with one command string.
  hudMenu: (payload) => ipcRenderer.invoke('shell:hud-menu', payload || {}),
  onHudCommand: subscribe('shell:hud-command'),
  // Car HUB-18/21: the page says how big it needs to be ({width, height}); the
  // shell clamps that to the display and moves the frame. The page measures, the
  // shell never guesses -- guessing is what cut the bar's top corners off.
  hudResize: (need) => ipcRenderer.invoke('shell:hud-resize', need),
  captureWindow: () => ipcRenderer.invoke('shell:capture-window'),

  // Car HUB-7: install screen + reply notifications.
  //   chooseInstall: folder picker -> remembered -> boot retried (no install)
  //   openDownload:  opens the product download page in the real browser
  //   retryBoot:     re-runs discovery, for an install completed elsewhere
  //   notify:        one desktop notification for a reply the person cannot
  //                  see (window unfocused/docked); never sent when focused
  chooseInstall: () => ipcRenderer.invoke('shell:choose-install'),
  openDownload: () => ipcRenderer.invoke('shell:open-download'),
  retryBoot: () => ipcRenderer.invoke('shell:retry-boot'),
  // Car HUB-12: fetch and unpack the product into ~/AiDog, then boot the app.
  // installProduct resolves { ok, dir } or { ok: false, reason, detail };
  // onInstallProgress streams { stage, got?, total?, detail? }.
  installProduct: () => ipcRenderer.invoke('shell:install-product'),
  onInstallProgress: subscribe('shell:install-progress'),
  notify: (payload) => ipcRenderer.invoke('shell:notify', payload || {}),
  // Car VOICE-5: full self-update of the Desktop shell + auto-start switch.
  selfUpdate: (payload) => ipcRenderer.invoke('shell:self-update', payload || {}),
  onUpdateProgress: subscribe('shell:update-progress'),
  onUpdateAvailable: subscribe('shell:update-available'),
  getAutoStart: () => ipcRenderer.invoke('shell:get-auto-start'),
  setAutoStart: (flag) => ipcRenderer.invoke('shell:set-auto-start', !!flag),
  // Car HUB-28: the page resolves the tray labels from its locale pack and
  // hands them over; the shell only renders them (English until then).
  setTrayLang: (payload) => ipcRenderer.invoke('shell:tray-lang', payload || {}),

  onOpacityChange: subscribe('shell:opacity-changed'),
  onAlwaysOnTopChange: subscribe('shell:always-on-top-changed'),
  onClickThroughChange: subscribe('shell:click-through-changed'),
});
