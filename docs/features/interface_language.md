# Interface language — a language must be named in its own language

Car I18N-1 (release 0.5.181). Source of the requirement: the owner's standing
brief — polish the product for somebody meeting it for the first time. The
language setting existed on both surfaces; what a beginner could not do was
*find* it, and what a screen reader heard was in the wrong language.

Four separate dead ends, all of the same shape:

- the desktop window's settings sheet (model, budget, language) could only be
  opened from the **deck** — one of four layouts — with a gear, or from any
  layout by knowing `⌘,`. A fresh install lands on the one-orb window, which
  had no visible way in at all;
- that sheet's language chips were labelled from the pack currently loaded, so
  a Chinese reader sitting in an English window had to recognise the English
  word `Chinese` to reach Chinese — the one label that must work without
  reading the interface was the only one that required it;
- the console's toggle said `ZH` — a language **code**, not a name;
- `#dOrbBtn` carried `data-i18n-aria` and nothing in `applyI18n()` read it, so
  a Chinese window announced *"Talk by voice"* to a screen reader. One surface
  in two languages is a half-translated window, and the half a blind person
  hears is the half that matters most.

## What happens, in the user's words

1. **Every layout has one door.** The one-orb window, the cockpit, the studio
   and the deck each carry the same 24 px gear, bound by one shared hook
   (`[data-settings]`), opening the single settings sheet. The first-steps card
   says so in words: *"the gear (or ⌘,) opens settings"*.
2. **A language names itself.** The chips read `English` and `中文` whatever
   language you are in; the tooltip says what the chip means in the language you
   are reading. The console's toggle shows its **target** — `中文` while you read
   English, `English` while you read 中文 — and its accessible name states the
   whole action (`Switch the interface to Chinese` / `把界面切换成 English`).
3. **One click repaints everything**, including what is not on screen: `html[lang]`,
   every `data-i18n`, every placeholder, every `title`, the status sentence, the
   sheet you are standing in — and now every `data-i18n-aria`.
4. **The choice is one stored fact** (`settings.language`), written once by
   whichever surface you used, and obeyed by the other: a window opened later
   starts in that language with its chips already the right way round.

## Surfaces

- `desktop/app/index.html` — one `<button … data-settings>` per scene
  (`presence`, `cockpit`, `studio`, `deck`), each labelled from the pack.
- `desktop/app/app.js` — `bind()` attaches `openSettings` to every
  `[data-settings]` (the deck's `#bSetBtn` included, so no layout can quietly
  lose a door the others gained); `applyI18n()` gained the `[data-i18n-aria]`
  branch; `paintModels()` labels each chip with its autonym and keeps the
  current-language word as the tooltip; `paintVersion()` shortens the release
  chip to the version alone when the footer cannot hold the whole sentence.
- `desktop/app/app.css` — `.setgear` (24 px, the smallest honest target, shared
  by all four layouts). The cockpit's door sits in the band's right corner, not
  in the rail's footer: that footer is 215 px wide and already carried the
  console button, the version and the release chip — its three items needed 249
  and the chip's tail hung past the rail into the canvas, which no gate noticed.
  Nothing in it may shrink any more (a squeezed chip showed only its arrow
  glyph) and nothing may hang out, so the chip keeps its whole sentence and
  takes its own line when the row is full.
- `web/static/app.js` + `index.html` — the console toggle's visible text is the
  target language's autonym; `title`/`aria-label` carry the pack sentence. The
  static HTML ships `&#20013;&#25991;` as the pre-script fallback (entities, so
  the file stays free of CJK and the source-language gate stays strict).
- `overlay/locales/{en,zh}.json` — `ctl.langBtn` changed role from a code
  (`ZH`/`EN`) to a sentence about the action; `hub.first.s3` now names the gear.

## The rules, and why they are the rules

- **A language is written in its own script.** Any other rule assumes the
  reader can read the language they are trying to leave.
- **A setting needs a visible door in every layout it governs.** A keyboard
  shortcut is a door for people who already know the building. The decks are
  different layouts of one window; the sheet is one sheet; the door is repeated,
  not the setting.
- **Announced names are copy.** `data-i18n-aria` is repainted exactly like
  `data-i18n`; an `aria-label` outside the pack is an untranslated string that
  tests will not see and reviewers do not read.
- **The window writes the language once.** Opening a window must never POST a
  language of its own — it is a view of the console's setting, so it can only
  disagree with it.
- **Cramped space takes another line, never a clip.** A footer that cannot hold
  its items gives one of them a second row: nothing is truncated, nothing hangs
  over the canvas, and no measurement heuristic decides what a person may read.
  A door belongs where there is room for it, not in the tightest corner of the
  window.

## Settings

No new keys. `language` is the existing top-level setting (`""` = ask this
machine, `en`, `zh`), written by both surfaces and read at boot before anything
is painted.

## Standing gates

- **Standing gates**: `python3 -m mycore.tests.run` → **5912/5912** ·
  `python3 tests/web_console_p3.py` → **1285/1285** ·
  `python3 tests/frontend_touch4.py` → **1364/1364** · locale packs **3359**
  keys per pack.

The lane: frontend WL-1…WL-16 (twenty-two checks) — the default layout's door is
visible and 24 px, it opens the shared sheet, each chip is named in its own
language with the choice stated by `aria-pressed` and the current-language word
in the tooltip, one click repaints window + placeholder + status + sheet, the
orb's announced name and tooltip follow, exactly one language write happens, a
stored `zh` window opens Chinese with its chips flipped and writes nothing, the
cockpit and studio gained a door and the deck kept its own, the cockpit door sits
in the band's right corner on the clock's row while the rail footer wraps its
release chip rather than spilling past its edge, and the console's toggle names
its target both before and after the switch.

## Not in this car

- No new languages: the packs that ship are the packs that ship (`en`, `zh`).
- No language switch inside the HUD bar (460 × 64 px) — the window has a
  settings door, the bar does not need a second one.
- No translation of model-authored text, artifacts or conversation titles —
  interface copy only, exactly as the packs define it.
