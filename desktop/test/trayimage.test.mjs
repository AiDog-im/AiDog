/* Car HUB-15: the status area gets a small dog, and the progress bar stops
 * being chatty. Both defects are size/spacing mistakes that no Electron window
 * is needed to prove.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { trayImage, traySize, BAR_SIZE } = require('../trayimage.js');
const { coalesce } = require('../coalesce.js');

/** A nativeImage stand-in that records what the tray helper asks of it. */
function fakeNativeImage(sourceSize = 128) {
  const calls = { fromPath: [], resized: [], representations: [] };
  return {
    calls,
    createFromPath(p) {
      calls.fromPath.push(p);
      const base = {
        size: { width: sourceSize, height: sourceSize },
        resize(opts) {
          calls.resized.push({ ...opts, from: { width: sourceSize, height: sourceSize } });
          const w = opts.width;
          return {
            size: { width: w, height: w },
            toPNG: () => Buffer.from(`png:${w}`),
            addRepresentation(rep) {
              calls.representations.push(rep);
            },
          };
        },
      };
      return base;
    },
  };
}

test('a mac menu bar icon is 18pt, not the 128px source', () => {
  assert.equal(traySize('darwin'), 18);
  assert.equal(traySize('win32'), 16);
  assert.equal(traySize('linux'), 22);
  assert.equal(traySize('freebsd'), 22, 'unknown platforms still get a bar-sized image');
  assert.deepEqual(Object.keys(BAR_SIZE).sort(), ['darwin', 'linux', 'win32']);
});

test('the tray image is resized to the bar, with a 2x representation', () => {
  const nativeImage = fakeNativeImage(128);
  const img = trayImage({ platform: 'darwin', nativeImage, source: '/app/assets/tray.png' });

  assert.deepEqual(nativeImage.calls.fromPath, ['/app/assets/tray.png']);
  // The defect: the raw 128px image reached the menu bar. Every resize must
  // therefore be bar-sized.
  assert.deepEqual(nativeImage.calls.resized.map((r) => r.width), [18, 36]);
  assert.ok(nativeImage.calls.resized.every((r) => r.width === r.height), 'square');
  assert.ok(nativeImage.calls.resized.every((r) => r.quality === 'best'));
  assert.equal(img.size.width, 18, 'the image handed to Tray is bar-sized');

  assert.equal(nativeImage.calls.representations.length, 1);
  const rep = nativeImage.calls.representations[0];
  assert.equal(rep.scaleFactor, 2);
  assert.equal(rep.buffer.toString(), 'png:36', 'the retina rep is the 2x resize');
});

test('windows and linux trays are sized for their own status area', () => {
  for (const [platform, want] of [['win32', 16], ['linux', 22]]) {
    const nativeImage = fakeNativeImage(128);
    const img = trayImage({ platform, nativeImage, source: 'tray.png' });
    assert.equal(img.size.width, want, platform);
    assert.deepEqual(nativeImage.calls.resized.map((r) => r.width), [want, want * 2], platform);
  }
});

test('progress is coalesced: many chunks, one delivery, newest wins', async () => {
  const got = [];
  const push = coalesce((p) => got.push(p), 20);
  for (const n of [1, 2, 3, 4, 5]) push({ stage: 'download-bytes', bytes: n });
  assert.equal(got.length, 0, 'nothing is delivered synchronously');
  await new Promise((r) => setTimeout(r, 60));
  assert.deepEqual(got, [{ stage: 'download-bytes', bytes: 5 }]);
});

test('a stage change is delivered at once, never queued behind bytes', async () => {
  const got = [];
  const push = coalesce((p) => got.push(p), 50);
  push({ stage: 'download-bytes', bytes: 10 });
  push({ stage: 'unpack' });
  push.flush({ stage: 'unpack' });
  assert.deepEqual(got, [{ stage: 'unpack' }]);
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(got.length, 1, 'the flushed payload is not delivered twice');
});

test('flushing with nothing pending is silent, and a flush beats a pending tick', async () => {
  const got = [];
  const push = coalesce((p) => got.push(p), 50);
  push.flush();
  assert.deepEqual(got, []);
  push({ stage: 'download-bytes', bytes: 1 });
  push.flush({ stage: 'done' });
  assert.deepEqual(got, [{ stage: 'done' }]);
  await new Promise((r) => setTimeout(r, 80));
  assert.equal(got.length, 1);
});

test('the tray source is the keyed glyph, and the glyph really has alpha', () => {
  const fs = require('node:fs');
  const path = require('node:path');
  const root = path.join(import.meta.dirname, '..');

  // The window must hand the tray the keyed glyph, not the ruled page-white
  // PNG: an opaque square becomes a white tile on a dark menu bar.
  const main = fs.readFileSync(path.join(root, 'main.js'), 'utf8');
  const trayCall = main.slice(main.indexOf('function createTray'));
  assert.ok(trayCall.includes("'tray-glyph.png'"), 'createTray must use the glyph');
  assert.ok(!/tray\.png'/.test(trayCall.slice(0, 600)), 'createTray must not use the raw file');

  const glyph = fs.readFileSync(path.join(root, 'assets', 'tray-glyph.png'));
  assert.equal(glyph.slice(1, 4).toString(), 'PNG');
  const width = glyph.readUInt32BE(16);
  const height = glyph.readUInt32BE(20);
  const bitDepth = glyph[24];
  const colorType = glyph[25];
  assert.deepEqual([width, height], [128, 128], 'the glyph is the mark, cropped and squared');
  assert.equal(bitDepth, 8);
  assert.equal(colorType, 6, 'RGBA -- an alpha channel is the whole point');
  assert.ok(glyph.length > 2048, 'a blank icon would be far smaller than the artwork');
});

test('the window re-opens after each delivery', async () => {
  const got = [];
  const push = coalesce((p) => got.push(p), 10);
  push(1);
  await new Promise((r) => setTimeout(r, 30));
  push(2);
  await new Promise((r) => setTimeout(r, 30));
  assert.deepEqual(got, [1, 2], 'a later push is not swallowed by the earlier timer');
});
