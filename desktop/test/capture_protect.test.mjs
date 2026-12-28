/* P0: AiDog's own Electron windows must be excluded from desktop capture,
   otherwise a screenshot-driven computer-use loop can see and click itself. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const src = fs.readFileSync(new URL('../main.js', import.meta.url), 'utf8');

test('both desktop windows enable content protection', () => {
  assert.match(src, /function protectFromCapture\(win\)/);
  assert.match(src, /win\.setContentProtection\(true\)/);
  const calls = src.match(/protectFromCapture\(win\);/g) || [];
  assert.ok(calls.length >= 2, `expected >=2 calls, got ${calls.length}`);
});
