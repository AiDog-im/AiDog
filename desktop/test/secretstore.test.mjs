'use strict';
import test from 'node:test';
import assert from 'node:assert/strict';
import crypto from 'node:crypto';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const { decryptCkx, inspectWebToken, parseEnvSlot } = require('../secretstore.js');

function encryptV3(text, password, iterations = 1000) {
  const salt = crypto.randomBytes(16);
  const iv = crypto.randomBytes(12);
  const meta = Buffer.from(JSON.stringify({ ckx: '1', app: 'https://agent.local' }));
  const keyMaterial = crypto.createHash('sha256').update(password, 'utf8').digest();
  const key = crypto.pbkdf2Sync(keyMaterial, salt, iterations, 32, 'sha256');
  const cipher = crypto.createCipheriv('aes-256-gcm', key, iv);
  const ct = Buffer.concat([cipher.update(Buffer.from(text, 'utf8')), cipher.final()]);
  const tag = cipher.getAuthTag();
  const head = Buffer.alloc(41);
  head.write('SAFE', 0, 'latin1');
  head[4] = 3;
  head.writeUInt32LE(iterations, 5);
  salt.copy(head, 9);
  iv.copy(head, 25);
  head.writeUInt32LE(meta.length, 37);
  return Buffer.concat([head, meta, ct, tag]);
}

test('decryptCkx round-trips a SAFE v3 container', () => {
  const blob = encryptV3('WEB_TOKEN=enc-token-1\nA=x\n', 'pw-one');
  const out = decryptCkx(blob, 'pw-one');
  assert.ok(out);
  assert.equal(out.toString('utf8'), 'WEB_TOKEN=enc-token-1\nA=x\n');
  assert.equal(decryptCkx(blob, 'wrong-pw'), null);
});

test('parseEnvSlot keeps the own-line rule and ignores other lines', () => {
  assert.equal(parseEnvSlot('A=1\nWEB_TOKEN=abc def\n', 'WEB_TOKEN'), 'abc def');
  assert.equal(parseEnvSlot('XWEB_TOKEN=abc\n', 'WEB_TOKEN'), null);
  assert.equal(parseEnvSlot('WEB_TOKEN=\n', 'WEB_TOKEN'), null);
});

test('inspectWebToken unlocks an encrypted store through the passphrase file', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-secretstore-'));
  const oldPlatform = Object.getOwnPropertyDescriptor(process, 'platform');
  try {
    const store = encryptV3('WEB_TOKEN=fixture-token-9\n', 'secret-pass');
    fs.writeFileSync(path.join(tmp, 'secrets.env'), store);
    const passFile = path.join(tmp, 'pass');
    fs.writeFileSync(passFile, 'secret-pass\n', { mode: 0o600 });
    const info = inspectWebToken(tmp, { AIDOG_SECRETS_PASSPHRASE_FILE: passFile }, fs);
    assert.equal(info.encrypted, true);
    assert.equal(info.locked, false);
    assert.equal(info.token, 'fixture-token-9');
  } finally {
    if (oldPlatform) Object.defineProperty(process, 'platform', oldPlatform);
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('inspectWebToken locks an encrypted store when the passphrase is missing', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-secretstore-'));
  try {
    fs.writeFileSync(path.join(tmp, 'secrets.env'),
      encryptV3('WEB_TOKEN=nope\n', 'secret-pass'));
    const info = inspectWebToken(tmp,
      { AIDOG_SECRETS_PASSPHRASE_FILE: path.join(tmp, 'absent-pass') }, fs);
    assert.equal(info.encrypted, true);
    assert.equal(info.locked, true);
    assert.equal(info.token, null);
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});

test('inspectWebToken keeps the plain format byte-identical to the old reader', () => {
  const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'aidog-secretstore-'));
  try {
    fs.writeFileSync(path.join(tmp, 'secrets.env'), 'A=1\nWEB_TOKEN=plain-ok\n');
    const info = inspectWebToken(tmp, {}, fs);
    assert.equal(info.encrypted, false);
    assert.equal(info.locked, false);
    assert.equal(info.token, 'plain-ok');
  } finally {
    fs.rmSync(tmp, { recursive: true, force: true });
  }
});
