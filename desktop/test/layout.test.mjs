/* Car HUB-19: the window's layout is decided by one function, so it gets a
   test instead of an Electron launch. The owner's ask (2026-12-15) was "let me
   choose the layout from the console too" -- every leg below is a way that
   promise fails if the two memories are allowed to disagree. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { MODES, DEFAULT_MODE, valid, resolve, shouldFollow } =
  require('../app/layout.js');

test('the four layouts are the server\u2019s closed set', () => {
  assert.deepEqual(MODES, ['presence', 'cockpit', 'deck', 'studio']);
  assert.equal(DEFAULT_MODE, 'presence');
  for (const mode of MODES) assert.equal(valid(mode), true);
});

test('only a real layout word counts as a choice', () => {
  for (const bad of ['', 'Deck', 'flying', ' preset ', null, undefined, 0, 4,
                     {}, ['deck'], true]) {
    assert.equal(valid(bad), false, JSON.stringify(bad));
  }
});

test('a valid server word wins over this machine\u2019s last launch', () => {
  // The console is the shared answer: a person who chose a layout there must
  // not be overruled by a leftover localStorage value from last week.
  assert.equal(resolve('cockpit', 'studio'), 'studio');
  assert.equal(resolve('', 'deck'), 'deck');
  assert.equal(resolve(null, 'cockpit'), 'cockpit');
});

test('without a server word the window still opens where it was', () => {
  // A window whose server is unreachable keeps the layout it last showed.
  assert.equal(resolve('deck', undefined), 'deck');
  assert.equal(resolve('studio', ''), 'studio');
  assert.equal(resolve('deck', null), 'deck');
});

test('a typo in either place is ignored, never repaired by guessing', () => {
  // The server refuses typos; a stale localStorage word from an older build
  // must not resurrect a layout that no longer exists.
  assert.equal(resolve('flying', 'Deck'), DEFAULT_MODE);
  assert.equal(resolve('deck', 'flying'), 'deck');
  assert.equal(resolve(undefined, undefined), DEFAULT_MODE);
});

test('a running window follows only a valid word that is a change', () => {
  assert.equal(shouldFollow('presence', 'deck'), true);
  assert.equal(shouldFollow('deck', 'deck'), false);      // no repaint for nothing
  assert.equal(shouldFollow('deck', 'flying'), false);    // never a word it invented
  assert.equal(shouldFollow('deck', undefined), false);
  assert.equal(shouldFollow('deck', null), false);
  // ...and every layout the person can pick is one the window can follow.
  for (const mode of MODES) {
    assert.equal(shouldFollow('presence', mode), mode !== 'presence');
  }
});
