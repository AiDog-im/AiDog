'use strict';
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const su = require('../selfupdate.js');

test('selfupdate: only a strictly newer version needs a shell update', () => {
  assert.equal(su.needsShellUpdate('0.5.189', '0.5.190'), true);
  assert.equal(su.needsShellUpdate('0.5.190', '0.5.190'), false);
  assert.equal(su.needsShellUpdate('0.5.190', '0.5.189'), false);
  assert.equal(su.needsShellUpdate('0.5.189', ''), false);
});

test('selfupdate: shell assets follow the published artifact names', () => {
  assert.equal(su.shellAsset('win32', 'x64', '0.5.190'),
    'aidog-desktop-0.5.190-win-x64.exe');
  assert.equal(su.shellAsset('darwin', 'arm64', '0.5.190'),
    'aidog-desktop-0.5.190-mac-arm64.zip');
  assert.equal(su.shellAsset('darwin', 'x64', '0.5.190'),
    'aidog-desktop-0.5.190-mac-x64.zip');
  assert.equal(su.shellAsset('linux', 'x64', '0.5.190'), '');
});

test('selfupdate: helper scripts carry quoted paths and the waiting pid', () => {
  const mac = su.macHelperScript({
    pid: 4242,
    target: "/Users/mac/Applications/AiDog's Desktop.app",
    newApp: '/tmp/new/AiDog Desktop.app',
  });
  assert.match(mac, /PID=4242/);
  assert.match(mac, /AiDog'\\''s Desktop\.app/);
  assert.match(mac, /ditto "\$NEW" "\$TARGET"/);
  const win = su.winHelperScript({
    pid: 99,
    target: "C:\\Users\\o'neil\\AiDog.exe",
    newExe: 'C:\\Temp\\new.exe',
  });
  assert.match(win, /Wait-Process -Id \$oldPid/);
  assert.match(win, /o''neil/);
  assert.match(win, /Start-Process -FilePath \$target/);
  assert.doesNotMatch(win, /Set-Content/);
  const ver = su.winHelperScript({
    pid: 99,
    target: 'C:\\Local\\AiDogDesktop.exe',
    newExe: 'C:\\Temp\\new.exe',
    versionFile: 'C:\\Local\\version.txt',
    version: '0.5.214',
  });
  assert.match(ver, /Set-Content -LiteralPath 'C:\\Local\\version\.txt' -Value '0\.5\.214'/);
});

test('selfupdate: macOS bundle path comes from the executable', () => {
  assert.equal(
    su.bundlePathFromExec('/Users/mac/Applications/AiDog Desktop.app/Contents/MacOS/AiDog Desktop'),
    '/Users/mac/Applications/AiDog Desktop.app');
});
