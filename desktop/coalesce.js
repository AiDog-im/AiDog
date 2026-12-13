/* Progress coalescing — pure, no Electron imports.
 *
 * Car HUB-15. `install()` reports every chunk (16 KiB), so a 20 MB download
 * was ~1200 IPC messages and ~1200 renderer repaints. The person needs a bar
 * that moves smoothly, not 1200 events: keep the newest payload and deliver at
 * most one per window, while every stage change is delivered immediately (a
 * stage is an answer, not a measurement).
 */

/**
 * @param {(payload: any) => void} fn  called with the newest payload
 * @param {number} ms                  minimum spacing between deliveries
 * @returns {function} push(payload) with `.flush(payload?)`
 */
function coalesce(fn, ms) {
  let timer = null;
  let pending = null;
  let has = false;

  function fire() {
    if (timer !== null) clearTimeout(timer);
    timer = null;
    if (!has) return;
    const payload = pending;
    pending = null;
    has = false;
    fn(payload);
  }

  function push(payload) {
    pending = payload;
    has = true;
    if (timer === null) timer = setTimeout(fire, ms);
  }

  // Deliver now: with an override payload when given, otherwise whatever was
  // waiting (called with nothing pending, it does nothing).
  push.flush = function (payload) {
    if (payload !== undefined) {
      pending = payload;
      has = true;
    }
    fire();
  };

  return push;
}

module.exports = { coalesce };
