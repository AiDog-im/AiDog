# The docked bar — a tab on the edge, not a card in the corner

Cars HUB-18, HUB-21 and HUB-22 (release 0.5.181). Source of the requirement:
three owner reports from 2026-12-14. The first was a screenshot: folding the
window into the bar drew a clipped card at the bottom-right. The second, same
day, in words:

> 折叠后在右下角成为长条时，底部的圆角看起来还能接受，顶部的两个直角看起来不太舒服，
> 建议可以做成左边是圆角，右边是直角，然后右边紧挨屏幕…平常会缩起变短，
> 鼠标移动过去或点击就展开为长条，如何？

The second report turned out to be a **defect, not taste**: the page asked for
74px (a 64px bar plus the room it keeps under itself for its own shadow) and the
shell answered 64px, so the top 10px of the bar — including its rounded top
corners — was cut off by the window's own edge. The bar had been squashed by
the very arithmetic that was supposed to serve it.

## What the bar is now

- **Docked**: its right edge is the display edge, its bottom edge is the work
  area's bottom edge. Rounded on the left (16px), square on the right. A widget
  pinned to an edge that draws four rounded corners is a floating card wearing a
  dock's clothes — and the drop shadow it used to cast into the corner is
  exactly what made the two ends of the bar disagree about touching the screen.
- **Two widths, one click**:
  - *resting* 252px — the ball, one line of state, one chevron;
  - *open* 460px — plus today's cost, the screenshot button, and the door to the
    console.
- **The ball is the microphone**, in both states, because in the window the orb
  is the voice button. One object, one meaning, on both surfaces.
- **The chevron means one thing in both states**: "there is more of this bar" /
  "there is less of it". It says so in `aria-expanded` and in the pack's own
  words, and the state line next to it is the same target — a 28px chevron alone
  is a puzzle.

## Why not hover

The suggestion was "mouse over or click expands it". The click half is in; the
hover half is not, on purpose: a window that grows because a pointer crossed it
grows **under the cursor** and collapses again on the way out, which reads as a
flicker rather than as an answer. Passive expansion also collides with the
corner's real inhabitants (tray, dock, scrollbars). A resting bar that is small
and quiet and opens when clicked is the same benefit without the trap.

One thing *does* open it unasked: a note that wants a nod. That is the case the
bar exists for, so the bar widens by itself, remembers that IT decided, and
returns to resting size once the note is answered — a widget that creeps wider
every day is the defect this car removes.

## The contract (this is where both defects lived)

> The page is the only authority on its own size. The shell clamps, and never
> re-derives.

- `desktop/app/hud.js` reports `{width, height}`; `height` is the **content**
  height measured from the bottom-anchored stack (the body is `height:100%`, so
  `scrollHeight` would have reported the window it stands in and the bar could
  grow but never shrink).
- `desktop/hudframe.js` (`hudFrame(area, need)`) turns that into a frame by
  clamping only: `width ≤ display − 2`, `height ≤ display`, `x` at the right
  edge, `y` at the bottom. Junk in the request falls back to the resting bar,
  never to `NaN`.
- The measurement is taken **synchronously**: reading layout flushes it, so the
  numbers are already the ones about to be drawn. An `requestAnimationFrame`
  here bought nothing and cost something real — a window that never gets a
  BeginFrame never runs the callback either, and the bar then reported the
  previous size (one state behind, three tests caught it).

## Surfaces

- The bar itself: `desktop/app/hud.html` + `hud.js`, styled by `app.css`.
- Shell: `desktop/main.js` (`shell:hud-resize`), `desktop/preload.js`.
- Copy: `hub.hud.more` / `hub.hud.less` in both packs; the ball's announced name
  follows the pack too (`data-i18n-aria` was read by nobody in this page, the
  same defect car I18N-1 fixed in the window).

## Three sizes, and the bar puts itself away (car HUB-22)

The third owner report, also 2026-12-14:

> 折叠后在右下角成为长条，能不能在等待一段时间（比如30秒？）后自动收缩，有需要点点击展开？
> 而点收缩和展开，应该有动效？然后尽量再靠右边屏幕边框，是否还可以完全隐藏，在需要时，
> 通过右下角开启固定悬浮？

So the bar now has a **third size** and a clock:

| size | size | what it is |
|---|---|---|
| open | 460×64 (grows for a note) | everything: cost, screenshot, the console door |
| resting | 252×64 | the ball, one line of state, one chevron |
| **dot** | 44×44 | the way back in — nothing is ever fully gone |

- **The rule that outranks the clock: an ASK is never hidden.** A note that
  wants a nod keeps the bar open however long it waits; the clock runs only
  while nothing is pending. (Same reason the note opens the bar unasked — the
  one job the bar has.)
- **`hub.hud.autohide`** — a real state switch in the open bar, remembered in
  `localStorage` (`aidog_hud_autohide`), default OFF. Off means "30 seconds of
  nothing folds the open bar back to resting"; on adds the next step, "and then
  it hides as a dot".
- **Thirty seconds, restarted by a person and not by the poll.** Any pointer,
  key, wheel or focus inside the bar re-arms it; a paint does *not*. The first
  implementation re-armed on every paint, and the bar paints on a 10-second
  poll — a feature that is present, hand-tested and dead on arrival. HD-21 holds
  this: thirty seconds with two polls inside them still folds.
- **The dot is not the ball.** `#dHudDotBtn` is its own button with its own pack
  name (`hub.hud.dot`), 44×44, flush on the same corner, drawing a small live
  dot. The ball is the microphone; conflating them would make one control mean
  "talk" and "get my window back" depending on the day.
- **Hiding is never a one-way door.** The dot *is* the handle: one click returns
  the whole 460px bar. This is why there is no "completely hidden" state — a
  person who put the dog aside must be able to find it without knowing a
  shortcut. (Pinned floating on demand is the dot plus a click; a window you
  cannot see is not a feature, it is a lost widget.)
- **Motion**: `hudFrame()` says where the bar belongs; `hudTween(from, to, ms,
  elapsed)` says where it is on the way there. Cubic-out, 170ms, **pure
  arithmetic** — testable in Node, no window manager involved. The right and
  bottom edges are pinned to the target corner on every frame, so the bar
  animates its width and never drifts off the edge it is docked to; both ends
  are exact (`elapsed >= ms` returns the target verbatim), so a dropped frame
  cannot leave it half-way. `desktop/main.js` runs the tween on one 16ms timer,
  cancels a stale tween when a new size arrives, and applies the target
  immediately for a hidden window.
- **`measure()` counts only what has a box.** A `<script>` is `display:none`
  with a 0×0 rect at the top of the body, and it used to win the "topmost
  visible child" minimum — so the page reported the window's current height,
  the bar could grow and never shrink, and the 44px dot would have been answered
  with 64px. Children with no layout box are skipped now.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **5912/5912** ·
  `python3 tests/web_console_p3.py` → **1293/1293** ·
  `python3 tests/frontend_touch4.py` → **1374/1374** · `npm --prefix desktop
  test` → **158/158** · locale packs **3363** keys per pack.

The lanes: desktop `hudframe.test.mjs` (20 legs — the docked corner on one and
on two displays, the resting and open widths, a page that needs 74px getting
74px, a note growing only upward, junk falling back to the resting bar, the
44px dot answered with 44px, a display narrower than a dot getting a narrower
dot rather than one off-screen, the tween's exact ends and its edge-pinning on
every frame, and the stylesheet legs that read the shipped CSS so neither the
canvas anchors nor the invisible 10px strip can come back); frontend
HD-1…HD-30 and PW-1…PW-11 (the shipped page in a real browser with a stub
shell — the bar's right edge is the edge it docks to, `16px 0px 0px 16px`, the
resting bar holds back the extras, the ball is the microphone button, the
chevron opens and closes with both numbers reported, a waiting note widens the
bar and outranks the clock, the idle clock folds and then hides as the dot,
the dot is its own pack-named button that brings the bar back, switched off the
bar never hides, nothing was ever posted, and a Chinese bar names its ball, its
switch and its dot in Chinese; plus the one-orb window's reading block, legs
PW-1…PW-11: the whole answer with no markdown noise, its own scrollbar, a fade
that follows the reader, a repaint that does not move them, keyboard reach and
pack names, and "listen only" hiding the words without losing the answer).

## Not in this car

- **A hover-expanded bar** — see above: motion under an idle cursor reads as a
  flicker and fights the corner's real inhabitants.
- **A "completely hidden" mode with no handle.** The dot is the compromise the
  owner asked for in the same breath ("在需要时，通过右下角开启固定悬浮"), and it
  is the honest one: every disappearing widget needs a visible way back.
- **A remembered width.** The bar starts at resting size every launch; a
  remembered "open" would let the bar stay wide forever, which is the thing the
  owner asked to stop.
- **Dragging the bar off the edge.** It is docked on purpose: one home, one
  shape. The window is still one click away, and the tray menu still moves it
  between displays.
- **Screenshot / mic while resting.** Both live in the open state; the ball is
  the one exception, because talking is the fastest thing anyone does from a
  corner.


## Car HUB-29 (0.5.188) — display modes, one-click square, right-click menu

The owner asked for the corner widget to get out of the way during a movie
without waiting for the 30-second timer, and for its controls to follow the
Desktop language:

- the open bar's collapse control (`dHudHide`) now shrinks straight to the
  44x44 dot in one click; the 30-second auto-hide switch moved into the
  right-click menu and keeps its remembered `aidog_hud_autohide` preference;
- right-click on the bar or the dot opens a native menu (`shell:hud-menu` ->
  `desktop/hudmenu.js` sanitizer -> `shell:hud-command`) offering full bar,
  compact bar, square dot, auto-hide, open console and hide HUD; the page is
  the only owner of the labels (`hub.hud.menu.*`);
- the selected ambient mode (`dot` or `rest`) is remembered in
  `aidog_hud_mode`; a wide bar stays a session state;
- the HUD and the Desktop `/app` page now both hand the shell their localized
  `tray.*` labels (`setTrayLang`), closing the last English menu surface when
  the console is Chinese;
- a waiting ask still outranks every hidden mode.
