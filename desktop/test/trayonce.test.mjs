'use strict';
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { ensureTray } = require('../trayonce.js');

test('first call creates a tray and stores it on state', () => {
  const state = {};
  const tray = { isDestroyed: () => false };
  let calls = 0;
  const got = ensureTray(state, () => { calls += 1; return tray; });
  assert.equal(got, tray);
  assert.equal(state.tray, tray);
  assert.equal(calls, 1);
});

test('a retry reuses the live tray instead of adding a second icon', () => {
  const state = { tray: { isDestroyed: () => false } };
  let calls = 0;
  const got = ensureTray(state, () => { calls += 1; return { isDestroyed: () => false }; });
  assert.equal(got, state.tray);
  assert.equal(calls, 0);
});

test('a destroyed tray is replaced, and a create failure stores nothing', () => {
  const dead = { isDestroyed: () => true };
  const state = { tray: dead };
  const fresh = { isDestroyed: () => false };
  assert.equal(ensureTray(state, () => fresh), fresh);
  assert.equal(state.tray, fresh);
  const state2 = {};
  assert.equal(ensureTray(state2, () => null), null);
  assert.equal(state2.tray, undefined);
});

test('a tray without isDestroyed is treated as live (never leaks a second icon)', () => {
  const state = { tray: {} };
  let calls = 0;
  const got = ensureTray(state, () => { calls += 1; return {}; });
  assert.equal(got, state.tray);
  assert.equal(calls, 0);
});
