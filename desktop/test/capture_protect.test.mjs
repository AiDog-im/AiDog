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

test('Windows boots with software rendering and renderer failures are logged', () => {
  // White-window report (v0.5.233): on some Windows GPU stacks/remote
  // sessions Chromium paints nothing while the tray stays alive. The shell
  // opts out of hardware acceleration by default on win32 and records
  // renderer failures to the install's state/desktop.log.
  assert.match(src, /app\.disableHardwareAcceleration\(\)/);
  assert.match(src, /process\.platform === 'win32' && process\.env\.AIDOG_HW_ACCEL !== '1'/);
  assert.match(src, /function attachRendererDiagnostics\(win, which\)/);
  const diagCalls = src.match(/attachRendererDiagnostics\(win, '(?:main|hud)'\);/g) || [];
  assert.ok(diagCalls.length >= 2, `expected >=2 diagnostics hooks, got ${diagCalls.length}`);
  assert.match(src, /state', 'desktop\.log'/);
  assert.match(src, /render-process-gone/);
});
