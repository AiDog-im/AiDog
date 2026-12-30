/* SSOT Phase C E-SKY-5: first close asks tray/quit and remembers. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const tc = require('../traychoice.js');

function fakeFs() {
  const store = new Map();
  return {
    store,
    readFileSync: (p) => { if (!store.has(p)) throw new Error('ENOENT'); return store.get(p); },
    writeFileSync: (p, body) => { store.set(p, body); },
  };
}

test('choice path/file lives in userData and remembers tray or quit', () => {
  const fs = fakeFs();
  const p = tc.choicePath('/home/ada/.config/aidog-desktop/');
  assert.equal(p, `/home/ada/.config/aidog-desktop/${tc.CHOICE_FILE}`);
  assert.equal(tc.readChoice(fs, p), '');
  assert.equal(tc.writeChoice(fs, p, 'tray'), true);
  assert.equal(tc.readChoice(fs, p), 'tray');
  assert.equal(tc.writeChoice(fs, p, 'quit'), true);
  assert.equal(tc.readChoice(fs, p), 'quit');
  assert.equal(tc.writeChoice(fs, p, 'bogus'), false);
  fs.writeFileSync(p, 'not-json');
  assert.equal(tc.readChoice(fs, p), '');
});

test('close action asks once, then follows the remembered mode', () => {
  assert.equal(tc.closeAction({}), 'ask');
  assert.equal(tc.closeAction({ remembered: 'tray' }), 'tray');
  assert.equal(tc.closeAction({ remembered: 'quit' }), 'quit');
  assert.equal(tc.closeAction({ remembered: 'quit', setupOpen: true }), 'quit');
  assert.equal(tc.closeAction({ remembered: 'tray', quitting: true }), 'none');
});
