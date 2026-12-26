/* Car HUB-25: the door on the desktop.
 *
 * The owner's requirement is one sentence — "after install, the person must be
 * able to double-click something on their own desktop" — and the parts that
 * can go wrong are all decisions, not pixels: which file to point at (a
 * portable build lives in a temp folder that is re-extracted every launch),
 * whether to overwrite a door the person moved, and what Windows/Linux each
 * need written. All of that is proved here with fakes, no Electron.
 */
import test from 'node:test';
import assert from 'node:assert/strict';
import { createRequire } from 'node:module';

const require = createRequire(import.meta.url);
const {
  doorFileName, doorPath, doorTarget, desktopEntry, desktopEntryExec, loginItem, syncDoor,
} = require('../door.js');

/** An fs stand-in: a map of path -> content, plus a call log. */
function fakeFs(files = {}, { readThrows = false } = {}) {
  const store = new Map(Object.entries(files));
  const calls = { write: [], chmod: [] };
  return {
    store, calls,
    existsSync: (p) => store.has(p),
    readFileSync: (p) => {
      if (readThrows) throw new Error('EACCES');
      return store.get(p);
    },
    writeFileSync: (p, body, opts) => {
      calls.write.push({ path: p, body, mode: opts && opts.mode });
      store.set(p, body);
    },
    chmodSync: (p, mode) => calls.chmod.push({ path: p, mode }),
  };
}

function fakeShell({ reads = {}, writeOk = true } = {}) {
  const calls = [];
  return {
    calls,
    readShortcutLink: (p) => {
      if (!(p in reads)) throw new Error('not a shortcut');
      return reads[p];
    },
    writeShortcutLink: (p, op, options) => {
      calls.push({ path: p, op, options });
      return writeOk;
    },
  };
}

const DESKTOP = '/home/ada/Desktop';
const EXE = '/opt/aidog/aidog-desktop';

test('the door is a .lnk on Windows and a .desktop entry on Linux', () => {
  assert.equal(doorFileName('win32'), 'AiDog Desktop.lnk');
  assert.equal(doorFileName('linux'), 'aiDog-desktop.desktop'.toLowerCase());
  assert.equal(doorFileName('darwin'), null);
  assert.equal(doorPath({ platform: 'win32', desktopDir: `${DESKTOP}/` }), `${DESKTOP}/AiDog Desktop.lnk`);
  assert.equal(doorPath({ platform: 'darwin', desktopDir: DESKTOP }), null);
});

test('a name that would escape the folder never becomes a path part', () => {
  assert.equal(doorFileName('win32', '../../etc/passwd'), 'etcpasswd.lnk');
  assert.equal(doorPath({ platform: 'win32', desktopDir: DESKTOP, name: 'a/b' }), `${DESKTOP}/ab.lnk`);
});

test('a portable build points at the portable exe, not the temp copy', () => {
  const t = doorTarget({
    platform: 'win32', isPackaged: true, execPath: 'C:/Temp/1a2b/aidog-desktop.exe',
    portableFile: 'C:/Users/ada/Downloads/aidog-desktop-0.5.181-win-x64.exe',
  });
  assert.equal(t.target, 'C:/Users/ada/Downloads/aidog-desktop-0.5.181-win-x64.exe');
  assert.equal(t.args, '');
});

test('a Windows stable resident exe outranks the versioned download path', () => {
  const t = doorTarget({
    platform: 'win32', isPackaged: true,
    execPath: 'C:/Temp/123/AiDog Desktop.exe',
    portableFile: 'C:/Users/ada/Downloads/aidog-desktop-0.5.214-win-x64.exe',
    residentExe: 'C:/Users/ada/AppData/Local/Programs/AiDog Desktop/AiDogDesktop.exe',
  });
  assert.equal(t.target, 'C:/Users/ada/AppData/Local/Programs/AiDog Desktop/AiDogDesktop.exe');
});

test('a packaged build points at itself, and a development run gets no door', () => {
  assert.equal(doorTarget({ platform: 'linux', isPackaged: true, execPath: EXE }).target, EXE);
  assert.equal(doorTarget({ platform: 'linux', isPackaged: false, execPath: EXE }), null);
  assert.equal(doorTarget({ platform: 'darwin', isPackaged: true, execPath: '/Applications/AiDog.app' }), null);
});

test('the Linux entry is a launcher a person can read', () => {
  const body = desktopEntry({ exec: '/opt/my dog/aidog', icon: '/opt/my dog/icon.png' });
  assert.match(body, /^\[Desktop Entry\]$/m);
  assert.match(body, /^Type=Application$/m);
  assert.match(body, /^Name=AiDog Desktop$/m);
  assert.match(body, /^Exec="\/opt\/my dog\/aidog"$/m);
  assert.match(body, /^Icon="\/opt\/my dog\/icon.png"$/m);
  assert.match(body, /^Terminal=false$/m);
  assert.equal(desktopEntryExec(body), '/opt/my dog/aidog');
  assert.equal(desktopEntryExec(''), '');
});

test('first run writes the door, and says so in one line', () => {
  const fs = fakeFs({});
  const shell = fakeShell();
  const lines = [];
  const START = '/home/ada/AppData/Roaming/Microsoft/Windows/Start Menu/Programs';
  const r = syncDoor({ platform: 'win32', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, iconPath: 'C:/Users/ada/AppData/Roaming/aidog-desktop/icon.ico',
    startMenuDir: START, shell, fs, log: (l) => lines.push(l) });
  assert.equal(r.action, 'create');
  assert.equal(r.path, `${DESKTOP}/AiDog Desktop.lnk`);
  assert.equal(shell.calls.length, 2);
  assert.equal(shell.calls[0].op, 'create');
  assert.equal(shell.calls[0].options.target, EXE);
  assert.equal(shell.calls[0].options.args, '');
  assert.equal(shell.calls[0].options.appUserModelId, 'im.aidog.desktop');
  assert.equal(shell.calls[1].path, `${START}/AiDog Desktop.lnk`);
  assert.equal(shell.calls[1].options.target, EXE);
  assert.equal(shell.calls[1].options.icon, 'C:/Users/ada/AppData/Roaming/aidog-desktop/icon.ico');
  assert.equal(lines.length, 1);
  assert.match(lines[0], /desktop door: create/);
});

test('a working door is left where the person put it', () => {
  const link = `${DESKTOP}/AiDog Desktop.lnk`;
  const shell = fakeShell({ reads: { [link]: { target: '/moved/here/aidog-desktop' } } });
  const fs = fakeFs({ [link]: 'binary', '/moved/here/aidog-desktop': 'binary' });
  const r = syncDoor({ platform: 'win32', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, shell, fs });
  assert.equal(r.action, 'keep');
  assert.equal(r.target, '/moved/here/aidog-desktop');
  assert.equal(shell.calls.length, 0);
});

test('a door left pointing at a deleted version is replaced', () => {
  const link = `${DESKTOP}/AiDog Desktop.lnk`;
  const shell = fakeShell({ reads: { [link]: { target: '/old/0.5.180/aidog-desktop' } } });
  const fs = fakeFs({ [link]: 'binary' });          // the old exe is gone
  const r = syncDoor({ platform: 'win32', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, shell, fs });
  assert.equal(r.action, 'replace');
  assert.equal(shell.calls[0].options.target, EXE);
});

test('an unreadable door is replaced, not trusted', () => {
  const link = `${DESKTOP}/AiDog Desktop.lnk`;
  const shell = fakeShell();                        // readShortcutLink throws
  const fs = fakeFs({ [link]: 'binary' });
  const r = syncDoor({ platform: 'win32', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, shell, fs });
  assert.equal(r.action, 'replace');
});

test('Linux writes an executable entry and leaves a live one alone', () => {
  const p = `${DESKTOP}/aidog-desktop.desktop`;
  const fs = fakeFs({});
  const r = syncDoor({ platform: 'linux', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, fs });
  assert.equal(r.action, 'create');
  assert.equal(fs.calls.write[0].mode, 0o755);
  assert.equal(fs.calls.chmod[0].mode, 0o755);
  assert.match(fs.store.get(p), new RegExp(`^Exec=${EXE}$`, 'm'));

  const fs2 = fakeFs({ [p]: `[Desktop Entry]\nExec=${EXE}\n`, [EXE]: 'binary' });
  const r2 = syncDoor({ platform: 'linux', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, fs: fs2 });
  assert.equal(r2.action, 'keep');
  assert.equal(fs2.calls.write.length, 0);
});

test('every refusal is a sentence, and none of them throws', () => {
  const dev = syncDoor({ platform: 'win32', isPackaged: false, desktopDir: DESKTOP,
    execPath: EXE, shell: fakeShell(), fs: fakeFs({}) });
  assert.equal(dev.action, 'skip');
  assert.match(dev.reason, /development run/);
  assert.equal(dev.path, null);

  const mac = syncDoor({ platform: 'darwin', isPackaged: true, desktopDir: DESKTOP,
    execPath: '/Applications/AiDog.app', fs: fakeFs({}) });
  assert.equal(mac.action, 'skip');
  assert.match(mac.reason, /\/Applications/);

  const noDir = syncDoor({ platform: 'linux', isPackaged: true, desktopDir: '',
    execPath: EXE, fs: fakeFs({}) });
  assert.equal(noDir.action, 'skip');
  assert.match(noDir.reason, /desktop folder/);

  const refused = syncDoor({ platform: 'win32', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, shell: fakeShell({ writeOk: false }), fs: fakeFs({}) });
  assert.equal(refused.action, 'failed');
  assert.match(refused.reason, /refused to write/);

  const throwing = syncDoor({ platform: 'linux', isPackaged: true, desktopDir: DESKTOP,
    execPath: EXE, fs: { existsSync: () => false, writeFileSync: () => { throw new Error('EROFS'); } } });
  assert.equal(throwing.action, 'failed');
  assert.match(throwing.reason, /EROFS/);
});

test('start-with-my-computer points at the exe a person actually has', () => {
  assert.deepEqual(loginItem({ isPackaged: true, execPath: EXE }), { openAtLogin: false, openAsHidden: false, path: EXE });
  const portable = loginItem({ isPackaged: true, execPath: 'C:/Temp/x/aidog-desktop.exe',
    portableFile: 'C:/Users/ada/aidog-desktop-0.5.181-win-x64.exe', enabled: true });
  assert.equal(portable.path, 'C:/Users/ada/aidog-desktop-0.5.181-win-x64.exe');
  assert.equal(portable.openAtLogin, true);
  assert.equal(loginItem({ isPackaged: false, execPath: EXE }).path, undefined);
});


test('a shortcut to an older version or wrong icon is refreshed in place', () => {
  const link = `${DESKTOP}/AiDog Desktop.lnk`;
  const oldExe = 'C:/Users/ada/Downloads/aidog-desktop-0.5.191-win-x64.exe';
  const newExe = 'C:/Users/ada/Downloads/aidog-desktop-0.5.192-win-x64.exe';
  const shell = fakeShell({ reads: { [link]: {
    target: oldExe, icon: 'C:/Temp/x/resources/app.asar/assets/icon.ico' } } });
  const fs = fakeFs({ [link]: 'binary', [oldExe]: 'binary' });
  const r = syncDoor({ platform: 'win32', isPackaged: true, desktopDir: DESKTOP,
    execPath: 'C:/Temp/x/aidog-desktop.exe', portableFile: newExe,
    iconPath: 'C:/Users/ada/AppData/Roaming/aidog-desktop/icon.ico', shell, fs });
  assert.equal(r.action, 'replace');
  assert.equal(shell.calls[0].options.icon,
    'C:/Users/ada/AppData/Roaming/aidog-desktop/icon.ico');
  assert.equal(shell.calls[0].options.target, newExe);
});
