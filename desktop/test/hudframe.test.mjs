/* The bar's frame is arithmetic, so it gets a test instead of a screenshot.

   Car HUB-18 (owner screenshot, 2026-12-14) showed the first failure mode: a
   bar drawn 26px outside its own window, and a note card with nowhere to grow.
   These legs pinned the three properties that failure violated.

   Car HUB-21 (owner report, same day) showed the second: the bottom corners
   were round but the top two were SQUARE. The page asked for 74px (a 64px bar
   plus the room under it for its own shadow), the shell answered 64px, and the
   window's top edge cut the rounded corners off flat. The contract changed on
   purpose: the page now reports {width, height}, the shell only CLAMPS, and the
   bar has become a docked tab (square right side, flush to the display edge,
   resting narrow, open wide). */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const {
  hudFrame, hudTween, tweenMs, REST_NEED, DOT_NEED, BAR_WIDTH, REST_WIDTH, BAR_HEIGHT,
  DOT_WIDTH, DOT_HEIGHT, TWEEN_MS, GAP, EDGE, TOP_GAP,
} = require('../hudframe.js');

const AREA = { x: 0, y: 0, width: 1920, height: 1040 };
const REST = { width: REST_WIDTH, height: BAR_HEIGHT };
const OPEN = { width: BAR_WIDTH, height: BAR_HEIGHT };

test('resting: the bar is a tab on the right edge, flush at the bottom', () => {
  const f = hudFrame(AREA, REST);
  assert.equal(f.width, REST_WIDTH);
  assert.equal(f.height, BAR_HEIGHT);
  assert.equal(f.x + f.width, AREA.x + AREA.width - EDGE, 'right side meets the edge');
  assert.equal(f.y + f.height, AREA.y + AREA.height, 'bottom side sits on the edge');
  // Assist compact mode: the same bar can dock at the top center of the display.
  const top = hudFrame(AREA, REST, 'top');
  assert.equal(top.width, REST_WIDTH);
  assert.equal(top.height, BAR_HEIGHT);
  assert.equal(top.x + top.width / 2, AREA.x + AREA.width / 2, 'centered horizontally');
  assert.equal(top.y, AREA.y + TOP_GAP, 'clear of the top edge');
  const wide = hudFrame(AREA, OPEN, 'top');
  assert.equal(wide.x + wide.width / 2, AREA.x + AREA.width / 2, 'open stays centered');
  assert.equal(wide.y, top.y, 'opening grows sideways/down, not upward');
  // a short display never pushes the top-docked window off the bottom
  const shortTop = hudFrame({ x: 0, y: 0, width: 1920, height: 100 }, { width: BAR_WIDTH, height: 900 }, 'top');
  assert.ok(shortTop.y + shortTop.height <= 100);
  assert.ok(shortTop.height >= BAR_HEIGHT);
});

test('open: the same corner, wider -- the top-left never moves on a fold', () => {
  const rest = hudFrame(AREA, REST);
  const open = hudFrame(AREA, OPEN);
  assert.equal(open.width, BAR_WIDTH);
  assert.equal(open.height, rest.height, 'opening does not make the bar taller');
  assert.equal(open.x + open.width, rest.x + rest.width, 'the docked edge is fixed');
  assert.equal(open.y, rest.y, 'the bar keeps its bottom');
});

test('the page is the authority on height -- no gutter is silently dropped', () => {
  // The exact shape of the HUB-21 defect: a page that needs 74px (64 + 10 of
  // its own padding) must get 74px, not "64 is close enough".
  const f = hudFrame(AREA, { width: REST_WIDTH, height: 74 });
  assert.equal(f.height, 74);
  assert.equal(f.y + f.height, AREA.y + AREA.height);
});

test('a note grows the window upward, never sideways or downward', () => {
  const bare = hudFrame(AREA, REST);
  const noted = hudFrame(AREA, { width: BAR_WIDTH, height: BAR_HEIGHT + GAP + 120 });
  assert.equal(noted.height, BAR_HEIGHT + GAP + 120);
  assert.equal(noted.y + noted.height, bare.y + bare.height, 'the bottom edge does not move');
  assert.equal(noted.x + noted.width, bare.x + bare.width, 'the docked edge does not move');
});

test('the note never pushes the window off the display', () => {
  const small = { x: 0, y: 0, width: 1920, height: 300 };
  const f = hudFrame(small, { width: BAR_WIDTH, height: 900 });
  assert.equal(f.y, 0, 'the window starts at the top of a short display');
  assert.ok(f.height <= small.height, 'and never leaves the work area');
  assert.ok(f.height >= BAR_HEIGHT, 'the bar itself is never cut');
});

test('a second monitor keeps the corner on that monitor', () => {
  const left = { x: -1920, y: -200, width: 1920, height: 1040 };
  const f = hudFrame(left, REST);
  assert.equal(f.x + f.width, left.x + left.width - EDGE);
  assert.equal(f.y + f.height, left.y + left.height);
});

test('a display narrower than the bar shrinks the bar instead of clipping it', () => {
  const f = hudFrame({ x: 0, y: 0, width: 400, height: 800 }, OPEN);
  assert.ok(f.width <= 400 - EDGE * 2);
  assert.ok(f.x >= 0);
});

test('junk in the request falls back to the resting bar, never to NaN', () => {
  for (const bad of [null, undefined, 0, "wide", {}, { width: "x", height: NaN }]) {
    const f = hudFrame(AREA, bad);
    assert.deepEqual(
      { width: f.width, height: f.height }, { width: REST_WIDTH, height: BAR_HEIGHT },
      'unreadable request: ' + JSON.stringify(bad));
    assert.ok(Number.isFinite(f.x) && Number.isFinite(f.y));
  }
});

test('REST_NEED is what the shell opens with', () => {
  assert.deepEqual(REST_NEED, { width: REST_WIDTH, height: BAR_HEIGHT });
});

/* The other half of both defects was CSS: the bar kept the design canvas's
   `right:26px; bottom:26px` inside a 460x64 window, and later it kept a 10px
   bottom padding the shell knew nothing about. These legs read the stylesheet,
   so a future edit cannot quietly restore either. */
test('the HUD page overrides the canvas anchors instead of inheriting them', async () => {
  const { readFileSync } = await import('node:fs');
  const { fileURLToPath } = await import('node:url');
  const css = readFileSync(fileURLToPath(new URL('../app/app.css', import.meta.url)), 'utf8');
  const block = (sel) => {
    const i = css.indexOf(sel);
    assert.ok(i > 0, 'missing rule: ' + sel);
    const open = css.indexOf('{', i);
    return css.slice(open, css.indexOf('}', open));
  };
  const bar = block('body.hud .d-hud{');
  const note = block('body.hud .d-note{');
  assert.match(bar, /position:static/, 'the bar owns no offset of its own');
  assert.match(bar, /right:auto/);
  assert.match(bar, /bottom:auto/);
  assert.match(note, /position:static/);
  assert.match(note, /order:-1/, 'the note hangs above the bar, whatever the markup order');
  assert.match(block('body.hud{'), /justify-content:flex-end/);
  // HUB-21: no padding the shell cannot see, or the corners come back square.
  assert.match(block('body.hud{'), /padding:0(;|\})/, 'no invisible strip under the bar');
});

test('the docked shape: square right corners, rounded left ones', async () => {
  const { readFileSync } = await import('node:fs');
  const { fileURLToPath } = await import('node:url');
  const css = readFileSync(fileURLToPath(new URL('../app/app.css', import.meta.url)), 'utf8');
  // `body.hud .d-note{` appears twice (the flow override and the docked shape),
  // and `.d-hud{` once inside `body.hud .d-hud{`: every read names the rule it
  // means rather than trusting the first match.
  const rule = (sel, nth = 0) => {
    let i = -1;
    for (let n = 0; n <= nth; n++) {
      i = css.indexOf("\n" + sel, i + 1);
      assert.ok(i >= 0, 'missing rule: ' + sel + ' #' + nth);
    }
    const open = css.indexOf('{', i);
    return css.slice(open, css.indexOf('}', open));
  };
  const bar = rule('.d-hud{');
  assert.match(bar, /border-radius:16px 0 0 16px/, 'left rounded, right square');
  assert.match(bar, /border-right:0/, 'no border pretending to float off the edge');
  assert.match(bar, /border-bottom:0/, 'and none along the bottom edge either');
  const note = rule('body.hud .d-note{', 1);
  assert.match(note, /border-radius:14px 0 0 14px/, 'the note docked above it matches');
  const top = css.slice(css.indexOf('body.hud.is-top{'), css.indexOf('/* 收起态 · 左下通知 */'));
  assert.match(top, /justify-content:flex-start/, 'top-docked content starts at the top');
  assert.match(top, /align-items:center/, 'top-docked bar is centered');
  assert.match(top, /border-radius:999px/, 'fully rounded pill when off the screen edge');
  assert.match(top, /order:1/, 'its note grows below the bar');
});

test('the two widths in CSS are the two widths in this module', async () => {
  const { readFileSync } = await import('node:fs');
  const { fileURLToPath } = await import('node:url');
  const css = readFileSync(fileURLToPath(new URL('../app/app.css', import.meta.url)), 'utf8');
  const width = (sel) => {
    const i = css.indexOf(sel);
    assert.ok(i > 0, 'missing rule: ' + sel);
    const m = css.slice(i, css.indexOf('}', i)).match(/width:(\d+)px/);
    assert.ok(m, 'no width in ' + sel);
    return Number(m[1]);
  };
  assert.equal(width('body.hud{'), REST_WIDTH, 'the resting bar CSS/module agree');
  assert.equal(width('body.hud.is-open{'), BAR_WIDTH, 'so do the open ones');
});

test('the resting bar keeps exactly one control, and the chevron survives both states', async () => {
  const { readFileSync } = await import('node:fs');
  const { fileURLToPath } = await import('node:url');
  const css = readFileSync(fileURLToPath(new URL('../app/app.css', import.meta.url)), 'utf8');
  assert.match(css, /body\.hud \.d-hudacts \.d-ib\{display:none\}/,
    'the extras are hidden at rest');
  assert.match(css, /body\.hud \.d-hudacts \.d-hudmore\{display:inline-grid\}/,
    'the chevron is the one control the resting bar keeps');
  assert.match(css, /body\.hud\.is-open \.d-hudacts \.d-ib\{display:inline-grid\}/,
    'and they come back when it opens');
  const html = readFileSync(fileURLToPath(new URL('../app/hud.html', import.meta.url)), 'utf8');
  assert.match(html, /id="dHudMore"/);
  assert.match(html, /aria-expanded="false"/, 'the chevron states whether the bar is open');
  assert.match(html, /id="dHudMic"[^>]*class="d-hudball"|class="d-hudball"[^>]*id="dHudMic"/,
    'the ball IS the microphone (one object, one meaning)');
});

/* Car HUB-22 (owner request, 2026-12-14): "can it hide completely, with a
   handle in the corner?" and "should it slide instead of jump?". Both are
   arithmetic, so both are pinned here rather than trusted to a screenshot. */

test('the dot: 44px, same corner, still on the edge', () => {
  const f = hudFrame(AREA, DOT_NEED);
  assert.equal(f.width, DOT_WIDTH);
  assert.equal(f.height, DOT_HEIGHT);
  assert.equal(f.x + f.width, AREA.x + AREA.width - EDGE, 'still docked right');
  assert.equal(f.y + f.height, AREA.y + AREA.height, 'still on the bottom');
});

test('a dot is smaller than a bar -- the clamp floor follows the page, not 64', () => {
  // The HUB-21 arithmetic in a new place: asking for 44 and being given 64
  // would put a bar-sized window behind a dot-sized page.
  assert.ok(hudFrame(AREA, DOT_NEED).height < BAR_HEIGHT);
  assert.equal(hudFrame(AREA, { width: 44, height: 30 }).height, DOT_HEIGHT,
    'a page below the floor is lifted to the floor, never to the bar height');
});

test('a display narrower than a dot gets a narrower dot, never one off-screen', () => {
  const f = hudFrame({ x: 0, y: 0, width: 30, height: 800 }, DOT_NEED);
  assert.equal(f.width, 30 - EDGE * 2, 'clamped to the display, not to 44');
  assert.ok(f.x >= 0, 'and it starts inside the work area');
  assert.equal(f.x + f.width, 30 - EDGE, 'still hugging the edge');
});

test('the tween ends EXACTLY on the target, both ends', () => {
  const from = hudFrame(AREA, REST_NEED);
  const to = hudFrame(AREA, { width: BAR_WIDTH, height: BAR_HEIGHT });
  assert.deepEqual(hudTween(from, to, TWEEN_MS, 0), from, 'elapsed 0 is the start');
  assert.deepEqual(hudTween(from, to, TWEEN_MS, TWEEN_MS), to, 'elapsed ms is the target');
  assert.deepEqual(hudTween(from, to, TWEEN_MS, TWEEN_MS * 5), to, 'and it never overshoots');
  assert.deepEqual(hudTween(from, to, 0, 0), to, 'a zero-length tween is the target');
});

test('every frame of the tween keeps the docked corner', () => {
  const from = hudFrame(AREA, REST_NEED);
  const to = hudFrame(AREA, { width: BAR_WIDTH, height: BAR_HEIGHT });
  let last = from.width;
  for (let t = 0; t <= TWEEN_MS; t += 8) {
    const f = hudTween(from, to, TWEEN_MS, t);
    assert.equal(f.x + f.width, to.x + to.width, 'right edge never moves');
    assert.equal(f.y + f.height, to.y + to.height, 'bottom edge never moves');
    assert.ok(f.width >= last, 'opening only ever gets wider');
    last = f.width;
  }
  // Top-center tween keeps its center and top edge instead of hugging a corner.
  const topFrom = hudFrame(AREA, REST_NEED, 'top');
  const topTo = hudFrame(AREA, { width: BAR_WIDTH, height: BAR_HEIGHT }, 'top');
  for (let t = 0; t <= TWEEN_MS; t += 8) {
    const f = hudTween(topFrom, topTo, TWEEN_MS, t, 'top');
    assert.ok(Math.abs((f.x + f.width / 2) - (topTo.x + topTo.width / 2)) <= 0.5, 'center never drifts');
    assert.equal(f.y, topTo.y, 'top edge never moves');
  }
});

test('closing to a dot shrinks toward the same corner, never past it', () => {
  const from = hudFrame(AREA, REST_NEED);
  const to = hudFrame(AREA, DOT_NEED);
  let last = from.width;
  for (let t = 0; t <= TWEEN_MS; t += 8) {
    const f = hudTween(from, to, TWEEN_MS, t);
    assert.equal(f.x + f.width, to.x + to.width);
    assert.equal(f.y + f.height, to.y + to.height);
    assert.ok(f.width <= last, 'closing only ever gets narrower');
    assert.ok(f.width >= DOT_WIDTH, 'and never narrower than the dot');
    last = f.width;
  }
  assert.deepEqual(hudTween(from, to, TWEEN_MS, TWEEN_MS), to);
});

test('the tween is monotone and lands on the same answer from any start', () => {
  const to = hudFrame(AREA, DOT_NEED);
  const moved = { x: 900, y: 500, width: 300, height: 90 };
  assert.deepEqual(hudTween(moved, to, TWEEN_MS, TWEEN_MS), to,
    'a window somebody moved still lands on the docked corner');
  assert.equal(hudTween(moved, to, TWEEN_MS, 0).width, moved.width);
});

// ---- car HUB-26: the person's accessibility setting decides the duration ---

test('a machine that asked for less motion moves the bar in one frame', () => {
  // Windows "reduce motion" / macOS "Reduce motion" answer as a DURATION, so
  // the rest of the shell has no branch to forget: 0 means the first frame is
  // the target.
  assert.equal(tweenMs(true), 0);
  assert.equal(tweenMs(false), TWEEN_MS);
  assert.equal(tweenMs(true, 400), 0);
  assert.equal(tweenMs(false, 400), 400);
});

test('zero duration lands exactly on the target, not a pixel short', () => {
  // The old failure shape would be "instant" motion that still needed a second
  // tick to arrive -- which is the same glitch, only faster.
  const from = hudFrame(AREA, REST_NEED);
  const to = hudFrame(AREA, DOT_NEED);
  assert.deepEqual(hudTween(from, to, tweenMs(true), 0), to);
  assert.deepEqual(hudTween(from, to, tweenMs(true), 0), hudTween(from, to, TWEEN_MS, TWEEN_MS));
});

test('junk is not a preference: an unreadable setting leaves the motion on', () => {
  for (const junk of [undefined, null, 1, 'true', {}, NaN]) {
    assert.equal(tweenMs(junk), TWEEN_MS, `tweenMs(${String(junk)})`);
  }
  assert.equal(tweenMs(true, -5), 0);
  assert.equal(tweenMs(false, -5), 0);
  assert.equal(tweenMs(false, 'x'), 0);
});
