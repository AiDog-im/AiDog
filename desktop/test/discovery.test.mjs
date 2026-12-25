import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { discoverInstall, readRepoCache } = require('../install.js');

function makeRepo(root) {
  fs.mkdirSync(path.join(root, 'web'), { recursive: true });
  fs.writeFileSync(path.join(root, 'web', 'server.py'), '# product\n');
  fs.writeFileSync(path.join(root, 'VERSION'), '0.0.0-test\n');
}

test('discovery reads repo-cache.json when install.json is stale', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-disc-'));
  try {
    const repo = path.join(tmp, 'repo');
    makeRepo(repo);
    const userData = path.join(tmp, 'ud');
    fs.mkdirSync(userData);
    fs.writeFileSync(path.join(userData, 'install.json'), JSON.stringify({ dir: path.join(tmp, 'missing') }));
    fs.writeFileSync(path.join(userData, 'repo-cache.json'), JSON.stringify({ repo }));
    assert.equal(readRepoCache(userData, fs), repo);
    const hit = discoverInstall({
      env: {}, exeDir: path.join(tmp, 'empty-exe'), userData,
      home: path.join(tmp, 'empty-home'), platform: 'win32', fsLike: fs,
    });
    assert.equal(hit && hit.dir, repo);
    const programsRepo = path.join(tmp, 'localappdata', 'Programs', 'AiDog');
    makeRepo(programsRepo);
    const hitPrograms = discoverInstall({
      env: { LOCALAPPDATA: path.join(tmp, 'localappdata') },
      exeDir: '', userData: path.join(tmp, 'ud2'),
      home: path.join(tmp, 'empty-home2'), platform: 'win32', fsLike: fs,
    });
    assert.equal(hitPrograms && hitPrograms.dir, programsRepo);
    const appRepo = path.join(tmp, 'home-mac', 'Applications', 'AiDog');
    makeRepo(appRepo);
    const hitMac = discoverInstall({
      env: {}, exeDir: '', userData: path.join(tmp, 'ud3'),
      home: path.join(tmp, 'home-mac'), platform: 'darwin', fsLike: fs,
    });
    assert.equal(hitMac && hitMac.dir, appRepo);
  } finally { fs.rmSync(tmp, { recursive: true, force: true }); }
});

test('discovery walks from the original portable exe dir to the repo', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-port-'));
  try {
    const repo = path.join(tmp, 'imaidog');
    makeRepo(repo);
    const exeDir = path.join(repo, 'desktop', 'dist');
    fs.mkdirSync(exeDir, { recursive: true });
    const hit = discoverInstall({
      env: { PORTABLE_EXECUTABLE_FILE: path.join(exeDir, 'aidog-desktop.exe') },
      exeDir: path.join(tmp, 'temp-extract'), userData: path.join(tmp, 'ud'),
      home: path.join(tmp, 'home'), platform: 'win32', fsLike: fs,
    });
    assert.equal(hit && hit.dir, repo);
  } finally { fs.rmSync(tmp, { recursive: true, force: true }); }
});
