'use strict';
// Read credential slots from the product's secrets.env, including the
// optional E2 encrypted-at-rest form (CKX "SAFE" container, format v2/v3,
// PBKDF2-SHA256 + AES-256-GCM). Plain files stay byte-for-byte the historical
// read; an encrypted store is decrypted in memory through the same
// out-of-tree passphrase file the console uses.
//
// Nothing here logs or returns a value to a caller that does not need it:
// the exported helpers return only the requested slot (or null) and a status
// for the caller's fail-closed decision.

const crypto = require('crypto');
const os = require('os');
const path = require('path');

const MAGIC = Buffer.from('SAFE', 'latin1');
const PASS_ENV = 'AIDOG_SECRETS_PASSPHRASE_FILE';

function passphrasePath(env) {
  const override = String((env && env[PASS_ENV]) || '').trim();
  if (override) return override;
  return path.join(os.homedir(), '.config', 'aidog', 'secrets.passphrase');
}

// The console refuses a group/other-readable passphrase file on POSIX; mirror
// that rule so an over-shared key never silently powers the desktop probe.
function readPassphrase(env, fsLike) {
  const f = fsLike || require('fs');
  try {
    const p = passphrasePath(env);
    if (process.platform !== 'win32' && typeof f.statSync === 'function') {
      const st = f.statSync(p);
      if (st && typeof st.mode === 'number' && (st.mode & 0o077) !== 0) return null;
    }
    const raw = f.readFileSync(p, 'utf8');
    const pw = String(raw == null ? '' : raw).trim();
    return pw || null;
  } catch (e) {
    return null;
  }
}

/** Decrypt one CKX SAFE v2/v3 buffer in memory; null on any failure. */
function decryptCkx(buffer, password) {
  try {
    const buf = Buffer.isBuffer(buffer) ? buffer : Buffer.from(buffer);
    if (!password || buf.length < 37) return null;
    if (!buf.subarray(0, 4).equals(MAGIC)) return null;
    const version = buf[4];
    if (version !== 2 && version !== 3) return null;
    const iterations = buf.readUInt32LE(5);
    if (!Number.isFinite(iterations) || iterations < 1 || iterations > 5000000) return null;
    const salt = buf.subarray(9, 25);
    const iv = buf.subarray(25, 37);
    let offset = 37;
    if (version === 3) {
      if (buf.length < 41) return null;
      const metaLen = buf.readUInt32LE(37);
      offset = 41 + metaLen;
      if (offset > buf.length - 16) return null;
    }
    if (buf.length - offset < 16) return null;
    const ciphertext = buf.subarray(offset, buf.length - 16);
    const tag = buf.subarray(buf.length - 16);
    const keyMaterial = crypto.createHash('sha256')
      .update(String(password), 'utf8').digest();
    const key = crypto.pbkdf2Sync(keyMaterial, salt, iterations, 32, 'sha256');
    const decipher = crypto.createDecipheriv('aes-256-gcm', key, iv);
    decipher.setAuthTag(tag);
    return Buffer.concat([decipher.update(ciphertext), decipher.final()]);
  } catch (e) {
    return null;
  }
}

/** Parse an own-line `KEY=<non-whitespace...>` from env text. */
function parseEnvSlot(text, key) {
  if (!text || !key) return null;
  const re = new RegExp('^' + String(key).replace(/[.*+?^${}()|[\]\\]/g, '\\$&') +
    '=(\\S[^\\r\\n]*)$', 'm');
  const m = re.exec(String(text));
  return m ? m[1].trim() : null;
}

/**
 * Inspect a secrets.env file.
 * -> { token, encrypted, locked } — `token` is only the requested slot.
 * encrypted + locked means the store is ciphertext we could not unlock, which
 * callers with a security decision must treat as unverified (fail-closed).
 */
function inspectWebToken(repo, env, fsLike) {
  const f = fsLike || require('fs');
  const e = env || {};
  const prof = String(e.AIDOG_PROFILE || '').trim();
  let file;
  if (prof) {
    if (!/^[a-z0-9][a-z0-9_-]{0,31}$/.test(prof)) {
      return { token: null, encrypted: false, locked: false };
    }
    const root = String(e.AIDOG_PROFILES_DIR || '').trim() ||
      path.join(repo, 'profiles');
    file = path.join(root, prof, 'secrets.env');
  } else {
    file = path.join(repo, 'secrets.env');
  }
  let raw;
  try {
    raw = f.readFileSync(file);
  } catch (err) {
    return { token: null, encrypted: false, locked: false };
  }
  const buf = Buffer.isBuffer(raw) ? raw : Buffer.from(String(raw), 'utf8');
  const encrypted = buf.length >= 4 && buf.subarray(0, 4).equals(MAGIC);
  let text;
  if (encrypted) {
    const pw = readPassphrase(e, f);
    if (!pw) return { token: null, encrypted: true, locked: true };
    const plain = decryptCkx(buf, pw);
    if (plain === null) return { token: null, encrypted: true, locked: true };
    text = plain.toString('utf8');
  } else {
    text = buf.toString('utf8');
  }
  return { token: parseEnvSlot(text, 'WEB_TOKEN'), encrypted, locked: false };
}

function readWebTokenFile(repo, env, fsLike) {
  return inspectWebToken(repo, env, fsLike).token;
}

module.exports = {
  passphrasePath,
  readPassphrase,
  decryptCkx,
  parseEnvSlot,
  inspectWebToken,
  readWebTokenFile,
};
