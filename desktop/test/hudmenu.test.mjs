'use strict';
// Car HUB-29: the HUD's right-click menu contract (page labels -> shell).
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { DEFAULTS, KEYS, hudMenuCopy, hudMenuState } = require('../hudmenu.js');

test('HUD menu labels fall back to English when the page sends nothing', () => {
  for (const empty of [null, undefined, {}, 0, 'zh']) {
    assert.deepEqual(hudMenuCopy(empty), DEFAULTS, String(empty));
  }
  assert.equal(KEYS.length, 8);
});

test('HUD menu labels are accepted and sanitized from the page', () => {
  const copy = hudMenuCopy({
    title: '  Display\nmode ',
    modeOpen: '',
    modeRest: 'Compact bar',
    modeDot: 'x'.repeat(80),
    autoHideLabel: 'Auto hide',
    dockTop: 'Top center',
    openConsole: 42,
    hideHud: 'Hide the HUD',
  });
  assert.equal(copy.title, 'Display mode');
  assert.equal(copy.modeOpen, DEFAULTS.modeOpen);
  assert.equal(copy.modeRest, 'Compact bar');
  assert.equal(copy.modeDot.length, 48);
  assert.equal(copy.autoHideLabel, 'Auto hide');
  assert.equal(copy.dockTop, 'Top center');
  assert.equal(copy.openConsole, DEFAULTS.openConsole);
  assert.equal(copy.hideHud, 'Hide the HUD');
});

test('HUD menu state keeps only the three known modes and a real flag', () => {
  assert.deepEqual(hudMenuState({ mode: 'dot', autoHide: true, anchor: 'top' }),
    { mode: 'dot', autoHide: true, dockTop: true });
  assert.deepEqual(hudMenuState({ mode: 'huge', autoHide: 'yes', anchor: 'left' }),
    { mode: 'rest', autoHide: false, dockTop: false });
  assert.deepEqual(hudMenuState(null), { mode: 'rest', autoHide: false, dockTop: false });
});
