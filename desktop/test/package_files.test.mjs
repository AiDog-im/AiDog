'use strict';
// Packaging guard: every local module the shell requires must be in build.files.
// (0.5.188 shipped a Desktop build whose main.js required hudframe.js while
// build.files forgot it; the app opened an error dialog on macOS instead of a window.)
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
const files = new Set(pkg.build?.files || []);

test('every local require in the shell entry files ships in build.files', () => {
  const missing = [];
  for (const rel of ['main.js', 'preload.js', 'supervisor.js', 'install.js', 'fetch.js', 'selfupdate.js']) {
    const src = fs.readFileSync(path.join(root, rel), 'utf8');
    for (const m of src.matchAll(/require\(['"](\.[^'"]+)['"]\)/g)) {
      const name = path.basename(m[1].endsWith('.js') ? m[1] : m[1] + '.js');
      if (!files.has(name)) missing.push(`${rel} -> ${name}`);
    }
  }
  assert.deepEqual(missing, []);
});

test('the packaged .js files listed in build.files exist beside package.json', () => {
  const absent = [...files]
    .filter((f) => f.endsWith('.js') && !f.includes('*'))
    .filter((f) => !fs.existsSync(path.join(root, f)));
  assert.deepEqual(absent, []);
});
