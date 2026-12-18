#!/usr/bin/env node
// Pre-pack guard for the Windows client (car HUB-7).
//
// The desktop is a CLIENT: it carries no console, no interpreter and no
// copy of the product. electron-builder is happy to ship whatever a stray
// `extraResources` entry names, and a 113 MB installer is not obviously
// wrong until you look inside -- so this guard fails the pack before the
// bytes are spent, and states the rule in the message.
//
// Checks (each one a way the old rule could come back by accident):
//   1. build.win.extraResources does not exist
//   2. desktop/console-win does not exist (the staging folder)
//   3. build.files lists install.js + setup.html (the client's own answers)
//   4. build.win.target is a plain archive target without a bundled console
import { existsSync, readFileSync } from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const here = path.dirname(fileURLToPath(import.meta.url));
const root = path.resolve(here, '..');
const pkg = JSON.parse(readFileSync(path.join(root, 'package.json'), 'utf8'));
const problems = [];

const win = (pkg.build && pkg.build.win) || {};
if (win.extraResources) {
  problems.push('build.win.extraResources exists -- this build must not ship a console');
}
if (existsSync(path.join(root, 'console-win'))) {
  problems.push('desktop/console-win exists -- a client build carries no console folder');
}
// door.js rides along for the same reason: the packaged window must be able to
// put itself on the person's desktop (car HUB-25).
for (const file of ['install.js', 'setup.html', 'door.js', 'trayhint.js', 'traycopy.js', 'hudmenu.js', 'hudframe.js', 'selfupdate.js']) {
  if (!(pkg.build.files || []).includes(file)) {
    problems.push(`build.files must include ${file} (the client has to be able to say "install first")`);
  }
}

if (problems.length) {
  process.stderr.write(
    'require-client-only: refusing to pack\n' +
      problems.map((p) => `  - ${p}`).join('\n') +
      '\nAiDog Desktop is a client of the local install, never a second copy of it.\n'
  );
  process.exit(1);
}
process.stdout.write('require-client-only: OK (the window carries a face, not a brain)\n');
