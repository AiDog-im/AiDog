/* "It is still running" — the one time the window does not go away.
 *
 * Closing the everyday window hides it to the tray. That is the right model for
 * a companion (it keeps listening, the HUD keeps working) and the wrong model
 * for a person who has never met it: they click X, the window vanishes, and
 * from their side the app either quit or broke. Nothing on screen said
 * otherwise, because after the close there is no screen.
 *
 * So the first close says it, once, and then never again:
 *
 *   - once, remembered in the app's own userData (a file that only says "told
 *     them already" -- no window state, no install path, no credential);
 *   - never in `--selftest`, which must stay one line on stdout;
 *   - never when the platform cannot show a notification (a silent platform is
 *     not a reason to open a modal dialog instead: a dialog on close is the
 *     thing people hate about Windows apps);
 *   - and never a second time, even if the person undoes it. Repeating a hint
 *     is how a hint becomes noise.
 *
 * Pure: the decision is a function of three facts, and the file handling is
 * injected, so node --test proves it without an Electron window.
 */

const HINT_FILE = 'tray-hint.json';

const HINT_TITLE = "I'm AiDog";
const HINT_BODY =
  'Still running in the tray, so the HUD and the console keep working. '
  + 'Click the dog to come back, or use its menu to quit.';

/** Where the "we told them" flag lives (inside the app's own userData). */
function hintPath(userData) {
  const dir = String(userData || '').replace(/[\\/]+$/, '');
  return dir ? `${dir}/${HINT_FILE}` : '';
}

/**
 * Should this close explain itself?
 *
 * @param {object} opts
 * @param {boolean} opts.askedBefore  the flag file already says yes
 * @param {boolean} [opts.selftest]   a selftest run is in progress
 * @param {boolean} [opts.supported]  the platform can show a notification
 * @returns {boolean}
 */
function shouldTell({ askedBefore, selftest, supported } = {}) {
  if (selftest) return false;
  if (askedBefore === true) return false;
  if (supported === false) return false;
  return true;
}

/**
 * Read the flag. A missing, unreadable or hostile file all mean "not asked
 * yet" — telling a person twice is worse than telling them once more than
 * strictly needed, and never telling them at all is what this car fixes.
 */
function askedBefore(fs, p) {
  try {
    const doc = JSON.parse(fs.readFileSync(p, 'utf8'));
    return !!(doc && doc.asked === true);
  } catch {
    return false;
  }
}

/** Record that the hint was shown. Best effort: a read-only folder is fine. */
function markAsked(fs, p) {
  try {
    fs.writeFileSync(p, `${JSON.stringify({ asked: true })}\n`);
    return true;
  } catch {
    return false;
  }
}

module.exports = { HINT_FILE, HINT_TITLE, HINT_BODY, hintPath, shouldTell, askedBefore, markAsked };
