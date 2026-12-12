import { test } from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { chromeOptions } = require('../chrome.js');

// Car HUB-11: one window, one frame. The owner opened the shipped build on
// both platforms and saw the same mistake from two sides — the page drew a
// title bar with macOS-coloured dots while the OS also drew its own. These
// legs lock the rule that replaced it: exactly one owner per window, chosen by
// the platform, and the renderer reserving (never painting) the system's
// lights where the system keeps them.

test('HUB-11: macOS hides the title bar but keeps the system traffic lights', () => {
  const opts = chromeOptions('darwin');
  assert.equal(opts.titleBarStyle, 'hiddenInset');
  assert.deepEqual(opts.trafficLightPosition, { x: 16, y: 13 });
  assert.equal(opts.frame, undefined, 'frame:false would remove the lights too');
});

test('HUB-11: Windows and Linux get no native frame at all', () => {
  for (const platform of ['win32', 'linux']) {
    const opts = chromeOptions(platform);
    assert.equal(opts.frame, false, platform);
    assert.equal(opts.titleBarStyle, undefined, platform);
  }
});

test('HUB-11: no platform asks for a native frame AND a page-drawn one', () => {
  for (const platform of ['darwin', 'win32', 'linux']) {
    const opts = chromeOptions(platform);
    assert.ok(
      !(opts.frame === undefined && opts.titleBarStyle === undefined),
      `${platform} must choose one owner`);
  }
});

test('HUB-11: the lights position sits inside the page row, not on top of the title', () => {
  const { trafficLightPosition: pos } = chromeOptions('darwin');
  const css = fs.readFileSync(
    path.join(import.meta.dirname, '..', 'app', 'app.css'), 'utf8');
  // The row is 38px tall and the light group ends at x=68, so the spacer the
  // page reserves must be at least that wide or the title would be covered.
  const spacer = css.match(/\.lights\s*\{[^}]*width:\s*(\d+)px/);
  assert.ok(spacer, '.lights must reserve a width');
  assert.ok(Number(spacer[1]) >= pos.x + 3 * 12 + 2 * 8,
    `spacer ${spacer && spacer[1]}px cannot hold the lights at x=${pos.x}`);
});
