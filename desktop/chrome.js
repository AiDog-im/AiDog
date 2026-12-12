'use strict';
// Car HUB-11: which frame a window gets, decided in ONE place.
//
// The main window used to keep the OS frame (macOS drew its own title bar) and
// the page ALSO drew a 38px title row with three painted macOS dots — two bars
// on macOS, and a set of macOS-coloured dots inside a Windows frame. The row IS
// the frame now, so the OS half has to step aside on exactly the platforms the
// page can draw for:
//
//   darwin  — keep the system's traffic lights, but hide the bar they live in
//             (`hiddenInset`) and place them inside the page's own row.
//   others  — no native frame at all; the page draws minimize/maximize/close.
//
// Kept out of main.js so a test can prove it without launching Electron.
function chromeOptions(platform) {
  if (platform === 'darwin') {
    return { titleBarStyle: 'hiddenInset', trafficLightPosition: { x: 16, y: 13 } };
  }
  return { frame: false };
}

module.exports = { chromeOptions };
