'use strict';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const og = require('../oldguard.js');

test('oldguard: only pre-0.5.213 versions are legacy', () => {
  assert.equal(og.isLegacy('0.5.212'), true);
  assert.equal(og.isLegacy('0.5.200'), true);
  assert.equal(og.isLegacy('0.5.213'), false);
  assert.equal(og.isLegacy('0.5.214'), false);
  assert.equal(og.isLegacy(''), false);
  assert.equal(og.isLegacy('junk'), false);
  assert.equal(og.assetVersion('aidog-desktop-0.5.212-win-x64.exe'), '0.5.212');
  assert.equal(og.assetVersion('aidog-desktop-0.5.214-mac-arm64.zip'), '');
});

test('oldguard: Windows listing finds legacy assets only, never self or current', () => {
  const json = JSON.stringify([
    { ProcessId: 10, Name: 'aidog-desktop-0.5.212-win-x64.exe', CommandLine: 'x' },
    { ProcessId: 11, Name: 'aidog-desktop-0.5.214-win-x64.exe', CommandLine: 'x' },
    { ProcessId: 12, Name: 'AiDogDesktop.exe', CommandLine: 'x' },
    { ProcessId: 13, Name: 'aidog-desktop-0.5.211-win-x64.exe', CommandLine: 'x' },
  ]);
  const rows = og.parsePsJson(json);
  const targets = og.legacyWindowsTargets(rows, 13);
  assert.deepEqual(targets.map((t) => t.pid), [10]);
  assert.equal(targets[0].version, '0.5.212');
  // A single object (PowerShell when one match) is accepted too.
  assert.equal(og.parsePsJson('{"ProcessId":5,"Name":"aidog-desktop-0.5.210-win-x64.exe"}').length, 1);
  assert.deepEqual(og.parsePsJson('not json'), []);
});

test('oldguard: macOS bundles compare Info.plist versions and skip current pid', () => {
  const ps = [
    '101 /Applications/AiDog Desktop.app/Contents/MacOS/AiDog Desktop --x',
    '102 /Users/a/Applications/AiDog Desktop-0.5.212-backup.app/Contents/MacOS/AiDog Desktop',
    '103 /Users/a/Applications/AiDog Desktop copies/AiDog Desktop.app/Contents/MacOS/AiDog Desktop',
    '104 /bin/zsh -c echo',
  ].join('\n');
  const rows = og.parsePsOutput(ps);
  assert.equal(rows.length, 4);
  assert.equal(og.macBundleFromCommand(rows[0].command), '/Applications/AiDog Desktop.app');
  const versions = {
    '/Applications/AiDog Desktop.app': '0.5.214',
    '/Users/a/Applications/AiDog Desktop-0.5.212-backup.app': '0.5.212',
    '/Users/a/Applications/AiDog Desktop copies/AiDog Desktop.app': '0.5.211',
  };
  const out = og.legacyMacTargets(rows, versions, 999);
  assert.deepEqual(out.map((t) => t.pid), [102, 103]);
  assert.deepEqual(og.legacyMacTargets(rows, { '/Applications/AiDog Desktop.app': '0.5.212' }, 101).map((t) => t.pid), []);
  const plist = '<plist><dict><key>CFBundleShortVersionString</key><string>0.5.212</string></dict></plist>';
  assert.equal(og.plistVersion(plist), '0.5.212');
  assert.equal(og.backupAppVersion('AiDog Desktop-0.5.210-backup.app'), '0.5.210');
});

test('oldguard: cleanup removes only our legacy backup artifacts', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-oldguard-'));
  try {
    const apps = path.join(dir, 'Applications');
    fs.mkdirSync(path.join(apps, 'AiDog Desktop-0.5.210-backup.app'), { recursive: true });
    fs.mkdirSync(path.join(apps, 'AiDog Desktop-0.5.213-backup.app'), { recursive: true });
    fs.mkdirSync(path.join(apps, 'Other.app'), { recursive: true });
    const removed = og.cleanupArtifacts({ platform: 'darwin', home: dir, fs });
    assert.equal(removed.length, 1);
    assert.equal(fs.existsSync(path.join(apps, 'AiDog Desktop-0.5.210-backup.app')), false);
    assert.equal(fs.existsSync(path.join(apps, 'AiDog Desktop-0.5.213-backup.app')), true);
    assert.equal(fs.existsSync(path.join(apps, 'Other.app')), true);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});

test('oldguard: Windows cleanup removes resident temp leftovers only', () => {
  const local = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-oldguard-win-'));
  try {
    const d = path.join(local, 'Programs', 'AiDog Desktop');
    fs.mkdirSync(d, { recursive: true });
    fs.writeFileSync(path.join(d, 'AiDogDesktop.exe.old-1-2'), 'x');
    fs.writeFileSync(path.join(d, 'AiDogDesktop.exe.new-1-2'), 'x');
    fs.writeFileSync(path.join(d, 'AiDogDesktop.exe'), 'keep');
    fs.writeFileSync(path.join(d, 'version.txt'), '0.5.214');
    const removed = og.cleanupArtifacts({ platform: 'win32', localAppData: local, fs });
    assert.equal(removed.length, 2);
    assert.equal(fs.existsSync(path.join(d, 'AiDogDesktop.exe')), true);
    assert.equal(fs.existsSync(path.join(d, 'version.txt')), true);
  } finally {
    fs.rmSync(local, { recursive: true, force: true });
  }
});
