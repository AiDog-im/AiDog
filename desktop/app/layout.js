/* Which layout the window opens in: one answer from two memories.

   Car HUB-19 (owner's ask, 2026-12-15): the four layouts were only choosable
   from inside the window, so a person setting up someone else's machine (or
   simply working in the console) had no door to them. The console now writes
   `desktop.mode` -- the same key the window's own layout buttons write -- and
   the window reads it back. Two memories now exist (localStorage for this
   machine's last launch, the settings block for the shared answer), so the
   decision about which one wins lives here, in one small pure function, and
   is proven without Electron (desktop/test/layout.test.mjs).

   The rules:
     - a valid stored value WINS: the console is the shared answer, and a
       person who chose a layout there must not be overruled by this machine's
       leftover localStorage;
     - failing that, this machine's last launch is used, so a window whose
       server is unreachable still opens where it was;
     - failing that, `presence` -- the owner's shipped default (the tray
       companion is the everyday face);
     - an invalid word in either place is IGNORED, never repaired by guessing:
       the server refuses typos, and a stale localStorage value from an older
       build must not resurrect a layout that no longer exists. */
(function (root, factory) {
  const api = factory();
  if (typeof module === "object" && module.exports) module.exports = api;
  else root.AidogLayout = api;
})(typeof globalThis !== "undefined" ? globalThis : this, function () {
  const MODES = ["presence", "cockpit", "deck", "studio"];
  const DEFAULT_MODE = "presence";

  function valid(value) {
    return typeof value === "string" && MODES.indexOf(value) >= 0;
  }

  /* The layout to open with: the server's word first, this machine's second,
     the shipped default last. `null`/`undefined`/typos are simply absent. */
  function resolve(saved, server) {
    if (valid(server)) return server;
    if (valid(saved)) return saved;
    return DEFAULT_MODE;
  }

  /* Should a RUNNING window switch? Same rule, asked as a question: only a
     valid server word that differs from where the window already is. The
     window never switches to a word it invented, and never re-applies the
     layout it is already showing (that would repaint for nothing). */
  function shouldFollow(current, server) {
    return valid(server) && server !== current;
  }

  return { MODES, DEFAULT_MODE, valid, resolve, shouldFollow };
});
