/* Where the collapsed bar lives, how wide it may be, and how it grows.

   Car HUB-18 (owner screenshot, 2026-12-14): clicking "fold into HUB" drew a
   clipped card at the bottom-right corner -- text cut off along the top edge
   and a white slab spilling past the bar. The cause was not art: the bar's
   stylesheet was written for the 1280x860 design canvas (`right:26px;
   bottom:26px` inside a full page). A 460x64 window is not that page, so the
   bar sat 26px outside itself on two sides.

   Car HUB-21 (owner report, 2026-12-14): "the two bottom corners are fine but
   the two TOP corners are square". That was the same class of defect, one
   layer down: the page asked for 74px (a 64px bar plus 10px of room under it
   for its own shadow) and this module answered 64px, so the window's top edge
   cut the bar's rounded top corners flat. Two lessons are now rules here:

   1. the page is the authority on how big it needs to be -- this module
      CLAMPS that answer to the display, it never re-derives it from the bar's
      nominal height plus a guess about padding;
   2. a bar docked to the screen edge is not a floating card, so it has one
      rounded side. It sits flush against the right edge with square right
      corners, and it grows only UPWARD (a person's muscle memory is worth
      more than an art-directed second corner).

   The window owns its geometry. This module is the one place that answers
   "how big is the bar right now, and where does its top-left corner sit", in
   a pure function, so the answer can be tested without Electron.

   Car HUB-22 (owner request, same day): "can it get even closer to the edge,
   and can it hide completely, with a corner handle to bring it back?" The
   answers are here, because both are geometry: EDGE is already one transparent
   pixel (the bar is flush -- the pixel exists because a window box ending
   exactly on the display edge loses its hairline to the compositor on some
   platforms), and hiding is a third size, DOT, that is still a way back in.
   Nothing is ever fully gone: a person who hid the dog must be able to find it
   without knowing a shortcut.

   Rules:
   - the bar is the right edge of the screen and the bottom edge of the work
     area: square right corners, rounded left ones, no margin to its own right;
   - the note card hangs ABOVE the bar, so the corner the person already knows
     never moves;
   - nothing may leave the work area: a display too short gets a shorter note
     area, a display too narrow gets a narrower bar -- never a bar the person
     cannot reach;
   - `EDGE` is one transparent pixel between the bar and the display edge: a
     window whose box ends exactly on the edge gets its hairline border and its
     left curve eaten by the compositor on some platforms. */

const BAR_WIDTH = 460; // open: every control, both lines
const REST_WIDTH = 252; // resting: the ball, one line, one chevron
const BAR_HEIGHT = 64;
const GAP = 12; // between note and bar
const EDGE = 1; // from the display edge (transparent, one pixel)
const TOP_GAP = 12; // assist compact mode: clear of the menu bar / top edge

/* Car HUB-22: the third size. The bar has three states now -- open (460), rest
   (252) and DOT, a 44px tab in the corner that is the way back in when the
   person asked for the bar to get out of the way. A dot is smaller than a bar,
   so the clamp floor cannot be BAR_HEIGHT any more: a page that asks for 44px
   must be answered with 44px, not "64 is close enough" (that exact arithmetic
   is what cut the top corners off in HUB-21). */
const DOT_WIDTH = 44;
const DOT_HEIGHT = 44;
/* How long a resize takes. One number, shared with the page's own fade, so the
   window and the bar inside it stop moving at the same moment. */
const TWEEN_MS = 170;

const REST_NEED = { width: REST_WIDTH, height: BAR_HEIGHT };
const DOT_NEED = { width: DOT_WIDTH, height: DOT_HEIGHT };

function hudFrame(area, need, anchor) {
  const a = area || { x: 0, y: 0, width: 1280, height: 800 };
  const want = need && typeof need === "object" ? need : {};
  // The floor is the dot, but never more than the display itself: a work area
  // narrower than a dot gets a narrower dot rather than a window that starts
  // off-screen (a widget nobody can reach is not a smaller widget).
  const roomW = Math.max(1, a.width - EDGE * 2);
  const floorW = Math.min(DOT_WIDTH, roomW);
  const asked = Math.round(Number(want.width) || REST_WIDTH);
  const width = Math.round(Math.min(Math.max(asked, floorW), roomW));
  const top = anchor === 'top';
  const gap = top ? Math.min(TOP_GAP, Math.max(0, Math.round(a.height) - 1)) : 0;
  const roomH = Math.max(1, a.height - gap);
  const floorH = Math.min(DOT_HEIGHT, roomH);
  const askedH = Math.round(Number(want.height) || BAR_HEIGHT);
  const height = Math.round(Math.min(Math.max(askedH, floorH), roomH));
  if (top) {
    return {
      x: Math.round(a.x + (a.width - width) / 2),
      y: Math.round(a.y + gap),
      width,
      height,
    };
  }
  return {
    x: Math.round(a.x + a.width - width - EDGE),
    y: Math.round(a.y + a.height - height),
    width,
    height,
  };
}

/* Car HUB-22: the frame between two frames.

   A widget that jumps 208px sideways in one frame reads as a glitch; a widget
   that slides reads as a thing being put away. Electron has no built-in window
   animation, so the shell asks this pure function for the frame at elapsed
   milliseconds and applies it -- which means the motion is arithmetic and can
   be tested without a window manager.

   Two rules, both about not losing the corner the person knows:
   - the RIGHT edge and the BOTTOM edge never move: every intermediate frame is
     anchored to the target's corner, so the bar grows leftward and upward and
     never drifts off the edge it is docked to;
   - `elapsed >= ms` is exactly the target, byte for byte, so a tween can never
     leave the window a pixel short of where the page thinks it is. */
function hudTween(from, to, ms, elapsed, anchor) {
  const b = to && typeof to === "object" ? to : REST_NEED;
  const a = from && typeof from === "object" ? from : b;
  const dur = Math.max(0, Math.round(Number(ms) || 0));
  const raw = dur === 0 ? 1 : (Number(elapsed) || 0) / dur;
  const t = Math.min(1, Math.max(0, raw));
  const eased = 1 - Math.pow(1 - t, 3);
  const width = Math.round(a.width + (b.width - a.width) * eased);
  const height = Math.round(a.height + (b.height - a.height) * eased);
  if (anchor === 'top') {
    return {
      x: Math.round(b.x + (b.width - width) / 2),
      y: Math.round(b.y),
      width,
      height,
    };
  }
  return {
    x: Math.round(b.x + b.width - width),
    y: Math.round(b.y + b.height - height),
    width,
    height,
  };
}

/* Car HUB-26: how long the bar may take to move.

   A person who asked their system not to animate things ("reduce motion" in
   Windows' accessibility settings, "Reduce motion" in macOS) should not be
   shown a 170ms slide by a widget they installed for one sentence. The answer
   is a DURATION, not a branch: `0` feeds straight into `hudTween`, whose
   `elapsed >= ms` leg is already exact, so "instant" means the target on the
   very first frame -- never "one pixel short until the next tick".

   Junk is not a preference: a truthy non-boolean, a missing value and a
   throwing settings read all leave the motion ON (the conservative side is
   the animation the design chose, never a silent behaviour change). */
function tweenMs(reduced, ms = TWEEN_MS) {
  const dur = Math.max(0, Math.round(Number(ms) || 0));
  return reduced === true ? 0 : dur;
}

module.exports = {
  hudFrame,
  hudTween,
  tweenMs,
  REST_NEED,
  DOT_NEED,
  BAR_WIDTH,
  REST_WIDTH,
  BAR_HEIGHT,
  DOT_WIDTH,
  DOT_HEIGHT,
  TWEEN_MS,
  GAP,
  EDGE,
  TOP_GAP,
};
