# Screen reading — the eyes (car V-7a), and the hands (car V-7b)

Status: eyes shipped in car V-7a (0.5.181); hands shipped in car V-7b
(0.5.181). Module `mycore/eyes.py`; tool `eyes`
in `mycore/tools.py`; contract `web/server.py` (`GET /api/eyes`,
`settings.eyes.enabled`); console card `#eyesCard` (General tier).
Companion pages: [action_ladder.md](action_ladder.md) (which step a task is
allowed to use), [approval_broker.md](approval_broker.md) (who is allowed to
say yes), [capabilities.md](capabilities.md) (the capability snapshot).

V-7a gave the dog **eyes and no hands**: it can list what is on screen —
window title, control roles, control names — and nothing else. There is no
click, no keystroke, no mouse move, no screenshot, no window activation, and no
image encoding anywhere in that read path; the lane pins it against the source
text, the same way the x402 car pins its own missing send path. V-7b then added
two verbs (see §9) that still cannot do any of those things: a hand names a
control and uses its accessibility pattern, so no coordinate, no key and no
window activation exists anywhere in the file.

## 1. Why the eyes come first

The suggested order was V-6 (suggest the next step from what is on screen) and
V-5 (learn a routine by watching one). Both were queued *before* V-7 (screen
control), and both are unreachable in that order: "point at this button" needs
a button that has been named, and a watched routine needs the same reading.
Building them first would have fabricated the object they talk about.

So V-7 is split, and only the read half ships now:

| Half | What it is | State |
|---|---|---|
| **V-7a — the eyes** | read the focused window's controls, bounded, read-only | **this car** |
| V-7b — the hands | click / type / activate, per-action confirm | not built, not started |

The order matters for the same reason the approval broker exists: a thing that
can read is a witness, and a thing that can act must be able to be stopped.

## 2. What a look actually returns

One look is one bounded list. The helper is Windows UI Automation, driven by
PowerShell through `-EncodedCommand` (a base64 UTF-16LE script, never a `-Command`
string a shell could re-interpret), and the parsing is a **pure function**:

- `WINDOW <title>` — the focused window's title, cut at 120 characters.
- one row per control: index, role, name (cut at 80 characters).
- only roles a person can use or read reach the caller — buttons, edits, menus,
  lists, links, documents, check boxes, combo boxes, list items, text, tabs,
  and their close relatives. Decoration (images, panes, separators, scroll
  bars, tooltips) is dropped before the caller sees it.
- the ceiling is **200 elements**; the default page is **40**. A window with
  3 000 controls returns 200 and says `truncated: true` — a screen can never
  arrive larger than promised, so a stranger's window cannot flood a prompt.

`NOWINDOW` is a sentence ("no window has focus"), not an empty screen: an empty
answer and "nothing has focus" are different facts and are spelled differently.

## 2b. The pointer (car V-6)

One more fact can ride the SAME read: where the pointer is, and the control it
rests on. The helper asks Windows for the cursor position and asks the
accessibility tree what sits under that point, walking up to the nearest thing a
person could act on (a point usually lands on an inner `Text` inside a
`Button`). The role list it walks up through is injected from this module's own
`ROLE_KEEP`, so the two halves cannot drift apart.

This is still a read. A position is a number, asking a window what is under a
point does not move the point, and the source is pinned to say so: no
`SetCursorPos`, no `SendKeys`, no `mouse_event`, no `keybd_event`, no
`element.click(`, no `SetForegroundWindow`.

**Why it is not an ambient watcher.** The prior art survey described an agent
that watches the pointer and offers a suggestion while a person works. That is
refused here on arithmetic, not on principle: one read is a process spawn
(hundreds of milliseconds of a real machine), so polling it to save a person one
sentence costs more than the sentence. Instead the person **points and asks
once** — the pointer is already where they are looking. In the window, that is
one press: the palette row "what is under my pointer?" fills the box you are
typing in and puts the caret there. It does **not** send, because a sentence
that types and sends on its own is an action nobody reviewed, and the sentence
is often only the beginning ("…is this the thing that uploads?").

**Four ways it can answer, and all four are sentences:**

| the helper said | the caller is told |
|---|---|
| `HIT Button Save` | `pointer: 1994,603 over Button: Save` |
| `HITWINDOW` | `… the pointer is over the window itself, not a control` |
| `HITNONE` | `… the pointer is over nothing this build can name` |
| `HITERR <type>` | `… the pointer could not be tested (<type>)` |
| `CURSORUNKNOWN` | `pointer — the pointer position could not be read` |

An unnamed control is still named as a control (`over Button: (unnamed)`),
because it is exactly the thing a person can press without being told what it
does. A read nobody asked about carries no pointer key at all; a windowless read
still keeps the pointer it did read; and junk coordinates never become a
position.

## 3. The switch is the permission

`settings.eyes.enabled` ships **false**, and it is a single boolean — nothing
else in the block, no allow-list to half-fill, no "remember this window".

With it off, `look()` refuses **and no process is spawned**. That is asserted by
a spy runner, not by a comment: the refusal happens before the helper is
started, so "off" is not a promise about what the output says, it is a fact
about what ran.

A role word this build does not know is refused **by name** before the helper
starts:

```
this build has no role called 'Teleport' — ask for one of: Button, CheckBox, …
```

The pure parser would silently ignore the word, and that is worse: an empty
screen and a wrong word would look the same to whoever asked.

## 4. Honest platform answers

| Platform | Answer |
|---|---|
| Windows + PowerShell | `backend: uia`, available |
| Windows without PowerShell | not available, and the sentence names PowerShell |
| macOS | not available — this build has no tested reader for it |
| Linux | not available — `backend` is empty, nothing is guessed |

A platform is never mapped onto a reader it does not have. `probe()` answers
capability only: `enabled`, `platform`, `backend`, `available`, `why`,
`max_elements`, `default_limit` — no window, no names, no count of them.

## 5. Failures are sentences

- The helper does not answer within 20 s → `the screen reader did not answer in
  time`, not a hang.
- The helper cannot start → `could not start …`, no traceback.
- The helper exits non-zero **with no output** → retried once; this is the
  measured one-time PowerShell module load on a cold host.
- The helper exits non-zero **with output** → never retried, never silently
  doubled: one attempt, one sentence.

## 6. What the caller is told

`render()` turns a parsed screen into a compact prompt line: `(unnamed)` for a
control with no accessible name, `no controls` for a window with none, and the
ceiling named when the list was cut. Nothing is written to disk, nothing is
logged, and no window is read unless something asks — there is no polling and
no watcher.

## 7. The console is a reader

`GET /api/eyes` returns the capability block (tokenless, like every read on the
console), and there is **no write route**: `POST /api/eyes` is a 404. A page
cannot ask for a look, so the only way to read a screen is a turn that decides
to. The card states what the permission means ("it can only LOOK"), shows the
current backend name, and says `not saved yet` when the checkbox is moved but
the save has not happened.

## 8. Standing gates

- `python3 -m mycore.tests.run` → **5738/5738** (`test_eyes` 42 legs,
  `test_pointer` 22 legs, `test_hands` 30 legs, `test_routines` 44 legs)
- `python3 tests/web_console_p3.py` → **1238/1238** (V-5 +7)
- `python3 tests/frontend_touch4.py` → **1364/1364** (`test_eyes` EY-1…EY-13,
  `test_pointer_ask` PT-1…PT-10, `test_routine_card` RC-1…RC-10)
- locale packs **3132** keys per pack

The lanes: core `hands:` (two verbs and no third, the module scanned for
`SetCursorPos`/`SendKeys`/`mouse_event`/`keybd_event`/`SetForegroundWindow` and
for `.Click(`, every parameter refusal happening before a process is spawned, a
bounded value, a role that must be one word, a name alone being enough, the
command quoting a window title with spaces and a value with an apostrophe, all
six helper answers including `NEAR` (a wrong role teaching the real one) and
`AMBIG` (three sharing a name = nothing was pressed), the eyes switch refusing
with its own sentence, `DOIT=0` for a plan versus `DOIT=1` only with `--yes`,
`run_bash` refusing the verb while allowing `look`/`plan`, and the done/failed
sentences); core `eyes:` (the switch as the only permission, off refusing before
any process starts, a typo refused by name, the parser total over `None` /
numbers / binary junk, the role filter, the 200-element ceiling and the 80/120
character cuts, the platform table, `probe()` carrying capability only, the
encoded-script argv shape, the cold-start retry, a failure with output never
retried, the hung and unstartable sentences, `render()`'s three shapes, and the
source scan proving there are no hands); smoke +8 (the tokenless read, off by
default, no screen in the answer, the settings round trip through HTTP, a
non-boolean and an unknown field each refused by name, `POST /api/eyes` not a
route); frontend EY-1…EY-13 (the card in a real browser, en and zh: the
checkbox prefills from settings, moving it says `not saved` without claiming to
have saved, one save reaches the server once, the state line names the backend,
a missing reader is stated as missing rather than broken, an unreachable
endpoint reads as unknown instead of off, and zero page errors).

## 9. The hands (car V-7b)

Two verbs, and the design is in what they cannot express.

| verb | what it does | how |
|---|---|---|
| `activate` | presses one control | the control's `InvokePattern` |
| `setvalue` | writes text into one field | the field's `ValuePattern` (bounded at 200 characters, refused when `IsReadOnly`) |

What does **not** exist, by construction:

- **No coordinates.** An action is addressed by the same triple a READ reports —
  window title, role, name — and the helper resolves it under that window. There
  is no way to say "click at 480,320", so there is no way to click the thing
  next to the thing a person meant.
- **No keystrokes.** Nothing synthesizes input; `setvalue` writes a whole value
  through the field's own pattern. Typing into "whatever has focus" is how an
  agent writes half a sentence into somebody else's chat.
- **No window activation.** The window is found by title, never raised: taking
  focus from a person is an action too.

Four refusals, each a sentence instead of a guess:

| the helper says | what a person reads |
|---|---|
| `NOWINDOW` | `no window matches '…'` |
| `NONE` (+`NEAR`) | `no Button named 'X' — that name belongs to a Pane here, so ask for Pane` |
| `AMBIG` (+`CAND`) | `3 Button share the name 'OK' — that is two different buttons, so nothing was pressed` |
| `NOPATTERN` | `this Document does not support ValuePattern …` / `this Edit is read-only` |

The `NEAR` row is the one a real machine taught us: Windows 11's Notepad is a
`Document` (RichEdit), and a WinForms button reports as `Pane`. A role word this
build has never seen must therefore TEACH the real role rather than dead-end,
and the hands accept any single-word role token (the read's display filter is a
different question from what can be acted on).

### Three locks, in the order a person meets them

1. **The eyes switch.** Hands ride `settings.eyes.enabled`; off means the
   refusal is `the eyes are off — the owner turns them on in Settings → Eyes`,
   and nothing is spawned.
2. **`--yes` on the command line.** Without it the same resolution runs with
   `DOIT=0` and the answer is a *plan*: what would be touched, and the exact
   line that would do it.
3. **`run_bash` refuses the verb.** `python3 -m mycore.eyes act …` is in the C3
   high-risk shape list, so no model can press a button by shelling out — the
   hands are a human act, and the refusal says so. `look` and `plan` stay
   allowed: proposing is the point of a plan.

The console has **no** hands: `POST /api/eyes` is still a 404 and no page can
ask for an action. Hands are a terminal verb, deliberately — see
[approval_broker.md](approval_broker.md) for the same shape on the queue.

### What a real machine proved (2026-12-15, Windows 11)

A WPF probe window (`Probe Button` / `Probe Box`, automation ids `aidog_btn` /
`aidog_box`) was driven end to end through the shipped script:

- dry run → `DONE activate Button Probe Button aidog_btn False` (resolved, not
  clicked);
- real run → `DONE … True`, and the app's own click handler wrote
  `clicked 15:12:51` to a file;
- `setvalue` → `DONE setvalue Edit Probe Box aidog_box True` (before: empty),
  and the next resolve read back `hello from the hands`;
- a wrong role → `NEAR Pane Probe Button` then `NONE Button Probe Button`;
- Notepad's editor → `NOPATTERN ValuePattern` (a document is not a value field).

One host detail worth remembering: a **WSL** python calling `powershell.exe`
does not pass new environment variables across the boundary unless they are
listed in `WSLENV` — the hands ship for native Windows, where the child
environment is passed normally, and the verification above listed them
explicitly.

## 10. Routines — do it once, then say it in one command (car V-5)

The beginner pain this closes is not "the dog cannot press a button" (§9 gave
it hands). It is that pressing the same four buttons every week means
describing four buttons every week, in order, without forgetting one.

So a routine is **learned from watching**, not written from a config file:
every confirmed act is journalled (`state/eyes_acts.jsonl`, capped at 200
rows), and `learn` turns the last N of them into a named sequence.

```bash
python3 -m mycore.routine list                      # what this machine remembers
python3 -m mycore.routine learn import-doc --last 3  # the last 3 presses become it
python3 -m mycore.routine show import-doc            # what it will press, in order
python3 -m mycore.routine run import-doc --yes       # press them, one resolution each
python3 -m mycore.routine forget import-doc
```

### Three boundaries, each of them a design decision

| boundary | why |
|---|---|
| **A routine presses controls; it never types.** `setvalue` is refused at learn time with a sentence. | A routine file that could hold text is a file that could hold a password somebody typed once. Typing stays a single hand. |
| **Running one is still an act.** Every step goes through `eyes.act(..., yes=…)`. | The eyes switch, `--yes` and the `run_bash` refusal apply per step, so a routine is not a shortcut around the locks — it is a shorter way to obey them. A refusal stops the routine at that step: pressing the rest of a sequence whose next button was not there is how a half-finished routine leaves a program in a state nobody described. |
| **The console can only read.** `GET /api/routines` lists; `POST`/`PUT` are 404. | A page that can start a routine is a page that can press five buttons. |

A **plan** (`run` without `--yes`) resolves every step through the read-only
half (`eyes.plan`), so it says which control is missing *before* anything is
touched, and it says in words that nothing was pressed.

The CLI exits **2** when a run stopped before its last step (a script must be
able to notice) and **0** for a plan (informational).

### Storage

`<state>/routines.json`, written atomically (a half-written routine is a
routine that runs half of itself), at most 50 routines of at most 20 steps
each. A corrupt store reads as *empty*, never as a crash: the console's card
must survive a bad file.

### Tests

Core `routines:` (44 legs) pins the name grammar, the presses-only rule (a
`setvalue` step is refused), the step cap with both numbers, learning from the
journal in press order while skipping anything that is not a press, `--last`
counting presses (and naming both numbers when it asks for more than exist),
the read model carrying a command and no value, a plan resolving but pressing
nothing, a refusal stopping the routine at that step with the hands' own
sentence, `run_bash` refusing `run` while allowing `list`/`show`, no tool in
the catalog being able to start one, and a corrupt store being tolerated.
Smoke adds the read-face shape (tokenless, `read_only: true`, the command
ending in `--yes`, no `value` and no `SendKeys` anywhere in the payload, and
`POST`/`PUT` answering 404). Frontend `RC-1..RC-10` drives the card: a learned
routine with its size and command, the copy button writing only the clipboard,
an empty machine teaching the one command that learns one, the Chinese
console writing the Chinese sentence.

## Not in this car

- Any coordinate click, keystroke, mouse event, screenshot or window
  activation (all still absent after V-7b: a hand names a control).
- Moving the pointer, or a background watcher that offers suggestions (refused
  on cost — see §2b).
- macOS and Linux readers.
- Reading a window that does not have focus, or polling.
- Storing anything that was read.
