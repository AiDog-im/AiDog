/* The door on the desktop — pure, no Electron imports.
 *
 * Owner decree (2026-12-15): after the product is installed, the desktop
 * software must be reachable by DOUBLE-CLICKING something on the person's own
 * desktop. Until now the only way back to the window was the tray — which is
 * invisible if you did not know it exists, and gone the moment Windows
 * overflows the status area. A product you cannot find is a product you close
 * once and forget.
 *
 * Three decisions, made here and testable without starting Electron:
 *
 *   1. WHAT the door points at. The portable build runs from a temp folder
 *      that is re-extracted on every launch, so `process.execPath` is the
 *      wrong address for it — electron-builder exports
 *      PORTABLE_EXECUTABLE_FILE for exactly this reason. A packaged (zip/NSIS)
 *      build points at its own exe. A development run (electron .) gets NO
 *      door: a shortcut into a source tree is not something a user asked for.
 *   2. WHETHER to write it. An existing, working door is left alone — a person
 *      who moved it to a subfolder or renamed it meant to. A door pointing at
 *      a file that is GONE (the old version's exe, deleted by an upgrade) is
 *      replaced: the person still wanted a door, it just stopped opening.
 *   3. HOW each platform spells it. Windows: a .lnk written by the shell.
 *      Linux: a .desktop entry with the exec bit set. macOS: nothing — the
 *      .app bundle IS the door and lives in /Applications already.
 *
 * Everything that touches disk or the OS is injected (`fs`, `shell`), so the
 * tests prove the .lnk options and the .desktop bytes with fakes.
 */

const DOOR_NAME = 'AiDog Desktop';

/** The file name of the door on this platform (null = this platform has none). */
function doorFileName(platform, name = DOOR_NAME) {
  // A door is a fixed name, but nothing here trusts the caller: separators and
  // dot-runs are stripped so a name can never walk out of the desktop folder.
  const clean = String(name || DOOR_NAME)
    .replace(/[\\/:*?"<>|]/g, '')
    .replace(/\.{2,}/g, '')
    .trim()
    .replace(/^\.+|\.+$/g, '') || DOOR_NAME;
  if (platform === 'win32') return `${clean}.lnk`;
  if (platform === 'linux') return `${clean.toLowerCase().replace(/\s+/g, '-')}.desktop`;
  return null;
}

/** Full path of the door, or null where the platform has no such file. */
function doorPath({ platform, desktopDir, name = DOOR_NAME }) {
  const file = doorFileName(platform, name);
  if (!file || !desktopDir) return null;
  return `${String(desktopDir).replace(/[\\/]+$/, '')}/${file}`;
}

/** The Start Menu launcher (Windows taskbar identity when pinned). */
function startMenuPath({ platform, startDir, name = DOOR_NAME }) {
  if (platform !== 'win32') return null;
  const dir = startDir !== undefined ? startDir : '';
  if (!dir) return null;
  const file = doorFileName(platform, name);
  return `${String(dir).replace(/[\\/]+$/, '')}/${file}`;
}

/**
 * What the door should point at.
 *
 * @returns {{target: string, args: string, icon: string, url: string}|null}
 *   null when there is nothing honest to point at (development run, or a
 *   platform whose door is not a file).
 */
function doorTarget({ platform, isPackaged, execPath, portableFile, iconPath, repoDir, residentExe }) {
  if (!doorFileName(platform)) return null;
  if (!isPackaged) return null;
  // A stable resident exe (Windows) outranks the versioned download path so
  // shortcuts never point at a filename that carries an old version number.
  const target = residentExe || portableFile || execPath;
  if (!target) return null;
  // A portable build re-extracts into a temp folder: no arguments are needed
  // (the exe IS the app), and passing the temp path as an argument would hand
  // the next launch a folder that no longer exists.
  return {
    target,
    args: '',
    icon: iconPath || target,
    url: repoDir ? target : target,
  };
}

/** The body of a Linux .desktop entry (the launcher file, not a shortcut). */
function desktopEntry({ name = DOOR_NAME, exec, icon, comment }) {
  const quote = (v) => (/[\s"]/.test(String(v)) ? `"${String(v).replace(/"/g, '\\"')}"` : String(v));
  const lines = [
    '[Desktop Entry]',
    'Type=Application',
    'Version=1.0',
    `Name=${name}`,
    `Comment=${comment || 'The everyday window, a client of your local install'}`,
    `Exec=${quote(exec)}`,
  ];
  if (icon) lines.push(`Icon=${quote(icon)}`);
  lines.push('Terminal=false', 'Categories=Utility;', 'StartupWMClass=aidog-desktop', '');
  return lines.join('\n');
}

/** Read the target out of an existing .desktop entry (best effort, never throws). */
function desktopEntryExec(text) {
  const m = /^Exec=(.*)$/m.exec(String(text || ''));
  if (!m) return '';
  return m[1].trim().replace(/^"(.*)"$/, '$1').replace(/\\"/g, '"');
}

/**
 * Write (or leave) the door.
 *
 * @param {object} opts
 * @param {string} opts.platform        process.platform
 * @param {boolean} opts.isPackaged     app.isPackaged
 * @param {string} opts.desktopDir      the person's desktop folder
 * @param {string} opts.execPath        process.execPath
 * @param {string} [opts.portableFile]  PORTABLE_EXECUTABLE_FILE (portable builds)
 * @param {string} [opts.iconPath]      icon file inside the app
 * @param {object} opts.fs              {existsSync, readFileSync, writeFileSync, chmodSync}
 * @param {object} [opts.shell]         {writeShortcutLink, readShortcutLink} (Windows only)
 * @param {Function} [opts.log]         one line per decision
 * @returns {{action: string, path: string|null, target: string|null, reason: string}}
 *   action is one of create | keep | replace | skip | failed. Every one of
 *   them carries a sentence a person could read, and none of them throws.
 */
function syncDoor(opts) {
  const { platform, isPackaged, desktopDir, fs } = opts;
  const log = typeof opts.log === 'function' ? opts.log : () => {};
  const name = opts.name || DOOR_NAME;
  const done = (action, target, reason, p) => {
    const out = { action, path: p || null, target: target || null, reason };
    log(`desktop door: ${action}${out.path ? ` (${out.path})` : ''} — ${reason}`);
    return out;
  };

  if (platform === 'darwin') {
    return done('skip', null, 'macOS: the app bundle in /Applications is the door');
  }
  const target = doorTarget({ ...opts, name });
  if (!target) {
    return done('skip', null, isPackaged
      ? 'this platform has no desktop file to write'
      : 'development run — a shortcut into a source tree is not something a user asked for');
  }
  const p = doorPath({ platform, desktopDir, name });
  if (!p) return done('skip', null, 'no desktop folder was reported');

  // What is already there?
  let exists = false;
  let current = '';
  let currentIcon = '';
  try {
    exists = !!fs.existsSync(p);
  } catch {
    exists = false;
  }
  if (exists) {
    try {
      if (platform === 'win32' && opts.shell && opts.shell.readShortcutLink) {
        const link = opts.shell.readShortcutLink(p);
        current = (link && (link.target || link.path)) || '';
        currentIcon = (link && link.icon) || '';
      } else {
        current = desktopEntryExec(fs.readFileSync(p, 'utf8'));
      }
    } catch {
      current = '';
    }
    if (current) {
      let alive = false;
      try {
        alive = !!fs.existsSync(current);
      } catch {
        alive = false;
      }
      const oldPortable = /(^|[\\/])aidog-desktop-\d[^\\/]*\.exe$/i.test(current)
        && current !== target.target;
      const iconDiffers = platform === 'win32' && !!currentIcon
        && !!target.icon
        && String(currentIcon).toLowerCase() !== String(target.icon).toLowerCase();
      if (alive && !oldPortable && !iconDiffers) {
        return done('keep', current, 'a working door is already there — it stays where the person put it', p);
      }
    }
    // Either it points at a file an upgrade deleted, an older versioned
    // launcher, or a shortcut whose icon file no longer resolves; replace it
    // in place so the same desktop icon opens the current version.
  }

  try {
    if (platform === 'win32') {
      if (!opts.shell || !opts.shell.writeShortcutLink) {
        return done('failed', target.target, 'no shortcut writer on this platform build', p);
      }
      const ok = opts.shell.writeShortcutLink(p, 'create', {
        target: target.target,
        args: target.args,
        description: `${name} — your local install`,
        icon: target.icon,
        iconIndex: 0,
        appUserModelId: 'im.aidog.desktop',
      });
      if (ok === false) return done('failed', target.target, 'the system refused to write the shortcut', p);
    } else {
      const body = desktopEntry({ name, exec: target.target, icon: target.icon });
      fs.writeFileSync(p, body, { mode: 0o755 });
      if (fs.chmodSync) {
        try {
          fs.chmodSync(p, 0o755);
        } catch {
          /* best effort: some filesystems ignore the bit */
        }
      }
    }
  } catch (err) {
    return done('failed', target.target, `could not write it: ${err && err.message ? err.message : err}`, p);
  }
  // Windows Start Menu launcher: the taskbar resolves AUMID icons beside a
  // matching Start Menu shortcut. Keep it in sync with the desktop door so a
  // portable exe that moved (or a stale temp-folder link left by an old
  // install) never makes the pinned taskbar icon render as a blank page.
  if (platform === 'win32' && opts.shell && opts.shell.writeShortcutLink) {
    const sp = startMenuPath({ platform, startDir: opts.startMenuDir });
    if (sp && sp !== p) {
      let sExists = false;
      try { sExists = !!fs.existsSync(sp); } catch { sExists = false; }
      let sCurrent = '';
      try {
        if (sExists && opts.shell.readShortcutLink) {
          const sl = opts.shell.readShortcutLink(sp);
          sCurrent = (sl && (sl.target || '')) || '';
        }
      } catch { sCurrent = ''; }
      let sAlive = false;
      if (sCurrent) { try { sAlive = !!fs.existsSync(sCurrent); } catch { sAlive = false; } }
      if (!sExists || !sCurrent || !sAlive || sCurrent !== target.target) {
        try {
          opts.shell.writeShortcutLink(sp, sExists ? 'replace' : 'create', {
            target: target.target,
            args: target.args,
            description: `${name} — your local install`,
            icon: target.icon,
            iconIndex: 0,
            appUserModelId: 'im.aidog.desktop',
          });
        } catch { /* Start Menu write is best effort; desktop door already exists */ }
      }
    }
  }
  return done(exists ? 'replace' : 'create', target.target,
    exists ? 'the old door pointed at a file that is gone — replaced'
      : 'first time: a double-click from now on opens the window', p);
}

/**
 * The login-item shape for "start with my computer" (owner ruling: the door
 * ships automatic, starting itself does NOT).
 *
 * A portable build must register the portable exe, not the temp copy it
 * re-extracts from — otherwise the login item points into a folder Windows
 * deletes on exit.
 */
function loginItem({ isPackaged, execPath, portableFile, enabled }) {
  const target = portableFile || execPath;
  const out = { openAtLogin: !!enabled, openAsHidden: false };
  if (isPackaged && target) out.path = target;
  return out;
}

module.exports = {
  DOOR_NAME,
  doorFileName,
  doorPath,
  startMenuPath,
  doorTarget,
  desktopEntry,
  desktopEntryExec,
  loginItem,
  syncDoor,
};
