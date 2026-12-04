'use strict';
// The closing card the desktop shell ends a successful launch with.
//
// Same four lines, same wording, same order as the shell card every
// install path prints (deploy/install.sh `next_steps()` ready state and
// `aidog setup` -> deploy/aidog_setup.py `next_steps(rc=0)`): the exact
// console URL, the ONE thing to do first, where a bot is configured and
// how to check status. The HUB must not invent a second format, so the
// strings below are asserted against those two sources by
// tests/frontend_touch4.py (offline, no machine, no network).
//
// Pure Node (no Electron imports): required by main.js at boot and
// loadable by plain `node -e` in tests.

const FALLBACK_BASE = 'http://127.0.0.1:19167';

/**
 * The four card lines for an already-resolved console base URL.
 * `base` is what supervisor.js / repo.js resolved (env AIDOG_WEB_PORT >
 * <repo>/web/port.local > 19167) — never a hardcoded guess of our own.
 * Returns plain strings only: no credential ever enters this card.
 */
function nextStepsLines(base) {
  const url = String(base || FALLBACK_BASE);
  return [
    `console:   ${url}`,
    'first:     open the console and send one message in Chat',
    'bot:       Settings -> Telegram (token + allowlist) — or run:  aidog setup',
    'status:    aidog setup --check',
  ];
}

/** Print the card through the caller's own logger (main.js passes `log`,
 *  which is a no-op under --selftest, keeping that contract one line). */
function nextSteps(log, base) {
  for (const line of nextStepsLines(base)) log(line);
}

module.exports = { FALLBACK_BASE, nextStepsLines, nextSteps };
