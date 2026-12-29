/* Guide highlight mode: a transparent click-through overlay marks a target on
   the real screen and never clicks, types or takes focus. These legs pin the
   window contract, the poll/expiry clock and the text-only renderer. */
import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');
const main = fs.readFileSync(path.join(root, 'main.js'), 'utf8');
const html = fs.readFileSync(path.join(root, 'app', 'guide.html'), 'utf8');
const js = fs.readFileSync(path.join(root, 'app', 'guide.js'), 'utf8');

test('the guide window is transparent, frameless and click-through', () => {
  const fn = main.slice(main.indexOf('function ensureGuideWindow'),
                        main.indexOf('function renderGuideNow'));
  assert.match(fn, /new BrowserWindow\(\{/);
  assert.match(fn, /frame:\s*false/);
  assert.match(fn, /transparent:\s*true/);
  assert.match(fn, /skipTaskbar:\s*true/);
  assert.match(fn, /alwaysOnTop:\s*true/);
  assert.match(fn, /focusable:\s*false/);
  assert.match(fn, /hasShadow:\s*false/);
  assert.match(fn, /setIgnoreMouseEvents\(true\)/);
  assert.match(fn, /loadURL\(`\$\{state\.base\}\/app\/guide\.html`\)/);
});

test('the guide overlay spans all displays and is excluded from capture', () => {
  const fn = main.slice(main.indexOf('function guideBounds'),
                        main.indexOf('function hideGuide'));
  assert.match(fn, /screen\.getAllDisplays\(\)/);
  assert.match(fn, /attachRendererDiagnostics\(win, 'guide'\)/);
  assert.match(fn, /protectFromCapture\(win\);/);
  assert.match(html, /pointer-events:\s*none/);
  assert.match(html, /background:\s*transparent/);
});

test('the shell polls /api/guide/active and renders new events', () => {
  const fn = main.slice(main.indexOf('const GUIDE_POLL_MS'),
                        main.indexOf('// Ask the operator where the product is.'));
  assert.match(fn, /const GUIDE_POLL_MS = 350;/);
  assert.match(fn, /\/api\/guide\/active/);
  assert.match(fn, /cache: 'no-store'/);
  assert.match(fn, /setInterval\(/);
  assert.match(fn, /window\.renderGuide\(\$\{payload\}\)/);
  assert.match(fn, /win\.showInactive\(\)/);
  assert.match(fn, /setTimeout\(\(\) => hideGuide\(\), ttlMs \+ 150\)/);
  assert.match(fn, /win\.hide\(\)/);
  assert.match(main, /startGuideWatch\(\);/);
  assert.match(main, /clearInterval\(state\.guideTimer\)/);
});

test('the renderer draws box/point percentages with text-only labels', () => {
  assert.match(js, /window\.renderGuide = renderGuide/);
  assert.match(js, /ev\.kind !== 'box' && ev\.kind !== 'point'/);
  assert.match(js, /toFixed\(4\) \+ '%'/);
  assert.match(js, /el\.style\.left = pct\(ev\.box\.x\)/);
  assert.match(js, /el\.style\.width = pct\(ev\.box\.w\)/);
  assert.match(js, /tag\.textContent = label\.slice\(0, 80\)/);
  assert.doesNotMatch(js, /innerHTML/);
  const pkg = JSON.parse(fs.readFileSync(path.join(root, 'package.json'), 'utf8'));
  assert.ok((pkg.build?.files || []).includes('app/**'));
});
