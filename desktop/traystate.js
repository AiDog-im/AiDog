/* Tray status text for takeover state (SSOT Phase C E-SKY-5). */
const LABELS = {
  idle: 'AiDog',
  running: 'AiDog - working on your computer',
  paused: 'AiDog - paused, your turn',
  failed: 'AiDog - needs attention',
  blocked: 'AiDog - stopped for safety',
  unverified: 'AiDog - result not confirmed',
  done: 'AiDog',
  cancelled: 'AiDog',
  unverified_unused: 'AiDog',
};

function labelFor(status) {
  const s = String(status || 'idle');
  return LABELS[s] || LABELS.idle;
}

function titleFor(status, active) {
  if (!active) return '';
  return String(status) === 'paused' ? '||' : '*';
}

module.exports = { LABELS, labelFor, titleFor };
