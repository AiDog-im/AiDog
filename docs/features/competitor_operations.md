# prior art Operations: UI doors, cross-process wiring, retention and tests

This document covers the follow-up engineering work after the P1/P2 capability
wave: every backend feature that previously only had an HTTP route now has an
operator surface and lifecycle wiring.

## Operations panel (Console + Desktop)

Both the web console topbar and the Desktop rail carry an **OPS** button. It
opens an additive overlay (the eleven-view console contract is unchanged) with:

- **Prompt cache**: lifecycle state, hit rate, saved tokens and TTL.
- **Usage-limit continuations**: pending scheduled turns with cancel / cancel-all.
- **Machines**: host list with key fingerprint, credential presence, health,
  add (verified host key), probe, rotate key and remove actions.
- **Scheduled-job self-repair**: diagnosis proposals with approve/reject/cancel;
  approval queues one verification run.
- **Automation instruction reviews**: suggested instruction with approve/reject.
- **Conversation schedule suggestions**: approve to create the cron job, or dismiss.
- **Skill pre-install review + revoked list**: staged package review (files,
  findings, revoked), install when passed, revoke/unrevoke through settings.
- **Computer use**: platform capability, batch JSON plan/run with approval id,
  and per-step results (Windows UIA and macOS Accessibility backends).
- **Missions**: active mission progress, `Continue N slices`, `Clear blockers`.
- **Voice session**: create/record/stop a half-duplex voice session, interrupt,
  cancel, close, speak reply events through `/api/say` and approve/reject voice
  approval requests.
- **Advanced settings**: JSON editors for the new blocks (`delegation`,
  `scheduler`, `routinereview`, `suggestions`, `computer_use`, `cache_life`,
  `compaction`, `mission`, `machines`, `skills`), saved through the normal
  validated settings route.

All operations use the existing Bearer-protected routes; nothing bypasses the
validator or approval stores.

## Cross-process / cross-endpoint wiring

- Durable subagents: the service beat runs `subagent.resume_pending` every five
  minutes when `delegation.auto_resume` is true, so a process restart resumes
  unfinished tasks instead of leaving them pending forever.
- Provider usage limits: `/api/chat` schedules one console continuation through
  `mycore.ratelimit`; a console daemon resumes due turns on the shared console
  session, and `/api/rate-limit` lists/cancels pending rows. Tool calls already
  completed stay in the transcript and are not replayed.
- Voice: Desktop voice mode uses `/api/voice/session` with automatic fallback
  to `/api/chat` on older consoles; Desktop shows an approval bar for
  `approval_request` events; the Ops panel provides the same realtime loop in
  the web console using `/api/stt` + `/api/say` (no paid provider required).
- macOS desktop control: `mycore.macdesktop` reads/acts through System Events
  JXA with permission probing and unique-match enforcement.

## Operations / security / state governance

`mycore.stategc.prune_state()` enforces retention for task states, durable
subagent records, schedule suggestions, self-repair plans, automation
reviews/stats, rate-limit rows, cache lifecycle history and machine status.
The service runs it daily and the web process runs it once at startup. Pending
or running rows are always kept. Machine listings expose only the credential
slot name and a boolean presence, never a value; host-key rotation is an
explicit user action that verifies the fresh probe before replacing the pinned
key.

## Verification

Core suite includes pure tests for the retention sweep, credential presence
and host-key rotation, durable resume-after-restart, the macOS backend parser
and gated action paths. Frontend and desktop suites run unchanged; the smoke
suite verifies the live HTTP endpoints. Publish gates remain:
`python3 tests/docs_numbers.py`, `python3 tests/source_lang_check.py`,
`python3 deploy/check_publish.py`.


## Single Desktop instance + stable resident Windows exe

The Desktop shell takes Electron's single-instance lock before any window or
tray exists. A second launch exits immediately and sends `second-instance` to
the first, which restores/focuses its window — so a device never shows two
AiDog tray icons or two windows. (Self-test runs skip the lock so test harnesses
can run independently.)

Windows separates the versioned release asset (`aidog-desktop-<ver>-win-x64.exe`,
still used by the site and GitHub releases as an installer/launcher) from the
stable resident executable at
`%LOCALAPPDATA%\Programs\AiDog Desktop\AiDogDesktop.exe`. Launching a newer
versioned download copies it atomically to the stable path, writes `version.txt`,
updates the desktop/Start Menu shortcuts to the stable exe, and relaunches the
stable exe. An older download never downgrades a newer resident; it simply
starts the stable resident (or wakes the running instance via the lock). Self-
update replaces only the stable resident exe and updates `version.txt`, so
shortcuts and login items never chase version-numbered filenames. The pure
decision/copy logic lives in `desktop/resident.js` with `desktop/test/resident.test.mjs`.

## Engineering follow-ups completed (single instance, update E2E, legacy guard, voice/desktop preflight)

- **Legacy Desktop guard**: the shell polls every 15 seconds for exact legacy
  AiDog Desktop artifacts below `0.5.213` (Windows `aidog-desktop-<ver>-win-x64.exe`
  processes, macOS `.app` bundles whose `Info.plist` version is below `0.5.213`)
  and stops only those PIDs; boot also removes its own legacy backup folders and
  stale `AiDogDesktop.exe.old/new-*` leftovers (`desktop/oldguard.js`).
- **Update preflight + E2E**: before an update check the window asks the
  attached console whether it answers (`shell:console-health` / `/api/health`).
  `tests/desktop_update_e2e.py` drives a real Electron window over CDP through
  `maybeAutoUpdateDesktop`, asserts the console and shell reach the target
  version, and restores the original auto-update switch. The window's existing
  boot path (`maybeAutoUpdateDesktop` -> `runUpdateFlow` -> `finishProductUpdate`
  -> `aidogUpdate.apply` -> `shellUpdate`) was executed for real on Windows
  (stable resident `AiDogDesktop.exe` 0.5.213 -> 0.5.214, `version.txt` and
  running shell verified 0.5.214) and on Mac (0.5.213 -> 0.5.214, `.app`
  replaced and relaunched with a single instance). v0.5.215 corrects the
  approval-bar countdown deadline calculation caught by that live UI test.
- **Voice approval expiry + live regression**: `VoiceSession` approvals carry
  `expires_at` (default 120 s), polling emits an `approval_decision` timeout
  event, a late answer returns HTTP 409 `approval_expired` and the bound
  fleet-plan is rejected. The Desktop approval bar shows a remaining countdown,
  auto-clears at the deadline, disables buttons while submitting, keeps the bar
  with a visible error line when the server refuses, and restores focus.
  `tests/voice_e2e.py` exercises the live `/api/voice/session` flow over HTTP.
- **Desktop-control preflight**: the Desktop backend probes macOS Accessibility
  and reports permission denials honestly; `/api/computer/run` requires
  `computer_use.enabled = true` and unique element matches; `tests/ops_ui_access.py`
  verifies the OPS dialog (ARIA dialog, 11 sections, focus trap, Escape focus
  restore, mobile full-screen layout) and the voice approval bar against the
  live console.
