'use strict';
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const resident = require('../resident.js');

test('resident: Windows stable exe path is under LOCALAPPDATA Programs', () => {
  const p = resident.pathsFor({
    platform: 'win32',
    env: { LOCALAPPDATA: 'C:/Users/ada/AppData/Local' },
    home: 'C:/Users/ada',
  });
  assert.equal(p.exe, 'C:\\Users\\ada\\AppData\\Local\\Programs\\AiDog Desktop\\AiDogDesktop.exe');
  assert.equal(p.version, 'C:\\Users\\ada\\AppData\\Local\\Programs\\AiDog Desktop\\version.txt');
  assert.equal(resident.pathsFor({ platform: 'darwin', env: {}, home: '/Users/a' }).exe, '');
});

test('resident: first launch from a versioned download installs and restarts', () => {
  const paths = { dir: '/tmp/x', exe: '/tmp/x/AiDogDesktop.exe', version: '/tmp/x/version.txt' };
  const fsFake = { existsSync: () => false };
  const plan = resident.planBootstrap({
    platform: 'win32', isPackaged: true, version: '0.5.213',
    portableFile: 'C:/Users/ada/Downloads/aidog-desktop-0.5.213-win-x64.exe',
    paths, fs: fsFake,
  });
  assert.equal(plan.action, 'install-and-restart');
  assert.equal(plan.version, '0.5.213');
  assert.match(plan.source, /aidog-desktop-0\.5\.213-win-x64\.exe$/);
});

test('resident: older versioned download never downgrades the newer resident', () => {
  const paths = { dir: '/tmp/x', exe: '/tmp/x/AiDogDesktop.exe', version: '/tmp/x/version.txt' };
  const fsFake = {
    existsSync: () => true,
    readFileSync: () => '0.5.214\n',
  };
  const old = resident.planBootstrap({
    platform: 'win32', isPackaged: true, version: '0.5.213',
    portableFile: 'C:/Downloads/aidog-desktop-0.5.213-win-x64.exe',
    paths, fs: fsFake,
  });
  assert.equal(old.action, 'restart-resident');
  const equal = resident.planBootstrap({
    platform: 'win32', isPackaged: true, version: '0.5.214',
    portableFile: 'C:/Downloads/aidog-desktop-0.5.214-win-x64.exe',
    paths, fs: fsFake,
  });
  assert.equal(equal.action, 'restart-resident');
  const newer = resident.planBootstrap({
    platform: 'win32', isPackaged: true, version: '0.5.215',
    portableFile: 'C:/Downloads/aidog-desktop-0.5.215-win-x64.exe',
    paths, fs: fsFake,
  });
  assert.equal(newer.action, 'install-and-restart');
});

test('resident: launching the stable exe runs in place', () => {
  const paths = { dir: '/tmp/x', exe: 'C:/Programs/AiDogDesktop.exe', version: '/tmp/x/version.txt' };
  const plan = resident.planBootstrap({
    platform: 'win32', isPackaged: true, version: '0.5.214',
    portableFile: 'c:\\programs\\aidogdesktop.exe',
    paths, fs: { existsSync: () => true },
  });
  assert.equal(plan.action, 'run-here');
  assert.equal(plan.syncVersion, true);
});

test('resident: dev run / non-Windows stays in place', () => {
  assert.equal(resident.planBootstrap({
    platform: 'win32', isPackaged: false, version: '0.5.214',
    execPath: '/tmp/electron', paths: { exe: '/tmp/x' }, fs: {},
  }).action, 'run-here');
  assert.equal(resident.planBootstrap({
    platform: 'darwin', isPackaged: true, version: '0.5.214',
    execPath: '/Applications/AiDog.app', paths: null, fs: {},
  }).action, 'run-here');
});

test('resident: install copies bytes atomically and writes the version file', () => {
  const dir = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-resident-'));
  try {
    const src = path.join(dir, 'aidog-desktop-0.5.213-win-x64.exe');
    fs.writeFileSync(src, 'NEW-EXE-BYTES');
    const paths = {
      dir: path.join(dir, 'Programs', 'AiDog Desktop'),
      exe: path.join(dir, 'Programs', 'AiDog Desktop', 'AiDogDesktop.exe'),
      version: path.join(dir, 'Programs', 'AiDog Desktop', 'version.txt'),
    };
    const out = resident.installResident({ source: src, paths, version: '0.5.213', fs });
    assert.equal(out.version, '0.5.213');
    assert.equal(fs.readFileSync(paths.exe, 'utf8'), 'NEW-EXE-BYTES');
    assert.equal(fs.readFileSync(paths.version, 'utf8').trim(), '0.5.213');
    assert.equal(fs.readFileSync(src, 'utf8'), 'NEW-EXE-BYTES');
    // A second update replaces the stable exe in place and cleans backups.
    const src2 = path.join(dir, 'aidog-desktop-0.5.214-win-x64.exe');
    fs.writeFileSync(src2, 'NEWER-BYTES');
    resident.installResident({ source: src2, paths, version: '0.5.214', fs });
    assert.equal(fs.readFileSync(paths.exe, 'utf8'), 'NEWER-BYTES');
    assert.equal(fs.readFileSync(paths.version, 'utf8').trim(), '0.5.214');
    const leftovers = fs.readdirSync(paths.dir).filter((n) => /\.(old|new)-/.test(n));
    assert.deepEqual(leftovers, []);
  } finally {
    fs.rmSync(dir, { recursive: true, force: true });
  }
});
