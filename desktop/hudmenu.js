'use strict';
// The HUD's right-click menu words -- which belong to the page, not the shell.
//
// The HUD is a tiny window that never had a menu: the only way to switch its
// shape was the chevron and a 30-second auto-hide switch. The page resolves
// the menu labels from its locale pack (same authority as every other string)
// and hands them across the boundary; the shell only renders them. This module
// is the shell's half of that contract and is deliberately distrustful:
//
//   - missing, empty, non-string or overlong labels fall back to English;
//   - newlines and tabs flatten to one line (a menu row is one line);
//   - the key set is CLOSED so a page cannot smuggle a row into the shell.
//
// Pure: node --test proves it without Electron.

const DEFAULTS = {
  title: 'Appearance',
  modeOpen: 'Full bar',
  modeRest: 'Compact bar',
  modeDot: 'Square corner dot',
  autoHideLabel: 'Hide to a square after 30 seconds',
  dockTop: 'Dock at top center',
  openConsole: 'Open the console',
  hideHud: 'Hide the HUD',
};

const KEYS = Object.keys(DEFAULTS);
const MAX_LABEL = 48;

function label(value, fallback) {
  if (typeof value !== 'string') return fallback;
  const flat = value.replace(/[\r\n\t]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!flat) return fallback;
  return flat.length > MAX_LABEL ? flat.slice(0, MAX_LABEL).trim() : flat;
}

function hudMenuCopy(payload) {
  const src = payload && typeof payload === 'object' ? payload : {};
  const out = {};
  for (const key of KEYS) out[key] = label(src[key], DEFAULTS[key]);
  return out;
}

/** Normalize the requested mode/flag the same way the menu will read them. */
function hudMenuState(payload) {
  const src = payload && typeof payload === 'object' ? payload : {};
  const mode = ['open', 'rest', 'dot'].includes(src.mode) ? src.mode : 'rest';
  return { mode, autoHide: src.autoHide === true, dockTop: src.anchor === 'top' };
}

module.exports = { DEFAULTS, KEYS, MAX_LABEL, label, hudMenuCopy, hudMenuState };
