/* Takeover compaction: the console hides into the takeover control bar and
   restores afterwards; the redundant assist HUD badge is suppressed. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const main = fs.readFileSync(path.join(root, 'main.js'), 'utf8');
const js = fs.readFileSync(path.join(root, 'app', 'takeover.js'), 'utf8');

test('assist-enter hides the main window without showing HUD during takeover', () => {
  const fn = main.slice(main.indexOf("ipcMain.handle('shell:assist-enter'"),
                        main.indexOf("ipcMain.handle('shell:assist-exit'"));
  assert.match(fn, /takeoverActive/);
  assert.match(fn, /state\.assistHudShown = false/);
  assert.match(fn, /mainWin\.hide\(\)/);
  assert.match(fn, /createHudWindow/);
});

test('takeover state hides an already-visible assist HUD and restore exits', () => {
  const fn = main.slice(main.indexOf('function applyTakeoverState'),
                        main.indexOf('// Guide highlight overlay'));
  assert.match(fn, /state\.assistMode/);
  assert.match(fn, /hudWin\.hide\(\)/);
  assert.match(fn, /assistHudShown = false/);
  const exit = main.slice(main.indexOf("ipcMain.handle('shell:assist-exit'"),
                          main.indexOf('Car HUB-18'));
  assert.match(exit, /openConsole\(\)/);
  assert.match(exit, /assist:off/);
});

test('takeover target ring maps normalized primary coordinates into display union', () => {
  assert.match(js, /state\.display/);
  assert.match(js, /lay\.primary\.x - lay\.union\.x/);
  assert.match(js, /toTarget/);
});
