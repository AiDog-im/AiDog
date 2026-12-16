/* Car HUB-27: the window that does not go away explains itself — once.
 *
 * Closing the everyday window hides it to the tray. That is right for a
 * companion and wrong for a person who has never met it: they click X, the
 * window vanishes, and from their side the app quit or broke. The hint is the
 * smallest possible fix, which means the interesting part is how little it may
 * do: once, never in a selftest, never on a platform that cannot show it, and
 * never as a modal dialog.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const {
  HINT_FILE, HINT_TITLE, HINT_BODY, hintPath, shouldTell, askedBefore, markAsked,
} = require('../trayhint.js');

function fakeFs(files = {}, { readThrows = false, writeThrows = false } = {}) {
  const store = new Map(Object.entries(files));
  return {
    store,
    readFileSync: (p) => {
      if (readThrows) throw new Error('ENOENT');
      if (!store.has(p)) throw new Error('ENOENT');
      return store.get(p);
    },
    writeFileSync: (p, body) => {
      if (writeThrows) throw new Error('EROFS');
      store.set(p, body);
    },
  };
}

test('the flag lives in the app own userData and says nothing else', () => {
  assert.equal(hintPath('/home/ada/.config/aidog-desktop'), `/home/ada/.config/aidog-desktop/${HINT_FILE}`);
  assert.equal(hintPath('/home/ada/.config/aidog-desktop/'), `/home/ada/.config/aidog-desktop/${HINT_FILE}`);
  assert.equal(hintPath(''), '');
  assert.equal(HINT_FILE, 'tray-hint.json');
});

test('the sentence names the tray, the way back and the way out', () => {
  assert.match(HINT_BODY, /tray/);
  assert.match(HINT_BODY, /Click the dog/);
  assert.match(HINT_BODY, /quit/i);
  assert.ok(HINT_BODY.length < 240, 'one notification body, not an essay');
  assert.equal(HINT_TITLE, "I'm AiDog");
});

test('told once, never twice', () => {
  assert.equal(shouldTell({ askedBefore: false, supported: true }), true);
  assert.equal(shouldTell({ askedBefore: true, supported: true }), false);
  assert.equal(shouldTell({ askedBefore: false, selftest: true, supported: true }), false);
  assert.equal(shouldTell({ askedBefore: false, supported: false }), false);
  // a missing answer is not a reason to stay silent
  assert.equal(shouldTell({}), true);
  // and a truthy non-boolean is not "already asked"
  assert.equal(shouldTell({ askedBefore: 1, supported: true }), true);
});

test('the flag round-trips, and a hostile file reads as not-asked', () => {
  const fs = fakeFs({});
  const p = hintPath('/tmp/ud');
  assert.equal(askedBefore(fs, p), false);
  assert.equal(markAsked(fs, p), true);
  assert.equal(askedBefore(fs, p), true);
  assert.deepEqual(JSON.parse(fs.store.get(p)), { asked: true });

  for (const junk of ['{"asked":"yes"}', '{"asked":1}', 'not json', '[]', 'null', '{"asked":false}']) {
    assert.equal(askedBefore(fakeFs({ [p]: junk }), p), false, junk);
  }
});

test('an unreadable or read-only folder never breaks a close', () => {
  const p = hintPath('/tmp/ud');
  assert.equal(askedBefore(fakeFs({}, { readThrows: true }), p), false);
  assert.equal(markAsked(fakeFs({}, { writeThrows: true }), p), false);
});
