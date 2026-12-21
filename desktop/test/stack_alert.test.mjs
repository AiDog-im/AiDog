/* STACK-2: the one-click recovery affordances are visible only while the
   local stack is not fully running. These legs pin the static contract that
   the window and console render, plus the API truth they follow. */
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';

const source = (rel) => readFileSync(fileURLToPath(new URL(rel, import.meta.url)), 'utf8');

test('desktop window carries a prominent hidden-by-default one-click activation strip', () => {
  const html = source('../app/index.html');
  const css = source('../app/app.css');
  const js = source('../app/app.js');
  const bar = html.indexOf('id="stackAlert"');
  assert.ok(bar > 0, 'stackAlert element exists');
  assert.ok(html.indexOf('id="stackAlertBtn"', bar) > bar, 'activation button lives in the strip');
  assert.ok(html.indexOf('data-i18n="act.stackBtn"', bar) > bar, 'button label comes from the pack');
  assert.match(html.slice(bar, bar + 500), /\bhidden\b/, 'strip stays hidden until the stack is unhealthy');
  assert.ok(bar < html.indexOf('data-scene="cockpit"'), 'strip sits above every scene');
  assert.match(css, /\.stack-alert\{[^}]*background:linear-gradient/);
  assert.match(js, /function paintStackAlert\(\)/);
  assert.match(js, /d\.healthy === false/);
  assert.match(js, /api\("\/api\/stack"\)/);
  assert.match(js, /stackAlertBtn/);
});

test('console topbar restore button sits beside CHECK and follows /api/stack', () => {
  const html = source('../../web/static/index.html');
  const js = source('../../web/static/app.js');
  const checkAt = html.indexOf('id="updateCheckBtn"');
  const restoreAt = html.indexOf('id="stackRestoreBtn"');
  assert.ok(checkAt > 0 && restoreAt > checkAt, 'restore button follows CHECK in the topbar');
  assert.match(html.slice(restoreAt, restoreAt + 260), /\bhidden\b/);
  assert.match(js, /async function refreshStackState\(\)/);
  assert.match(js, /stackState\.healthy === false/);
  assert.match(js, /fetch\("\/api\/stack"\)/);
  assert.match(js, /async function stackRestoreTop\(\)/);
});

test('settings sheet scrolls vertically on short screens with a sticky header', () => {
  const css = source('../app/app.css');
  const rule = (sel) => {
    const i = css.indexOf(sel);
    assert.ok(i >= 0, 'missing rule ' + sel);
    const open = css.indexOf('{', i);
    return css.slice(i, css.indexOf('}', open) + 1);
  };
  const sheet = rule('.b-settings{top:104px');
  const head = rule('.b-set-head{display:flex');
  assert.match(sheet, /max-height:calc\(100vh - 128px\)/);
  assert.match(sheet, /overflow-y:auto/);
  assert.match(sheet, /overscroll-behavior:contain/);
  assert.match(sheet, /width:min\(520px,calc\(100vw - 24px\)\)/);
  assert.match(head, /position:sticky/);
  assert.match(head, /top:0/);
  assert.match(head, /background:var\(--panel\)/);
});

test('Windows taskbar icon uses the real on-disk copy and app details', () => {
  const js = source('../main.js');
  assert.match(js, /function appIcon\(\)/);
  assert.match(js, /const disk = doorIcon\(\)/);
  assert.match(js, /function applyTaskbarIdentity\(win\)/);
  assert.doesNotMatch(js, /setAppUserModelId\('im\.aidog\.desktop'\)/);
  assert.doesNotMatch(js, /win\.setAppDetails\(/);
  assert.match(js, /win\.setIcon\(iconPath\)/);
  assert.match(js, /win\.setIcon\(icon\)/);
});

test('HUD right-click menu uses the auto-hide label key, never a blank row', () => {
  const js = source('../main.js');
  assert.match(js, /label: copy\.autoHideLabel/);
  assert.doesNotMatch(js, /label: copy\.autoHide,/);
});

test('setup reuses one window, quits on close, and Desktop self-activates natively', () => {
  const js = source('../main.js');
  assert.match(js, /let win = isAlive\(state\.mainWin\) \? state\.mainWin : createMainWindow\(\)/);
  assert.match(js, /if \(state\.setupOpen\) \{[\s\S]{0,220}quitApp\(\)/);
  assert.match(js, /function activateStackNative\(\)/);
  assert.match(js, /activateStackNative\(\);/);
  assert.match(js, /if \(isInstall\(target\.dir, fs\)\)/);
  assert.match(js, /ipcMain\.handle\('shell:quit'/);
});
