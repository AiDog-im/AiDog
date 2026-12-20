# What changed — a new version is something you can read

Car ANNOUNCE-1 (release 0.5.181). Source of the requirement: the owner's own
complaint, in the words of the update banner it produced. The console could
say *that* a version existed and never *what* it contained: the banner printed
`versionData.notes.slice(0, 90)` — the first ninety characters of a markdown
document, which is a heading cut mid-word. The full note was on disk, in the
release, and no surface in the product could show it.

Two smaller failures came from the same blind spot:

- the dismissal was `sessionStorage["aidog_upd_dismiss"]` — a tab's memory. Close
  the browser and the same release note came back, so "I have read this" was
  never true for more than one tab;
- the desktop window had no update surface at all. Somebody who lives in the
  window could run a months-old build and never be told.

## What happens, in the owner's words

1. A release ships. `release.json` carries `notes` (English, markdown) and —
   when somebody translated it — `notes_zh`.
2. The console shows the banner it always showed, but the one line in it is now
   the note's **first sentence**, with the markdown syntax taken off, instead of
   a ninety-character slice (`**The progress read was frozen**` used to print as
   `**The progress read was frozen. The console caches its version answer for`).
3. `WHAT'S NEW` opens the whole note in a dialog: headings, paragraphs and list
   items, in the language you are reading the console in.
4. You press `GOT IT`. That writes one version string —
   `settings.update.dismissed = "<version>"` — and the banner steps aside. It
   stays aside across restarts and across surfaces, because both surfaces write
   the same key. The next release announces itself, since the stored word no
   longer matches.
5. The desktop window carries a `NEW v0.5.181` chip beside its own version
   number. It opens the same note, in the same language, and writes the same
   stored choice.

## Surfaces

- `web/static/notes.js` — the renderer, shared by both pages. `toBlocks(md)`
  splits a note into heading / paragraph / list-item blocks; `pick(doc, lang)`
  chooses the reader's language and reports whether only English exists;
  `headline(md)` is the banner's one line; `inline()` strips `**bold**`,
  `*italic*`, `` `code` `` and links. Every block is built with
  `createTextNode` — a release manifest is somebody else's file, and nothing in
  it may become markup.
- `web/static/index.html` + `app.js` + `style.css` — the banner's `WHAT'S NEW`
  button and the `#updNotes` dialog; `renderVersion()` now reads
  `settings.update.dismissed`; `updDismiss()` POSTs the choice with the Bearer
  and keeps a session-only hide if the write is refused (an unrecordable choice
  still hides the banner, and says so).
- `desktop/app/index.html` + `app.js` + `app.css` — the `#aUpd` chip and the
  `#updPanel` overlay, painted from the same `/api/version` read.
- `web/server.py` — `DEFAULT_SETTINGS.update = {"dismissed": ""}`,
  `ALLOWED_TOP` gains `"update"`, `DISMISSED_RE` bounds the stored word (a
  version, or empty), `VERSION_NOTE_MAX = 20000` bounds each note, and
  `_version_note()` hands on a string or nothing.
- `release.json` — `notes_zh` is the optional second body.

## The rules, and why they are the rules

- **A missing translation is said out loud.** A zh console asking for
  `notes_zh` on a release that has none shows the English body AND a line that
  says it is English only. Handing a Chinese reader English silently is the
  defect this pins; inventing a Chinese body is worse.
- **Notes are text, never markup.** `<script>alert(1)</script>` in a manifest
  renders as those characters. There is no renderer library, no `innerHTML`,
  and no `href` built from a note.
- **Both bodies are bounded at the same number the server enforces**
  (`MAX_CHARS = 20000` in `notes.js`, `VERSION_NOTE_MAX` in the server): one
  release note can never be a way to hang a page.
- **Dismissed means dismissed everywhere.** One version string in settings,
  read by both surfaces. A per-tab memory is not a decision, it is a delay.
- **The choice is written, and the write is honest.** If the POST fails (401,
  offline), the banner still hides for this tab and a toast says the choice was
  not saved, because silently re-announcing tomorrow is worse than telling the
  truth now.
- **A release with no note shows no door.** `WHAT'S NEW` appears only when the
  release actually published one; an empty `notes` is not a note.

## Settings

`update.dismissed` — one version string (`0.5.181`) or empty (`""`, the shipped
default, meaning nothing is dismissed). The block refuses an unknown key
(`unknown update key: …`), a non-string, a value with spaces and a value over
40 characters, each with its own sentence, because a typo must not look like a
working switch.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **5912/5912** ·
  `python3 tests/web_console_p3.py` → **1283/1283** ·
  `python3 tests/frontend_touch4.py` → **1364/1364** · locale packs **3353**
  keys per pack.

The lanes: smoke +14 (both note fields in every shape the version read can answer, the
absent `notes_zh`, the bounds and the non-string refusal, and the settings
block's round trip plus its five refusals);
frontend AN-1…AN-16 (the banner line is a sentence, the dialog renders headings
and list items as text, a hostile tag stays literal, dismissing writes settings
and remembers across a reload, a zh release reads in Chinese with no notice, a
zh reader on an English-only release gets both the English body and the
sentence that says so, and the window carries the chip, the same note and the
same stored choice); desktop `notes.test.mjs` +7 (the renderer alone, in Node:
block splitting, inline syntax removal, the whole-sentence headline, the
language pick both ways, and both bounds).

## Not in this car

- No history of past releases in the product — the note shown is the one the
  installed version is being offered, not an archive (the site keeps that).
- No markdown beyond headings, paragraphs, list items and inline emphasis
  (tables, images and code fences stay as their plain text).
- The note is not translated on the fly: a release without `notes_zh` is
  English, and says so.
