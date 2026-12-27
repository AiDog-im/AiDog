'use strict';
// Single tray icon guard.
//
// `createTray()` used to build a brand-new Electron Tray every time it was
// called. boot() calls it on the happy path, but a failed boot (console not
// ready yet) calls it too, and a LATER successful retry called it again while
// the old Tray object was still alive — every instance painted its own icon
// in the notification area. On Windows the user then saw several "Desktop"
// tray icons from one app. This helper reuses the live tray; only a destroyed
// (or absent) tray is replaced.

function ensureTray(state, create) {
  const existing = state && state.tray;
  if (existing) {
    let dead = false;
    try {
      if (typeof existing.isDestroyed === 'function') dead = existing.isDestroyed();
    } catch (e) { dead = false; }
    if (!dead) return existing;
  }
  const made = create();
  if (made && state) state.tray = made;
  return made;
}

module.exports = { ensureTray };
