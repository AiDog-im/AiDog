/* The status-area image — pure, no Electron imports.
 *
 * Car HUB-15 (owner report, 2026-12-13): after installing on a Mac, the menu
 * bar showed a logo several logos WIDE and one logo tall. Nothing was wrong
 * with the artwork (that is the ruled 128x128 mark, untouched): the window
 * handed the raw 128px file to `new Tray(...)`, and macOS status items draw an
 * image at its own pixel size, clipped to the bar's height. 128 wide, 22 tall,
 * one very fat dog.
 *
 * The fix is the size the platform actually expects:
 *   macOS  18pt (plus a 36px @2x representation — every Mac since 2012 is
 *          retina, so a 1x-only image is soft)
 *   Windows 16px logical, hi-dpi supplied the same way
 *   Linux  22px (appindicator draws at its own pact; 22 is the usual slot)
 *
 * `nativeImage` is injected, so `node --test` proves the size and the retina
 * representation without starting Electron.
 */

const BAR_SIZE = { darwin: 18, win32: 16, linux: 22 };

/** The logical (1x) pixel size of the status-area image for this platform. */
function traySize(platform) {
  return BAR_SIZE[platform] || 22;
}

/**
 * Build the tray image from a source file.
 *
 * @param {object} opts
 * @param {string} opts.platform      process.platform
 * @param {object} opts.nativeImage   Electron's nativeImage
 * @param {string} opts.source        path to the bundled mark (square)
 * @returns {object} the image to hand to `new Tray(...)`
 */
function trayImage({ platform, nativeImage, source }) {
  const size = traySize(platform);
  const base = nativeImage.createFromPath(source);
  const img = base.resize({ width: size, height: size, quality: 'best' });
  // Retina: the same mark at 2x, attached to the 1x image. `toPNG()` is the
  // only way to hand a representation back to nativeImage.
  const hi = base.resize({ width: size * 2, height: size * 2, quality: 'best' });
  img.addRepresentation({ scaleFactor: 2, buffer: hi.toPNG() });
  return img;
}

module.exports = { BAR_SIZE, traySize, trayImage };
