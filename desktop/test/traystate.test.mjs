import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const require = createRequire(import.meta.url);
const ts = require('../traystate.js');

test('tray labels name running, paused, blocked and fallback idle', () => {
  assert.equal(ts.labelFor('running'), 'AiDog - working on your computer');
  assert.equal(ts.labelFor('paused'), 'AiDog - paused, your turn');
  assert.equal(ts.labelFor('blocked'), 'AiDog - stopped for safety');
  assert.equal(ts.labelFor('unknown-status'), 'AiDog');
  assert.equal(ts.labelFor(''), 'AiDog');
});

test('tray title marker only while active, paused uses two bars', () => {
  assert.equal(ts.titleFor('running', true), '*');
  assert.equal(ts.titleFor('paused', true), '||');
  assert.equal(ts.titleFor('running', false), '');
});
