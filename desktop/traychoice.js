/* Close-to-tray choice (SSOT Phase C E-SKY-5).
 * First close asks "keep in tray or quit" once and remembers the answer in
 * the app's own userData; later closes follow it without asking again. Pure
 * file helpers are injectable so node --test covers them without Electron.
 */
const CHOICE_FILE = 'tray-choice.json';
const MODES = ['tray', 'quit'];

function choicePath(userData) {
  const dir = String(userData || '').replace(/[\\/]+$/, '');
  return dir ? `${dir}/${CHOICE_FILE}` : '';
}

function readChoice(fs, path) {
  try {
    const raw = fs.readFileSync(path, 'utf8');
    const doc = JSON.parse(String(raw || '{}'));
    const mode = doc && typeof doc === 'object' ? String(doc.mode || '') : '';
    return MODES.includes(mode) ? mode : '';
  } catch {
    return '';
  }
}

function writeChoice(fs, path, mode) {
  if (!path || !MODES.includes(mode)) return false;
  try {
    fs.writeFileSync(path, JSON.stringify({ mode }));
    return true;
  } catch {
    return false;
  }
}

function closeAction({ remembered = '', setupOpen = false, quitting = false } = {}) {
  if (quitting) return 'none';
  if (setupOpen) return 'quit';
  if (MODES.includes(remembered)) return remembered;
  return 'ask';
}

module.exports = { CHOICE_FILE, MODES, choicePath, readChoice, writeChoice, closeAction };
