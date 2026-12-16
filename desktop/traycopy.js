/* The tray's words — which belong to the page, not to the shell.
 *
 * Car HUB-28. The console is bilingual (en + zh packs) and the desktop shell
 * is not: its tray menu was seven hard-coded English labels. So a person who
 * switched the console to Chinese got a Chinese window and an English tray —
 * and the tray is where HUB-27's notification sends them ("click the dog"),
 * which makes an unreadable tray a dead end for the very person who needed it.
 *
 * The fix keeps ONE authority for the words: the locale packs. The page
 * already resolves them (`t("tray.open")`), so it hands the resolved labels to
 * the shell and the shell only *renders* them. This module is the shell's half
 * of that contract, and it is deliberately distrustful — the payload crosses a
 * boundary, so:
 *
 *   - anything missing, empty, non-string or absurdly long falls back to the
 *     English label (a menu in the wrong language is a small annoyance; a menu
 *     with a blank row is a broken app);
 *   - newlines and tabs are flattened, because a menu item that is two lines
 *     tall is a menu item nobody can see;
 *   - the label set is CLOSED: an unknown key in the payload is dropped, so a
 *     future page cannot smuggle a row into the shell's menu.
 *
 * Pure and injected-free: node --test proves it without Electron.
 */

/** The English labels, which are also the fallback for every other language. */
const DEFAULTS = {
  app: 'Open AiDog Desktop',
  console: 'Open the console',
  hud: 'HUD controls',
  onTop: 'Always on top',
  shortcut: 'Put a shortcut on my desktop',
  autostart: 'Start with my computer',
  quit: 'Quit',
};

const KEYS = Object.keys(DEFAULTS);
const MAX_LABEL = 48;   // a menu item, not a sentence

/** One label: flattened, trimmed, bounded, or the fallback when unusable. */
function label(value, fallback) {
  if (typeof value !== 'string') return fallback;
  const flat = value.replace(/[\r\n\t]+/g, ' ').replace(/\s+/g, ' ').trim();
  if (!flat) return fallback;
  return flat.length > MAX_LABEL ? flat.slice(0, MAX_LABEL).trim() : flat;
}

/**
 * The shell's label set for a payload from the page.
 *
 * @param {object|null} payload  {app, console, hud, onTop, shortcut, autostart, quit}
 * @returns {object} all seven keys, always strings
 */
function trayCopy(payload) {
  const src = payload && typeof payload === 'object' ? payload : {};
  const out = {};
  for (const key of KEYS) out[key] = label(src[key], DEFAULTS[key]);
  return out;
}

/** True when at least one label differs from English (i.e. a real translation). */
function translated(copy) {
  const c = trayCopy(copy);
  return KEYS.some((k) => c[k] !== DEFAULTS[k]);
}

module.exports = { DEFAULTS, KEYS, MAX_LABEL, label, trayCopy, translated };
