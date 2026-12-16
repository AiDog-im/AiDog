/* Car HUB-28: the tray speaks the console's language.
 *
 * The console is bilingual; the shell's tray menu was seven hard-coded English
 * labels, and the tray is exactly where the "still running, click the dog"
 * notification sends a person. So the PAGE resolves the words (one authority:
 * the locale packs) and the shell renders them. Everything worth testing is on
 * the shell's side of that boundary, which is a payload it did not build.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { DEFAULTS, KEYS, MAX_LABEL, label, trayCopy, translated } = require('../traycopy.js');

test('with nothing from the page the shell still has a menu', () => {
  for (const empty of [null, undefined, {}, 0, 'zh', []]) {
    const copy = trayCopy(empty);
    assert.deepEqual(copy, DEFAULTS, String(empty));
    assert.equal(translated(copy), false);
  }
  assert.equal(KEYS.length, 7);
});

test('a translated payload replaces every label it carries', () => {
  const zh = {
    app: '\u6253\u5f00 AiDog \u684c\u9762\u7a97\u53e3',
    console: '\u6253\u5f00\u63a7\u5236\u53f0',
    hud: 'HUD \u63a7\u4ef6',
    onTop: '\u59cb\u7ec8\u7f6e\u9876',
    shortcut: '\u5728\u684c\u9762\u653e\u4e00\u4e2a\u5feb\u6377\u65b9\u5f0f',
    autostart: '\u5f00\u673a\u65f6\u542f\u52a8',
    quit: '\u9000\u51fa',
  };
  const copy = trayCopy(zh);
  assert.deepEqual(copy, zh);
  assert.equal(translated(copy), true);
  // and one translated row is enough to count as translated
  assert.equal(translated({ quit: '\u9000\u51fa' }), true);
});

test('a blank, hostile or oversized label falls back instead of breaking a row', () => {
  assert.equal(label('', 'Quit'), 'Quit');
  assert.equal(label('   ', 'Quit'), 'Quit');
  assert.equal(label(null, 'Quit'), 'Quit');
  assert.equal(label(42, 'Quit'), 'Quit');
  assert.equal(label('two\nlines', 'Quit'), 'two lines', 'a menu item is one line');
  assert.equal(label('  padded\t\n out \u00a0', 'Quit'), 'padded out');
  assert.equal(label('x'.repeat(MAX_LABEL + 20), 'Quit').length, MAX_LABEL);
  const copy = trayCopy({ quit: '', app: '   ', console: 'two\nlines' });
  assert.equal(copy.quit, DEFAULTS.quit);
  assert.equal(copy.app, DEFAULTS.app);
  assert.equal(copy.console, 'two lines');
});

test('the label set is closed: a page cannot add a row to the shell menu', () => {
  const copy = trayCopy({ quit: 'Bye', openTerminal: 'Open a terminal', __proto__: 'x' });
  assert.deepEqual(Object.keys(copy).sort(), [...KEYS].sort());
  assert.equal('openTerminal' in copy, false);
  assert.equal(copy.quit, 'Bye');
  assert.equal(copy.hud, DEFAULTS.hud);
});

test('the English defaults are the labels the shell shipped with', () => {
  assert.equal(DEFAULTS.app, 'Open AiDog Desktop');
  assert.equal(DEFAULTS.hud, 'HUD controls');
  assert.equal(DEFAULTS.onTop, 'Always on top');
  assert.equal(DEFAULTS.quit, 'Quit');
  for (const v of Object.values(DEFAULTS)) {
    assert.ok(v.length > 0 && v.length <= MAX_LABEL, v);
    assert.ok(!/[\n\t]/.test(v), v);
  }
});
