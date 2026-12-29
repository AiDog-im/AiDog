"""mycore.service — production Telegram chat service (P5-1, design section 14.3).

    python3 -m mycore.service [--once] [--dry-run]

Pipeline per incoming update:

    getUpdates -> allowlist auth (fail-closed) -> command? -> chat turn
        -> assembly.build_system_stack + per-chat JSONL session
        -> loop.run_turn (budgeted) -> reply via TgClient.send_message

Startup gates (in this order — each refuses to start before anything is
consumed or claimed):

    1. AIDOG_TG_ALLOWED_USERS unset/empty  -> exit 3  (fail-closed: an
       unauthenticated chat must never be answered)
       **channel-only exception (0.5.85, user report #4)**: when the TG
       token is absent AND settings.channels has at least one enabled
       non-TG channel, an empty allowlist is safe (the TG leg never polls)
       -> the service starts in CHANNEL-ONLY mode: getUpdates is skipped,
       every other leg (channels/cron/reflect/sniff/mission/ledger) runs
       normally, and one warn line names the mode. With NO enabled channel
       the refusal is unchanged (there would be nothing to run).
    2. pidfile held by a LIVE process      -> exit 2  (single instance only —
       two getUpdates consumers on one token steal each other's updates,
       the same hazard class as the tg.py token guard)
    3. MYCORE_TG_TOKEN hard guard (tg.polling_token()) -> exit 4 (dedicated
       second bot required; the gateway's token is refused) — skipped in
       channel-only mode (no token exists by definition)

State directory (default <repo>/data/mycore_service, env AIDOG_MC_STATE):

    mycore_service.pid        single-instance lock (pid liveness, best effort)
    lang.json                 persisted reply language ({"lang": "zh"}); absent
                              or invalid -> default pack (en), fail-soft
    service.log               append log, size-rotate ~1MB keep 1; chat ids
                              redacted to id:<last4>; never token/secret/
                              machine-path values
    sessions/<chat_id>.jsonl  per-chat history (mycore.session)
    sessions/<chat_id>.model  per-chat /model override (session.py writes meta
                              only at file creation, so the override lives in
                              a small sidecar file instead of the JSONL meta)
    evolution_state.json      last run per reflect window (cron leg — fires
                              only when web/settings.json evolution.enabled;
                              the poll loop checks is_due() once a minute,
                              catch-up after downtime, one run per window)
    missions.json             mission registry (0.5.44 mission leg: one active
                              mission, mark-first slices, budget seals)
    mission_events.jsonl      append-only mission event stream (slices/reports)
    release_notice.json       staged one-shot release notice (car G #7: day-capped
                              check result, pending/notified versions)
    sessions/archive/         sessions rotated by /reset

Commands (parsed only when message text starts with "/", and only after the
allowlist gate — unauthenticated /commands are ignored like any message):
    /help   list commands with one-line descriptions
    /reset  archive this chat's session file, start fresh
    /model  show model id + endpoint host (no key); /model <id> sets the
            per-chat override (allowed ids: web/settings.json mycore.models
            when present, else only the currently configured id)
    /status session turn count, current model, service uptime
    /version installed vs latest release (honest "unknown" when the release
            repository cannot be reached); once per UTC day the loop also
            stages a one-shot "new release" notice for the next message
    /lang   show the reply language; /lang <code> switches it service-wide and
            persists to <state>/lang.json (packs discovered in
            overlay/locales/, default en)
    /learn  one experience -> an institutional artifact (evolution loop):
            /learn memory <text> | /learn skill <slug> :: <desc> :: <body>
            the lint gate + skill_route pre-screen run BEFORE any write;
            rejects change nothing and are logged to service.log only
    /reflect [daily|weekly|monthly]  generate the period skeleton (facts only;
            the Human conclusion section stays the owner's to write)
    /evolution  loop status: schedule, last runs, counts, log tail
    /cron       natural-language cron job registry (Phase B2):
            /cron  list jobs (id · spec · kind · next fire · text preview)
            /cron add [message|prompt] <spec> :: <text>  create a job
                    (spec: every 30m | daily 08:00 | weekly mon 08:00 |
                     once YYYY-MM-DD HH:MM — Beijing time; message = the
                     text is delivered as-is, prompt = one model turn runs
                     and its result is delivered)
            /cron del <id>  remove a job
            Delivery on fire: the origin chat that created the job, else
            env/slot MYCORE_WD_CHAT, else log-only (never an error — the fire
            still runs and is recorded as CRON_FIRE in service.log).

Modes:
    --once    fetch at most ONE getUpdates batch (short poll), handle at most
              one update, exit 0 (E2E-friendly; exits 0 with nothing pending)
    --dry-run run the FULL loop and skip only OUTBOUND SENDS. Precisely: it
              is a real getUpdates consumer (pidfile + token guard apply),
              auth/commands/turns all evaluate and log, offsets ADVANCE —
              fetched updates are acknowledged and will not be redelivered.
              Each would-be reply is printed to stdout (path-scrubbed preview)
              and logged as DRYRUN_SEND instead of sendMessage. Use it only
              when consuming pending updates on the second bot is acceptable.

Channel inbound (C car): alongside the Telegram legs, run() evaluates
_maybe_poll_channels() at most once per CHANNEL_POLL_SEC (30s). Each route
from channels.load_channels() is polled once; every inbound message passes
an allowlist gate (web/settings.json channels.<route>.allow — empty or
absent = deny all, fail-closed, CHANNEL_DENY logged at the deny throttle)
before it enters the SAME command/pipeline path. The conversation key is
the string Inbound.key ("route:sender") — sessions live at
sessions/<key>.jsonl, /reset archives them like any TG session, and the
reply goes back through the SAME route's send(target, reply). Dry-run
evaluates and logs channel replies without transmitting them, exactly like
TG sends; any channel failure costs one CHANNEL_* log line, never a dead
loop.

Queueing steering — the TG producer (batch 4-2's Telegram leg):

    The loop above is single-threaded: while one turn runs (model + tools)
    getUpdates is not polled, so a follow-up instruction used to wait for
    the WHOLE run. The producer closes that gap without a second consumer:
    the EXISTING typing-heartbeat thread probes getUpdates(timeout=0)
    once per beat interval — from the second beat on, so a short turn pays
    nothing and the turn-start queue take has already happened. The main
    loop is blocked in the turn, so there is never a second concurrent
    getUpdates (no 409) and never a second run_turn: the producer only
    ever writes to the queue/journal. Same-session plain text (allowlist,
    non-command) -> mycore.steer.SteerQueue.enqueue (uid = update_id
    idempotent, key `tg:<session file>`, isolated from the console's
    `console:` keys); everything else — another session/topic, a command,
    media, a refused admission — -> the durable inbound journal
    (mycore.steer.InboundJournal). The shared offset advances past an
    update ONLY AFTER its record is on disk, because passing an offset to
    getUpdates is a BATCH confirmation of everything below it. The drain
    at the top of each loop iteration hands journaled updates back to the
    SAME handle_update pipeline after the turn ends, so commands, other
    sessions and media keep their exact pre-existing semantics — delayed,
    never lost, never doubled (journal uid dedupe covers a crash replay).

Credentials: the poll token comes from MYCORE_TG_TOKEN at call time through
TgClient.polling_token() (README contract 2 — never logged, never echoed).
Observation scrubbing: chat replies never carry stack traces, absolute
machine paths, or engine names — failures map to short honest lines.
English code/comments per repo i18n policy; every user-visible string comes
from the locale packs (overlay/locales/, loader lib/i18n.py, default en).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from . import bridges as bridges_mod
from . import channels as channels_mod
from . import chatbudget
from . import checkpoint
from . import cli
from . import checkin as checkin_mod
from . import continuity as continuity_mod
from . import conversation as conversation_mod
from . import decision
from . import envslots
from . import evolution
from . import hooks as hooks_mod
from . import ledger as ledger_mod
from . import fleet as fleet_mod
from . import forgetcmd
from . import leash
from . import menuusage
from . import memoryview as memoryview_mod
from . import mission as mission_mod
from . import pipeline as pipeline_mod
from . import proactive as proactive_mod
from . import profiling as profiling_mod
from . import propush as propush_mod
from . import prosearch as prosearch_mod
from . import scheduler
from . import sniff
from .assembly import (build_system_stack, resolve_capability_path,
                         resolve_cast_style, resolve_context_dirs,
                         resolve_peer_rule, resolve_user_rules)
from .loop import run_turn, run_turn_bounded
from .model import ChatClient, first_choice_text
from .session import Session, visible_session_messages
from . import session as session_mod
from .steer import INBOUND_NAME, InboundJournal, SteerError, SteerQueue
from .tg import POLL_BOT_ENV, TgClient, TgError
from . import tokenecon
from . import voicecast
from .tools import build_registry, resolve_disabled_tools

REPO = Path(__file__).resolve().parent.parent

# Car N-A: `/research` writes the mission registry that the console's
# `POST /api/mission` and this service's own mission leg share. One lock for
# the in-process writers in THIS process; the console has its own (the same
# cross-process window the registry has always had — the file write is atomic
# via mission.save).
_MISSION_WRITE_LOCK = threading.Lock()

# Locale loader: stdlib-only sibling module under lib/. The repo root is put
# at the FRONT of sys.path (never merely appended) so this vendored copy
# always wins — same convention as the tools.py router import.
if str(REPO) in sys.path:
    sys.path.remove(str(REPO))
sys.path.insert(0, str(REPO))
from lib import i18n  # noqa: E402  (overlay/locales/* = single source of truth)
from lib import profile_paths as pp  # noqa: E402  (car F §13.1: profile seams)

ALLOW_ENV = "AIDOG_TG_ALLOWED_USERS"   # comma-separated TG user ids (fail-closed)
STATE_ENV = "AIDOG_MC_STATE"           # state dir override
PIDFILE_NAME = "mycore_service.pid"
LOG_NAME = "service.log"
SESSIONS_DIR = "sessions"
ARCHIVE_DIR = "archive"
MODEL_EXT = ".model"
LANG_FILE_NAME = "lang.json"        # persisted reply language (service-wide)

LOG_MAX_BYTES = 1_000_000              # size-rotate threshold, keep 1 backup
DENY_WARN_THROTTLE = 60.0              # seconds between WARN lines per chat
MAX_POLL_ERRORS = 20                   # bounded backoff, then give up (tg.py parity)
DEFAULT_POLL_TIMEOUT = 30              # long-poll seconds (0 in --once mode)
REFLECT_CHECK_SEC = 60.0               # evolution cron evaluation cadence
SNIFF_CHECK_SEC = 60.0                 # SENSE leg cadence (sweep + delivery)
CHECKIN_CHECK_SEC = 60.0               # daily check-in leg cadence (car P-C)
CHECKIN_MAX_TOKENS = 400               # one short message: a small, hard cap
PROFILING_CHECK_SEC = 300.0            # owner-profiling leg cadence (local only)
PROSEARCH_CHECK_SEC = 1800.0           # outer-web search leg cadence (the one egress)
MISSION_TICK_SEC = 5.0                 # mission leg cadence (design 3.2: ~5s)
MISSION_CATCHUP_SEC = 600.0            # leg absence worth one honest CATCHUP line
AUTO_UPDATE_CHECK_SEC = 600.0          # G2 auto-apply leg throttle (seconds)
TYPING_INTERVAL_SEC = 4.0               # TG typing heartbeat (5s Telegram TTL)
TYPING_FAIL_MAX = 5                     # consecutive failed beats before the beat gives up (owner 2026-11-13)
CHANNEL_POLL_SEC = 30                   # channel inbound leg cadence (seconds)
AWAY_CHECK_SEC = 2.0                    # car V-4: away spool drain cadence
FLEET_SWEEP_SEC = 300                   # dead-owner fleet rows swept this often
VOICE_MAX_SECONDS = 60                  # TG voice/audio cap before STT (car 4c)
VOICE_MAX_BYTES = 5_000_000             # download cap before STT (5MB, car 4c)
INBOX_MAX_BYTES = 5_000_000             # document download cap before save
                                        # (file car; mirrors tg.MAX_FILE_BYTES)

# The 17 commands the TG bot PUBLISHES — the single source of truth for
#   * the `_command` dispatcher below (locked by tests: every name here has
#     a branch, and the four answered-but-unpublished names are a CLOSED
#     set — see BOT_COMMANDS_UNPUBLISHED),
#   * the BotFather-style menu published at poll-loop start (menu.<cmd> in
#     the locale packs), and
#   * web/server.py's botmenu.commands allow-list (imported from here, so
#     the console can never offer a command the service does not answer).
# The published menu order IS the /help body order (menu lock test): a
# beginner reads /help top-down, so `/start` leads and the groups below
# (everyday -> automation -> settings -> watching -> advanced) follow it.
# Car N-A (docs/design/adaptive_menu_design.md 2.2): beginner-first order,
# with five entries that are a SECOND WAY TO ASK an existing capability —
# `image` -> the generate_image tool, `research` -> a mission start,
# `memory` -> /learn + /forget, `sessions` -> /reset + /rewind, `voice` ->
# the voice page (car N-D). None of them is a new gate (decision N10).
BOT_COMMANDS: tuple = ("start", "help", "status", "image", "research",
                       "memory", "sessions", "cron", "voice", "model",
                       "lang", "sniff", "fleet", "checkpoint", "reflect",
                       "evolution", "version")
BOT_MENU_MAX = 20                     # design N6: stays readable on a phone
BOT_COMMAND_MAX_NAME = 32             # Telegram's own per-name cap
# Answered, never published: each is a SUB-ACTION of a published entry
# (`memory` owns learn/forget, `sessions` owns reset/rewind), so the
# top-level list stays short without losing the ability to type them, plus
# `budget` (car B-3) — the read-only face of the guardrails / per-chat cap
# (it gains no menu entry: the TG menu stays byte-identical, N2). The menu
# lock test pins this difference as a closed set, so a new command can
# never quietly go unpublished.
BOT_COMMANDS_UNPUBLISHED: tuple = ("reset", "learn", "forget", "rewind",
                                   "budget", "peer", "pick",
                                   "approve", "reject", "desk", "wallet",
                                   "approvals", "computer")

# Car N-B (docs/design/adaptive_menu_design.md 2.3): the CLOSED set of command
# names the usage counter may record. It is the two tuples above — published
# plus answered-but-unpublished — so every name a user can type has an id and
# nothing else can ever become one. An unknown `/...` is answered by the
# "unknown command" branch and records NOTHING (a made-up action id would
# pollute the very menu N-C derives).
USAGE_COMMANDS: frozenset = frozenset(BOT_COMMANDS) \
    | frozenset(BOT_COMMANDS_UNPUBLISHED)

# 0.5.122 inline menu (owner ask: multi-level menu, language switch, model
# switch from the bot). The callback_data grammar is deliberately tiny and
# STABLE — a button pressed on a week-old message still parses:
#   mm:<page>            page navigation (top | model | lang)
#   mm:model:<index>     pick allowed_models()[index] (an INDEX, not an id:
#                        ids can exceed Telegram's 64-byte callback_data cap)
#   mm:lang:<code>       switch reply language (must be a discovered pack)
#   mm:cmd:<name>        run one read-only command (status | help | version)
MENU_CB_PREFIX = "mm"
# Car N-A: two more pages. `voice` (car N-D) is the static persona/tone
# picker; `more` holds the read-only commands that would otherwise push the
# top page past Telegram's 12-row bound. Car N-C adds `frequent`: the
# derived shortcut page (one row per shortcut), reachable only while the
# owner allows the dog to create shortcuts (design N12).
MENU_PAGES = ("top", "model", "lang", "voice", "more", "frequent")
# Read-only commands a BUTTON may run. Every name here answers with NO side
# effect when it is sent bare (a button always sends the bare name): status,
# help, version, the sniff/fleet/evolution status boards, the checkpoint and
# cron LISTS, the memory view and the sessions view. A name that writes on
# its own (`reset`, `rewind`, `forget`, `reflect`, `image`, `research`) is
# deliberately absent, so no button can reach a destructive branch.
MENU_CMDS = ("status", "help", "version", "sniff", "fleet", "evolution",
             "checkpoint", "cron", "memory", "sessions")
MENU_TOP_CMDS = ("status", "help", "version")     # the top page's own row
MENU_MORE_CMDS = tuple(n for n in MENU_CMDS if n not in MENU_TOP_CMDS)
MENU_MAX_MODEL_BTN = 60                # Telegram caps button text at 64 chars
MENU_MODEL_ROWS = 10                   # choices per model page (+ Back = 11)
MENU_VOICE_TONES = 4                   # tone rows: 7 personas + 4 + Back = 12
# Car N-C: the FREQUENT page is one row per shortcut plus Back, so the
# keyboard bound (<=12 rows) and the counter's own bound must agree.
MENU_FREQUENT_ROWS = menuusage.MAX_SHORTCUTS      # 6 + Back = 7 rows

def menu_model_fp(model_id: str) -> str:
    """Short fingerprint of a menu ITEM id for callback_data (4 hex chars).

    Used for every set that can change under a rendered button: the model
    whitelist (0.5.122) and — car N-A/N-D — the persona list and the tone
    list. Telegram stores callback_data in plain text, so the id itself
    never rides in a button — the button carries its POSITION plus this
    fingerprint. A set edited between render and press then answers "that
    item is stale" instead of quietly switching to whatever moved into
    that slot.
    """
    import hashlib
    return hashlib.sha256(str(model_id).encode("utf-8")).hexdigest()[:4]


def menu_preview(shortcuts: object) -> dict:
    """A READ-ONLY picture of the FREQUENT page (car N-C, console PREVIEW).

    The console must be able to show the owner what the inline menu looks
    like without sending anything, so this returns the page name, the pack
    key of the title, one pack key per row and the Back key — never a
    `callback_data`, never a token. The labels come from the SAME
    `menu.btn.<template>` keys `_menu_keyboard("frequent")` uses, and the
    core suite asserts the two lists are equal, so a preview cannot drift
    into a picture of a menu that does not exist.

    Pure and total: anything that is not a known template is skipped."""
    rows = [{"template": t, "text_key": "menu.btn." + t}
            for t in (shortcuts if isinstance(shortcuts, list) else [])
            if menuusage.valid_shortcut(t)][:MENU_FREQUENT_ROWS]
    return {"page": "frequent", "title_key": "menu.page.frequent",
            "back_key": "menu.btn.back", "rows": rows,
            "tappable": False}


LANG_FILE_MAX = 4096          # lang.json is a two-key file, never bigger


def read_lang_file(path: Path) -> str | None:
    """The language code stored in a tiny JSON file, or None.

    Defensive by contract — the two readers (this service's hot reload and the
    console's projection) must never be blocked or driven by something that is
    not a tiny regular file: a symlink, a FIFO/device, anything over
    LANG_FILE_MAX bytes, unreadable text and any JSON problem (a deep nest can
    raise RecursionError) all answer None, i.e. "no stored choice".
    """
    import stat as _stat
    try:
        st = path.lstat()
    except OSError:
        return None
    if _stat.S_ISLNK(st.st_mode) or not _stat.S_ISREG(st.st_mode) \
            or st.st_size > LANG_FILE_MAX:
        return None
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None
    code = doc.get("lang") if isinstance(doc, dict) else None
    if not isinstance(code, str):
        return None
    code = code.strip().lower()
    return code if code and i18n.has_lang(code) else None


def parse_menu_callback(data: object) -> tuple[str, object] | None:
    """Inline-menu callback_data -> (kind, arg), or None for anything else.

    Pure and total: no I/O, no settings read, and it never raises (an exotic
    Unicode digit would otherwise blow up `int()` on a hostile update). A
    button is only a REQUEST — the caller re-checks the live whitelist / pack
    list / command tuple / persona table, so a stale menu can never widen
    what the bot does.
    """
    try:
        if not isinstance(data, str) or not data.startswith(
                MENU_CB_PREFIX + ":"):
            return None
        parts = data.split(":", 3)
        if len(parts) < 2:
            return None
        kind = parts[1]
        if len(parts) == 2:
            # 2026-12-07: the "continue" button rides the SAME grammar and
            # carries no argument — the action is "carry on in this chat".
            if kind == "go":
                return ("go", None)
            return ("page", kind) if kind in MENU_PAGES else None
        arg = parts[2]
        if kind == "model" and arg.isascii() and arg.isdigit() \
                and len(arg) <= 3 and len(parts) == 4:
            # a model button ALWAYS carries the id fingerprint — a hand-made
            # or truncated callback is not a menu request at all.
            fp = parts[3]
            if len(fp) != 4 or not all(c in "0123456789abcdef" for c in fp):
                return None
            return ("model", (int(arg), fp))
        if kind == "lang" and arg and len(arg) <= 16:
            return ("lang", arg)
        if kind == "cmd" and arg in MENU_CMDS and len(parts) == 3:
            return ("cmd", arg)
        if kind == "shortcut" and arg.isascii() and arg.isdigit() \
                and len(arg) <= 2 and len(parts) == 4:
            # Car N-C: a FREQUENT row. Like `cast`, it ALWAYS carries the
            # template's fingerprint — a stale row refuses, never runs "the
            # shortcut that slid into this slot".
            fp = parts[3]
            if len(fp) != 4 or not all(c in "0123456789abcdef" for c in fp):
                return None
            return ("shortcut", (int(arg), fp))
        if kind == "cast" and arg.isascii() and arg.isdigit() \
                and len(arg) <= 2 and len(parts) == 4:
            # a persona button ALWAYS carries its fingerprint (the table can
            # grow under a rendered page); the index is positional, the id
            # itself never rides in callback_data.
            fp = parts[3]
            if len(fp) != 4 or not all(c in "0123456789abcdef" for c in fp):
                return None
            return ("cast", (int(arg), fp))
        if kind == "tone" and arg.isascii() and arg.isdigit() \
                and len(arg) <= 2:
            idx = int(arg)
            if len(parts) == 3:
                return ("tone", (idx, ""))   # a pre-N-A render (no fp yet)
            if len(parts) == 4:
                fp = parts[3]
                if len(fp) != 4 or not all(c in "0123456789abcdef"
                                           for c in fp):
                    return None
                return ("tone", (idx, fp))
            return None
    except (ValueError, TypeError, UnicodeError):
        return None
    return None


# Car N-B: a VALIDATED menu callback -> the usage-vocabulary id, or "" when
# the id would be a guess. Pure and total (no I/O, never raises), so the
# counter can never receive free text and the recording point stays one line.
#   page  -> menu:<page>            (the page name is a closed MENU_PAGES value)
#   cmd   -> menu:cmd:<name>        (a closed MENU_CMDS value)
#   lang  -> menu:lang:<code>       (only a discovered pack; no pack = lang)
#   other -> menu:<kind>            (model / cast / tone / go / shortcut carry a
#                                    POSITION, never the model id, the persona id
#                                    or the template name, so there is nothing
#                                    to record but the kind)
_MENU_KINDS = ("model", "lang", "cast", "tone", "cmd", "go", "shortcut")


def _menu_usage_id(kind: object, arg: object) -> str:
    if kind == "page":
        return f"menu:{arg}" if arg in MENU_PAGES else ""
    if kind == "cmd":
        return f"menu:cmd:{arg}" if arg in MENU_CMDS else ""
    if kind == "lang":
        # A language code is a pack name, not owner text; an unknown one is
        # refused by the handler, so the counter records the kind alone.
        return f"menu:lang:{arg}" if i18n.has_lang(str(arg or "")) \
            and menuusage.valid(f"menu:lang:{arg}") else "menu:lang"
    if kind in _MENU_KINDS:
        return f"menu:{kind}"
    return ""


# Car P-B: the PROACTIVE tag keyboard lives on a PUSHED observation message,
# not on the menu, so it rides its own tiny grammar, validated by the same
# module that owns the tag list:
#   pro:mute:<slug>      never speak this interest tag again
#   pro:more:<slug>      speak more of it (and stop muting it)
# The slug is UNTRUSTED input: `proactive.normalize_tag` is the only reader,
# so a hand-made callback can never write something the settings gate would
# refuse (and nothing here writes anything until it passed that gate).
PRO_CB_PREFIX = "pro"

# Car B-4 (docs/design/cross_terminal_continuity_design.md 3.1): a button on
# the /pick list carries a POSITION plus the fingerprint of the list it was
# drawn from — a press on a stale list answers the "out of date" line and
# writes nothing (the same stale rule the adaptive menu follows):
#   pk:<index>:<4 hex>
PICK_CB_PREFIX = "pk"


def parse_pick_callback(data: object) -> tuple[int, str] | None:
    """`pk:<index>:<4 hex>` -> (index, fingerprint), or None for anything
    else. Untrusted input: only this parser reads it."""
    if not isinstance(data, str) or not data.startswith(PICK_CB_PREFIX + ":"):
        return None
    parts = data.split(":")
    if len(parts) != 3:
        return None
    _prefix, raw_idx, fp = parts
    if not raw_idx.isascii() or not raw_idx.isdigit():
        return None
    if len(fp) != 4 or any(c not in "0123456789abcdef" for c in fp):
        return None
    return int(raw_idx), fp

def parse_proactive_callback(data: object) -> tuple[str, str] | None:
    """`pro:<action>:<slug>` -> (action, slug), or None for anything else.

    Pure and total (no I/O, never raises). The slug it returns is the
    NORMALIZED one the grammar accepted, never the raw substring.
    """
    try:
        if not isinstance(data, str) or not data.startswith(
                PRO_CB_PREFIX + ":"):
            return None
        parts = data.split(":", 2)
        if len(parts) != 3 or parts[1] not in proactive_mod.TAG_ACTIONS:
            return None
        return (parts[1], proactive_mod.normalize_tag(parts[2]))
    except (ValueError, TypeError, UnicodeError, proactive_mod.ProactiveError):
        return None


# Honest one-line replies. The English constants stay importable (tests and
# tooling compare against them); live replies resolve the SAME keys through
# the locale packs (default en), so a language switch never weakens the
# honesty rule: no engine names, no paths, no exception internals in chat.
NO_OUTPUT_LINE = i18n.get(i18n.DEFAULT_LANG, "err.no_output",
                          "(no output — see logs)")
MODEL_ERR_LINE = i18n.get(i18n.DEFAULT_LANG, "err.model",
                          "(model error — the turn stopped; see service logs)")

# Cron delivery target: env MYCORE_WD_CHAT (int chat id; the same slot the
# watchdog alerts use — operator-provisioned; frontend coverage 1.6: the
# process env wins, an empty env falls back to the secrets.env slot of the
# same name via mycore.envslots). Empty/garbage -> the fire still runs and is
# logged, only the send is skipped (honest log-only).
WD_CHAT_ENV = "MYCORE_WD_CHAT"
WD_CHAT_RE = re.compile(r"^-?[0-9]+$")
INTERNAL_ERR_LINE = i18n.get(i18n.DEFAULT_LANG, "err.internal",
                             "(internal error — the turn stopped; see service logs)")

# Absolute machine paths are stripped from dry-run stdout previews only
# (operational convenience; the chat itself never receives raw tool output).
_PATH_RE = re.compile(
    r"/(?:mnt|home|root|etc|var|opt|usr|srv|tmp|dev|proc|sys|run|media)"
    r"(?:/[^\s\"'`)\]]+)*")


# ----------------------------------------------------------------- helpers ---

def state_dir() -> Path:
    """State root: env AIDOG_MC_STATE > <profile>/state > <repo>/data/mycore_service
    (the profile seam already embeds the env precedence — car F)."""
    return pp.state_dir(REPO)


# --------------------------------------- stage 6: the transcript filter ----
# A FORGOTTEN transcript message must not resurface through ANY read path
# (D31). The chat service's own reads — the model's context, the turn
# count, the /rewind head — therefore run the SAME filter every other
# surface runs: mycore.session.visible_session_messages, the ONE
# implementation of the rule (the message is matched by the digest of its
# NORMALISED text, the identity form the search index uses on both sides of
# the index, and the whole comparison is SKIPPED while the ledger holds no
# session-channel row — D34 — so a read path pays nothing when nothing is
# forgotten). This module holds no copy of the rule on purpose.


# ------------------------------------------------- release awareness (car G) --
# Owner ask #7 (2026-10-31): the bot terminal must remind the user when a
# newer release exists. Two faces, both fail-soft:
#   * `/version` — user-initiated, does the real check (no cache: a command
#     deserves a fresh answer; the PAT-backed manifest read is cheap);
#   * a once-per-UTC-day idle check stages ONE notice into
#     <state>/release_notice.json, consumed by the next non-command reply
#     exactly once (mark-first: the state write lands before the text leaves
#     this frame — a crash loses one notice, never duplicates it).
# Nothing here ever raises into the loop; a failure is a TYPE WORD only.
_update_mod = None


def _load_update_mod(repo: Path):
    """deploy/aidog_update.py loaded once — the same importlib pattern the
    console's collect_version uses; its installed/newer/fetch_manifest are
    the only version primitives in the product."""
    global _update_mod
    if _update_mod is None:
        import importlib.util
        spec = importlib.util.spec_from_file_location(
            "aidog_update", Path(repo) / "deploy" / "aidog_update.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        _update_mod = mod
    return _update_mod


def parse_allowlist(raw: str | None) -> frozenset[int]:
    """Comma-separated digits -> ids. Non-numeric entries never match anyone
    (fail-closed); all-invalid input yields the empty set -> start refused."""
    out: set[int] = set()
    for tok in (raw or "").split(","):
        tok = tok.strip()
        if tok and tok.isascii() and tok.isdigit():
            out.add(int(tok))
    return frozenset(out)


def channel_only_mode() -> bool:
    """True when THIS install runs without Telegram on purpose (user report
    #4, car 0.5.85): no dedicated TG token in the environment AND at least
    one enabled non-TG channel in settings.channels (feishu/discord/…).

    The single judgment shared by main()'s Gate 1, the ChatService
    constructor and `run_service.sh --check` (via --channel-only-check), so
    the three can never disagree. Fail-closed: an unreadable settings file,
    a token that exists anywhere, or zero enabled channels -> False (the
    historical refusal stands). The allowlist is deliberately NOT part of
    the judgment — an empty list is the normal state of a channel-only
    install, and the TG leg that would use it never polls."""
    if os.environ.get(POLL_BOT_ENV, "").strip():
        return False                       # a TG token exists -> normal mode
    try:
        doc = json.loads(pp.settings_path().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return False                       # no/garbage settings -> fail closed
    cfg = doc.get("channels") if isinstance(doc, dict) else None
    if not isinstance(cfg, dict):
        return False
    for value in cfg.values():
        if isinstance(value, dict) and value.get("enabled") is True:
            return True                    # one enabled non-TG channel is enough
    return False


def redact_chat(value: object) -> str:
    """Chat id for logs: id:<last4> only — full ids never enter service.log."""
    s = str(value)
    return "id:" + (s[-4:] if len(s) >= 4 else s)


def tg_turn_key(path: Path | str) -> str:
    """The steering-queue key of a chat-service session: the session FILE
    name under the `tg:` prefix (the console's chat_turn_key uses
    `console:`), so the two surfaces can never collide inside one shared
    queue file and a key never carries a path."""
    return "tg:" + Path(path).name


def _inbound_kind(msg: dict) -> str:
    """The log kind word for one inbound message — the same
    text/media/other classification as handle_update's IN line, plus
    `command` for a slash text (the producer defers commands on purpose)."""
    text = msg.get("text")
    if isinstance(text, str) and text.strip():
        return "command" if text.strip().startswith("/") else "text"
    if any(isinstance(msg.get(k), dict)
           for k in ("voice", "audio", "video_note", "photo",
                     "document", "sticker")):
        return "media"
    return "other"


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    if os.name == "nt":
        # Windows has no POSIX signal 0: os.kill(pid, 0) is a termination
        # request there, so liveness uses the process handle instead.
        try:
            import ctypes
            h = ctypes.windll.kernel32.OpenProcess(0x1000, False, int(pid))
            if not h:
                return False
            try:
                code = ctypes.c_ulong()
                if not ctypes.windll.kernel32.GetExitCodeProcess(
                        h, ctypes.byref(code)):
                    return False
                return code.value == 259
            finally:
                ctypes.windll.kernel32.CloseHandle(h)
        except Exception:  # noqa: BLE001
            return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:            # exists, owned by another user
        return True
    except (OverflowError, ValueError, OSError):
        return False
    return True


def _read_pid(path: Path) -> int:
    try:
        return int(path.read_text(encoding="utf-8").strip() or "0")
    except (OSError, ValueError):
        return 0


def acquire_pidfile(path: str | Path) -> tuple[bool, int]:
    """Single-instance lock -> (acquired, holder_pid).

    O_CREAT|O_EXCL claim; a pre-existing file is taken over only when its pid
    is dead (stale). Refuses when the pid is alive (holder_pid then identifies
    it). Best effort against concurrent starts — the loser of a true race
    retries once after the winner's pid becomes readable; operational safety
    still comes from one launcher (boot phase P5-2).
    """
    p = Path(path)
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        pass
    for _ in range(2):
        try:
            fd = os.open(str(p), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(f"{os.getpid()}\n")
            return True, 0
        except FileExistsError:
            holder = _read_pid(p)
            if holder and _pid_alive(holder):
                return False, holder
            try:
                p.unlink()             # stale/garbage -> take over, retry claim
            except OSError:
                return False, holder
    return False, 0


def release_pidfile(path: str | Path) -> None:
    """Remove the lock only when it is ours (never another instance's)."""
    p = Path(path)
    try:
        if p.read_text(encoding="utf-8").strip() == str(os.getpid()):
            p.unlink()
    except OSError:
        pass


def endpoint_host(base_url: str) -> str:
    """host[:port] of the model endpoint — never the key, never user-info."""
    try:
        parts = urllib.parse.urlparse(base_url)
    except ValueError:
        return "unknown"
    host = parts.hostname or "unknown"
    return f"{host}:{parts.port}" if parts.port else host


def fmt_uptime(seconds: float) -> str:
    total = int(max(0, seconds))
    h, rem = divmod(total, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h{m}m{s}s"
    if m:
        return f"{m}m{s}s"
    return f"{s}s"


def _scrub_paths(text: str) -> str:
    return _PATH_RE.sub("[path]", text)


def _matrix_kind(input_kind: str) -> str:
    """The service's delivery vocabulary -> the settings matrix's own.

    A turn is delivered as `input_kind="text"` or `"voice"` (design §2.2:
    how the owner SPOKE), while `mycore.conversation` keys the matrix by the
    INPUT kind ("typed" | "voice", the settings shape the console writes).
    The two names are mapped here once, so no caller has to know both.
    """
    return "voice" if input_kind == "voice" else "typed"


# ------------------------------------------------------------------- log ----

class ServiceLog:
    """Append log at <state>/service.log; size-rotate ~1MB keep 1.

    One line per event: <ISO-8601 UTC> <EVENT> [k=v ...]. Chat ids arrive
    already redacted; callers must never pass token/secret/path values.
    Logging failures never take the service down.
    """

    def __init__(self, path: str | Path, now=lambda: time.time()) -> None:
        self.path = Path(path)
        self._now = now
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass

    def write(self, event: str, *fields: str) -> None:
        ts = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self._now()))
        tail = " ".join(str(f) for f in fields if f)
        line = f"{ts} {event}" + (f" {tail}" if tail else "") + "\n"
        try:
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(line)
            self._rotate()
        except OSError:
            pass

    def _rotate(self) -> None:
        try:
            if self.path.stat().st_size > LOG_MAX_BYTES:
                backup = self.path.with_name(self.path.name + ".1")
                try:
                    backup.unlink()                 # keep exactly 1 backup
                except OSError:
                    pass
                self.path.rename(backup)
        except OSError:
            pass

    def read_text(self) -> str:
        """Test/ops helper: current log contents (empty when absent)."""
        try:
            return self.path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""


# --------------------------------------------------------------- service ----

# backlog (owner 2026-11-02): TG typewriter streaming — a long reply is
# previewed in place (one sendMessage prefix, throttled editMessageText
# updates, one final edit with the authoritative text) instead of one
# blocked send after the whole turn. Tuned far under Telegram's ~30 edit/s
# ceiling; a SHORT answer never streams: it finishes below the first-send
# threshold, the preview stays unstarted, and the caller falls back to the
# ordinary single sendMessage (byte-identical to the pre-backlog path).
STREAM_FIRST_CHARS = 160      # first-send threshold (prefix + honest " …")
STREAM_FIRST_DELAY = 2.5      # s — slow first tokens still preview
STREAM_EDIT_CHARS = 120       # min NEW chars before an edit
STREAM_EDIT_INTERVAL = 0.5    # s between edits (~2/s, far under 30/s)
STREAM_MAX_EDITS = 60         # per-message cap; the final edit is exempt
STREAM_RETRY_SEC = 0.8         # one retry delay for a failed edit/send (owner 2026-11-13)


class _Typewriter:
    """Live preview of ONE streaming TG reply.

    Contract (every failure collapses to `dead`, never an exception):
      - push() accumulates deltas; the first send fires at the char
        threshold or the delay, whichever lands first (prefix + " …");
      - later edits need BOTH a char delta and the interval gap;
      - mid-stream edit failure -> ONE retry after STREAM_RETRY_SEC; only
        a second failure collapses to dead: live edits stop, the shown text
        STAYS (never rolled back) — finalize() is the recovery point;
      - first-send failure -> stays unstarted: finalize() returns False and
        the caller sends the full reply as ONE message (the fallback);
      - finalize(text) is the delivery point with the complete authoritative
        text (the caller appends the release note first): ONE final edit;
        if that edit fails (dead preview or transient error) the complete
        text goes out as ONE new message — a reply is never silently left
        truncated (owner 2026-11-05) — and that send itself gets ONE
        retry after STREAM_RETRY_SEC before STREAM_FINAL_SEND_FAIL is
        honestly logged (owner 2026-11-13: the 11-11 incident was edit-fail
        + send-fail with no retry = the user got silence). True = the
        preview owns delivery (started), False = the caller must take the
        ordinary single send.

    send/edit/now are injected for offline tests; all text passes through
    the tg client, which owns the 4096 cap."""

    def __init__(self, send, edit, log=None, chat="", now=None):
        self._send = send              # (text) -> {message_id: ...}
        self._edit = edit              # (message_id, text) -> dict
        self._log = log
        self._chat = chat              # already redacted by the caller
        self._now = now or time.monotonic
        self.buf = ""
        self.started = False
        self.dead = False
        self.edits = 0
        self.msg_id = None
        self._shown = ""               # text currently on screen (w/ marker)
        self._shown_n = 0               # buf length behind that shown text
        self._t0 = self._now()
        self._last_edit = 0.0

    def _note(self, event: str, *extra: str) -> None:
        if self._log is not None:
            self._log.write(event, f"chat={self._chat}", *extra)

    def push(self, piece: str) -> None:
        if self.dead or not piece:
            return
        self.buf += piece
        now = self._now()
        if not self.started:
            if (len(self.buf) < STREAM_FIRST_CHARS
                    and now - self._t0 < STREAM_FIRST_DELAY):
                return
            try:
                doc = self._send(self.buf + " …") or {}
            except Exception as e:  # noqa: BLE001 — one failed send = fallback
                self.dead = True
                self._note("STREAM_FIRST_FAIL", f"err={type(e).__name__}")
                return
            # tg._call returns the {ok, result} envelope — the id lives in
            # result.message_id (sendMessage's result is the message object)
            res = doc.get("result") if isinstance(doc, dict) else None
            self.msg_id = res.get("message_id") if isinstance(res, dict) else None
            if self.msg_id is None:
                self.dead = True
                self._note("STREAM_FIRST_FAIL", "err=no_message_id")
                return
            self.started = True
            self._shown = self.buf + " …"
            self._shown_n = len(self.buf)
            self._last_edit = now
            self._note("STREAM_FIRST", f"chars={len(self.buf)}")
            return
        if self.edits >= STREAM_MAX_EDITS:
            return
        if (len(self.buf) - self._shown_n >= STREAM_EDIT_CHARS
                and now - self._last_edit >= STREAM_EDIT_INTERVAL):
            try:
                try:
                    self._edit(self.msg_id, self.buf + " …")
                except Exception:  # noqa: BLE001 — one retry for a transient
                    time.sleep(STREAM_RETRY_SEC)
                    self._edit(self.msg_id, self.buf + " …")
            except Exception as e:  # noqa: BLE001 — keep the shown text
                self.dead = True
                # TgError text is sanitized in tg.py (method name + api
                # description, never a token/URL) — safe as a log detail.
                self._note("STREAM_EDIT_FAIL", f"err={type(e).__name__}",
                           f"detail={str(e)[:120]}")
                return
            self.edits += 1
            self._shown = self.buf + " …"
            self._shown_n = len(self.buf)
            self._last_edit = now

    def finalize(self, text: str) -> bool:
        """Delivery point for the complete authoritative text.

        Never silently truncates: one final edit carries the full text
        (even after a mid-stream death — the failure may have been
        transient); if that edit fails, the full text goes out as ONE new
        message instead of leaving the preview's partial words as the
        final word (owner 2026-11-05). The final send itself retries once
        after STREAM_RETRY_SEC before STREAM_FINAL_SEND_FAIL is logged
        (owner 2026-11-13: a single URLError used to swallow the whole
        reply). True = delivery handled here (started preview owns it),
        False = never started: the caller sends the ordinary single
        message.
        """
        if not self.started:
            return False                 # caller: the ordinary single send
        if text and text != self._shown:
            try:
                self._edit(self.msg_id, text)
                self.edits += 1
                self._note("STREAM_FINAL", f"edits={self.edits}",
                           f"chars={len(text)}")
                return True
            except Exception as e:  # noqa: BLE001 — dead or transient edit
                self._note("STREAM_FINAL_EDIT_FAIL", f"err={type(e).__name__}",
                           f"detail={str(e)[:120]}")
            # Edit path broken: deliver the complete text as ONE new
            # message (the shown partial stays visible above it — never
            # rolled back, but never the last word either). One retry: a
            # transient failure must not swallow the reply (owner 2026-11-13).
            try:
                try:
                    self._send(text)
                except Exception:  # noqa: BLE001 — one retry for a transient
                    time.sleep(STREAM_RETRY_SEC)
                    self._send(text)
                self._note("STREAM_FINAL_SEND", f"chars={len(text)}")
            except Exception as e:  # noqa: BLE001 — best effort, honestly logged
                self.dead = True
                self._note("STREAM_FINAL_SEND_FAIL", f"err={type(e).__name__}",
                           f"detail={str(e)[:120]}")
        return True


class ChatService:
    """One getUpdates consumer: auth -> command/turn -> reply.

    Injection seams (offline tests, no network/credentials):
        transport=  TgClient transport stub (token still via polling_token())
        mp_transport= the multipart half of that stub (photos, documents,
                    voice) — a stub that only covers sendMessage leaves every
                    upload pointing at the real network
        chat=       override for the model callable (same pattern as
                    loop.run_turn's `chat` argument); when set, no ChatClient
                    is constructed and no endpoint is contacted
        repo=       repo root used to read web/settings.json (defaults to
                    mycore.cli.REPO — production and cli agree)
        channels=   injected route adapters (dict[str, Channel]); when None
                    the map is built from web/settings.json on each poll
        now/sleep=  clock and sleep for deterministic tests
    """

    def __init__(self, state_dir: str | Path, allowlist,
                 *, dry_run: bool = False,
                 transport=None, mp_transport=None, chat=None,
                 repo: str | Path | None = None,
                 channels=None,
                 now=lambda: time.time(), sleep=time.sleep,
                 max_poll_errors: int = MAX_POLL_ERRORS,
                 channel_only: bool = False) -> None:
        allow = frozenset(allowlist)
        if not allow and not channel_only:
            # Defense in depth: main() refuses earlier with exit 3; this guard
            # keeps direct construction from ever answering an open chat.
            # channel_only (0.5.85, user report #4) is the one legal empty:
            # main() Gate 1 proved no TG token exists AND >=1 non-TG channel
            # is enabled, so the TG leg below never polls and the empty
            # allowlist can never match anything (fail-closed preserved).
            raise ValueError("empty allowlist — fail-closed, refusing to run")
        self.channel_only = bool(channel_only)
        self.state = Path(state_dir)
        try:
            self.state.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        self.sessions = self.state / SESSIONS_DIR
        self.allowlist = allow
        self.dry_run = dry_run
        self.chat = chat                       # injected model callable or None
        self.channels = channels               # injected route adapters; None = built from settings
        self.repo = Path(repo) if repo is not None else Path(cli.REPO)
        self._now = now
        self._sleep = sleep
        self.max_poll_errors = max_poll_errors
        self._started = now()
        self._stop = False
        self._deny_stamp: dict[str, float] = {}
        # P2-1 usage-limit continuations: chat_id -> {text, session_key,
        # thread_id, stream, due}; resumed by the beat tick, cancelled by
        # /cancel or shutdown.
        self._rate_resume: dict = {}
        self._pick: dict[object, dict] = {}   # car B-4: last /pick list
        #   per chat {names: [session ids], fp: 4 hex}. In memory only:
        #   a restart makes every old button stale, never wrong.
        self._reflect_check = 0.0       # last evolution cron evaluation (clock)
        self._cron_check = 0.0          # last scheduler evaluation (clock)
        self._mission_check = 0.0       # last mission tick evaluation (clock)
        self._chan_check = 0.0          # last channel inbound poll (clock)
        self._sniff_check = 0.0         # last SENSE sweep/delivery evaluation
        self._away_check = 0.0          # car V-4: last away spool drain (clock)
        self._aipay_check = 0.0         # AI wallet auto top-up pass (clock)
        self._aipay_note: tuple[str, str] | None = None  # last AIPAY log line
        self._checkin_check = 0.0       # last daily check-in leg evaluation
        self._checkin_reason = ""       # last check-in hold reason (log dedupe)
        self._profiling_check = 0.0     # last owner-profiling leg evaluation
        self._prosearch_check = 0.0     # last outer-web search leg evaluation
        self._pipe_check = 0.0          # last acquisition-pipeline pass (clock)
        self._ledger_check = 0.0        # last daily usage-report evaluation (D2)
        self._fleet_sweep = 0.0         # last dead-run sweep (car A-2)
        self._auto_update_check = 0.0    # last auto-apply leg evaluation (G2)
        self._hold_state: dict[str, str] = {}   # car 7: gate log dedupe (leg -> code)
        self._tw: _Typewriter | None = None      # backlog: THIS turn's TG preview
        self._kb: dict | None = None             # 0.5.122: inline menu for THIS
        # reply (set by _command for start/help/model/lang, consumed once by
        # handle_update — never a second, parallel write path)
        # (single poll loop — one turn at a time; every deliver path consumes
        # or clears it, so a stale preview can never leak into a later send)
        # Queueing steering (batch 4-2, the TG producer): the shared ack
        # offset (run loop + the heartbeat-thread probe), the live-turn flag
        # that stops the probe claiming AFTER a turn ends, and the two
        # durable stores — one queue per session key (shared with the
        # console through the `tg:` / `console:` prefixes) and the inbound
        # journal for everything that may not be steered. Off by default:
        # run() enables the producer, --once never does.
        self._offset: int | None = None
        self._offset_lock = threading.Lock()
        self._in_flight: int | None = None   # uid the MAIN loop is handling
        # (only it may not be acked by a probe: it carries no durable
        # record yet, so a crash mid-turn must still redeliver it)
        # The producer probe's gate, ONE meaning: the run is live once it has
        # taken the batch queued BEFORE it started (`_pipeline_body`'s start
        # take), and is cleared in that run's finally. Set that late on
        # purpose: build_system_stack sits between the turn beginning and the
        # take, so a probe allowed any earlier could fetch an update inside
        # that window and have it merged at turn start instead of mid-run —
        # the same update under two different contracts (measured: the
        # 0.05 s test beat won that race on this host and lost it on CI).
        # Flipped under the offset lock and read under it, so the ordering is
        # decided, never assumed.
        self._turn_live = False
        self._steer_on = False
        self._steer_poll_err = 0
        # P1-2/P3 sweep timers: durable subagent resume + state retention.
        self._durable_sweep = now()
        self._stategc_sweep = now()
        self._steer_q = SteerQueue(state=self.state, directory=self.sessions)
        self._inbound = InboundJournal(self.state / INBOUND_NAME)
        self.log = ServiceLog(self.state / LOG_NAME, now=now)
        # Car B-3: the per-chat counter rides the service log (LRU drops and
        # corrupt-file resets are one line each, never silent).
        chatbudget.set_logger(self.log.write)
        self.lang = self._load_lang()
        # 0.5.122: the fingerprint of the lang.json we loaded — a console write
        # is picked up on the next inbound update without a restart.
        try:
            _st = self._lang_file_path().stat()
            self._lang_sig: tuple | None = (_st.st_mtime_ns, _st.st_size)
        except OSError:
            self._lang_sig = None
        # Car AD-1: the shared-transcript map (`channels.bridges`) lives in the
        # settings document, and _session_path runs several times per turn — so
        # the normalized map is cached under the settings file's own signature
        # (the same discipline as _lang_sig above; `_br_ready` distinguishes
        # "no settings file" from "not read yet").
        self._br_ready = False
        self._br_sig: tuple | None = None
        self._br_doc: dict = {"bridges": [], "problems": []}
        # HARD token gate (tg.py): dedicated MYCORE_TG_TOKEN required here too
        # — EXCEPT in channel-only mode (0.5.85): no token exists by
        # definition, so the client is built token-less (has_token=False ->
        # no menu sync, no getUpdates; every send path fails honestly via
        # tg._require if one is ever reached).
        if self.channel_only:
            self.tg = TgClient(token=None, token_env=POLL_BOT_ENV,
                               transport=transport,
                               mp_transport=mp_transport)
        else:
            self.tg = TgClient(token=TgClient.polling_token(),
                               token_env=POLL_BOT_ENV, transport=transport,
                               mp_transport=mp_transport)
        self.registry = build_registry(
            state_dir=self.state,
            disabled=resolve_disabled_tools(self._settings_doc()),
            deliver_files=True)   # file car: THIS surface can deliver files
        # Car 2-D5: surface MCP startup notes (success counts / honest skip
        # reasons) in the service log — the model never sees a silent miss.
        for note in getattr(self.registry, "mcp_notes", []):
            self.log.write("MCP", _scrub_paths(note)[:240])

    # ------------------------------------------------------------ control ---
    def stop(self) -> None:
        """Request a graceful stop (current turn finishes first)."""
        self._stop = True

    def install_signal_handlers(self) -> None:
        import signal

        def _handle(signum, _frame) -> None:
            name = getattr(signal, "Signals")(signum).name
            self.log.write("SIGNAL", f"sig={name}")
            self.stop()

        for sig in (signal.SIGTERM, signal.SIGINT):
            try:
                signal.signal(sig, _handle)
            except (ValueError, OSError):       # non-main thread (tests)
                pass

    # ------------------------------------------------------------- locale ---
    def _load_lang(self) -> str:
        """Persisted reply language (lang.json) -> pack code.

        Fail-soft by design: absent/garbage/unknown code falls back to the
        default pack (en) and never blocks startup; a rejected persisted
        value is logged once as LANG_FALLBACK (no secret/path detail).

        0.5.122 (novice item: the two language stores were disconnected): the
        bot still owns exactly ONE file — this one. The console reaches it by
        writing the SAME `<state>/lang.json` when its language pick CHANGES
        (web/server.py, _mirror_lang_to_service), and _set_lang mirrors the
        bot's choice back into `settings.language`. Neither surface ever
        guesses the other's state at startup, so a test or a second profile
        can never inherit a language it did not ask for.
        """
        code = read_lang_file(self.state / LANG_FILE_NAME)
        return code or i18n.DEFAULT_LANG

    def _t(self, key: str, fallback: str | None = None, **kw) -> str:
        """Localized user-visible string for the service-wide language.

        `fallback` (optional, positional) is the English template used when a
        pack is missing the key — the same contract `i18n.fmt` documents.
        """
        return i18n.fmt(self.lang, key, fallback, **kw)

    # ------------------------------------------------- leash (car 7, D11) ---
    def _leash_hold(self, leg: str, code: str, ctx: dict) -> None:
        """One LEASH_HOLD log line per hold STATE CHANGE per leg — the poll
        loop re-checks every cadence, so per-cycle lines would flood the log.
        The resume transition is logged once too (LEASH_RUN)."""
        if self._hold_state.get(leg, "") == code:
            return
        self._hold_state[leg] = code
        if code:
            self.log.write("LEASH_HOLD", f"leg={leg}", f"reason={code}",
                           f"detail={leash.block_detail(code, ctx)[:160]}")
        else:
            self.log.write("LEASH_RUN", f"leg={leg}")

    def _gate(self, turns: bool = True) -> tuple[bool, str, dict]:
        """The car-7 gate over the LIVE settings doc. `turns=True` = pause +
        today's budget (new-turn entries); `turns=False` = pause only (the
        pure automatic legs — sniff/reflect spend no model tokens).

        Car OPS-2 rides along: an admitted turn is the moment a 70%-spent
        budget becomes worth saying, so the quota check runs here (throttled
        in-process, one finding per band per UTC day, fail-soft — an alert can
        never refuse or fail a turn)."""
        ok, code, ctx = leash.gate(self._settings_doc(), turns=turns)
        if turns:
            try:
                from . import quota
                quota.maybe_alert(self._settings_doc())
            except Exception:  # noqa: BLE001 — an alert never breaks a turn
                pass
        return ok, code, ctx

    def _chat_gate(self, chat_key: str) -> tuple[bool, str, dict]:
        """Car B-3: the per-chat spend cap over the LIVE settings doc. The
        spend half is `mycore.chatbudget` — the same attempts the meter
        counts — so the gate can never read a counter usage did not write.
        Shipped off (`enabled: false`): one dict read, no file touch."""
        return leash.chat_gate(self._settings_doc(), chat_key)

    # -------------------------------------------------------------- loop ----
    def _warm_body_layer(self) -> None:
        """Batch 4 item 4: prime the body-layer read cache, the suppression
        ledger snapshot and the model config resolution ONCE, off the first
        turn's critical path. Read-only by contract: it opens files, never
        writes settings, ledger rows or session lines, and a failure is one
        sanitized log line (the exception class) — the first turn re-derives
        everything itself, so warm-up can only ever make it faster."""
        try:
            from . import assembly
            err = assembly.warm_startup()
        except Exception as e:  # noqa: BLE001 — warm-up must never break boot
            err = type(e).__name__
        if err:
            self.log.write("WARM_BODY", f"err={err}")

    def run(self, once: bool = False) -> int:
        """getUpdates loop with offset bookkeeping + bounded backoff.

        Stops on self._stop (SIGTERM/SIGINT finish the current turn first),
        on --once after at most one handled update (or one empty fetch), or
        by raising TgError after max_poll_errors consecutive failures.
        Returns the number of handled updates (drain-handled included; an
        update the steering producer consumed on the beat thread is owned
        by the queue/journal and is not counted here).

        The offset lives on the instance (not a local): the typing-heartbeat
        producer shares it, and both sides advance it only past durably
        recorded updates — a skip means "someone already owns this uid"
        (the producer journaled it, or the journal holds it from before a
        restart), never "drop it".
        """
        processed = 0
        errors = 0
        # channel-only (0.5.85, user report #4): no token -> no getUpdates,
        # no menu sync — every OTHER leg (channels/cron/reflect/sniff/
        # mission/ledger/release-check) still runs; the loop is paced by a
        # 1s tick because there is no long-poll to block on.
        tg_poll = self.tg.has_token and not self.channel_only
        with self._offset_lock:
            self._offset = None            # each run starts at Telegram's own
            self._turn_live = False        # unconfirmed tail (pre-existing)
            self._in_flight = None
        # The TG steering producer rides the typing heartbeat (module
        # docstring): off in --once (tooling keeps its exact one-update
        # semantics and never consumes a second update on a beat), off in
        # dry-run (that mode has no heartbeat), off without a token.
        self._steer_on = bool(tg_poll and not once and not self.dry_run)
        self.log.write("LOOP_START", f"mode={'once' if once else 'poll'}"
                       f"{' channel-only' if not tg_poll else ''}")
        # Batch 4 item 4: the first turn of a fresh service must not pay the
        # body layer's cold read (~15ms of open+read+close, the largest
        # synchronous cost on the turn's pre-model path). Off the critical
        # path, on a daemon thread, and only for a run that actually serves
        # (the --once tooling legs exit before it could matter); it writes
        # nothing — a warm read cache is a performance artefact only, and
        # every read path still applies suppression on its own.
        if not once:
            threading.Thread(target=self._warm_body_layer,
                             daemon=True, name="warm-body").start()
        # Discoverability car: publish (or clear) the TG command menu ONCE,
        # before the first getUpdates — a settings edit applies on the next
        # service start. Guard + try/except both live here so no menu failure
        # can ever reach the poll loop (fail-soft, one log line).
        if tg_poll:
            self._sync_bot_menu()
        try:
            while not self._stop:
                if not once:
                    # Inbound-journal drain (TG steering producer): the
                    # updates a previous turn deferred are handled here,
                    # BEFORE the next fetch, so the oldest instruction is
                    # always answered first and a crash-replayed entry is
                    # consumed exactly once. Marked done only AFTER the
                    # handle: a crash in between re-handles once (the
                    # honest duplicate window) instead of dropping.
                    for entry in self._drain_inbound():
                        if self._stop:
                            break
                        self.handle_update(entry["update"])
                        processed += 1
                        try:
                            self._inbound.mark_done(entry["uid"])
                        except SteerError as e:
                            self.log.write("INBOUND_ERR", "phase=mark",
                                           f"code={e.code}")
                        if self._stop:
                            break
                if tg_poll:
                    timeout = 0 if once else DEFAULT_POLL_TIMEOUT
                    with self._offset_lock:
                        off = self._offset
                    try:
                        updates = self.tg.get_updates(offset=off,
                                                      timeout=timeout)
                    except TgError as e:
                        if once:
                            self.log.write("POLL_ERR", "mode=once", f"err={str(e)[:120]}")
                            raise
                        errors += 1
                        self.log.write("POLL_ERR", f"n={errors}", f"err={str(e)[:120]}")
                        if errors >= self.max_poll_errors:
                            raise
                        if self._stop:
                            break
                        self._sleep(min(30.0, 1.5 ** min(errors, 10)))
                        continue
                    if errors:
                        # recovery is observable too (owner 2026-11-13):
                        # POLL_ERR n=N followed by a good poll now closes
                        # the loop instead of leaving N dangling forever.
                        self.log.write("POLL_RECOVER", f"n={errors}")
                    else:
                        # Healthy polls need a timestamp too: otherwise a live
                        # process with a dead poll loop has no success event
                        # the console can measure. One line per completed poll
                        # (~30s), bounded by the existing 1MB rotation.
                        self.log.write("POLL_OK", f"updates={len(updates)}")
                    errors = 0
                else:
                    updates: list[dict] = []   # channel-only: legs only
                self._maybe_reflect()          # evolution cron leg (no-op when off)
                self._maybe_fire_cron()        # scheduler leg (no-op with no due jobs)
                self._maybe_resume_rate_limit()
                self._maybe_tick_missions()    # mission leg (0.5.44; no-op without an active mission)
                self._maybe_sniff()            # SENSE leg (SNIFF car; no-op when off/paused)
                self._maybe_checkin()          # small-talk leg (P-C; opt-in, one turn a day)
                self._maybe_profile()          # owner-profiling leg (need-A; local only, no tokens)
                self._maybe_prosearch()        # outer-web search leg (need-A P1; the only egress)
                self._maybe_pipeline()         # acquisition pipeline leg (no-op when off)
                self._maybe_ledger()           # D2 ledger leg (no-op when off/already sent)
                self._maybe_release_check(once=once)  # car G: daily release notice (skipped in --once tooling)
                self._maybe_auto_update(once=once)  # G2: daily auto-apply (off by default, skipped in --once)
                self._maybe_poll_channels()    # channel leg (throttled, fail-soft)
                self._maybe_away()            # car V-4: away spool -> the phone
                self._maybe_aipay()           # AI wallet: bounded auto top-up pass
                self._maybe_sweep_fleets()     # car A-2: dead-owner run rows
                self._maybe_resume_durable()   # P1-2: durable subagent records
                self._maybe_state_gc()         # P3: bounded state retention
                if once and not updates:
                    break                          # nothing pending: exit 0
                for upd in updates:
                    if not isinstance(upd, dict):
                        continue
                    uid = upd.get("update_id")
                    if isinstance(uid, int) and not isinstance(uid, bool):
                        with self._offset_lock:
                            # Ack bookkeeping (unchanged) plus the
                            # producer's ownership tests: a uid below the
                            # shared offset was already steered/journaled
                            # by the beat thread, and a uid the journal
                            # still holds is a redelivery from before a
                            # restart — either way the drain owns it, and
                            # the offset moves past it so it is confirmed
                            # exactly once (never handled twice here).
                            owned = ((self._offset is not None
                                      and uid < self._offset)
                                     or self._journal_holds(uid))
                            self._offset = max(self._offset or 0, uid + 1)
                            if not owned:
                                # claimed AND in flight in one step, so a
                                # probe can never snapshot "nothing in
                                # flight" between the claim and the handle
                                self._in_flight = uid
                        if owned:
                            continue
                        try:
                            self.handle_update(upd)
                        finally:
                            with self._offset_lock:
                                if self._in_flight == uid:
                                    self._in_flight = None
                    else:
                        # not ackable (no integer update_id): handled, never
                        # claimed — the same bookkeeping as before the
                        # producer existed.
                        self.handle_update(upd)
                    processed += 1
                    if once or self._stop:
                        break
                if once:
                    break
                if not tg_poll:
                    self._sleep(1.0)      # channel-only: pace the legs
        finally:
            self.log.write("LOOP_END", f"processed={processed}")
        return processed

    # ------------------------------------------------ command menu (TG) ---
    def _menu_description(self, lang: str, name: str) -> str:
        """One command-menu line in `lang`: the pack's menu.<cmd> text, the
        English text when the pack is short, the command NAME when even the
        default pack is missing it (never the raw key — a beginner must not
        read `menu.cron` in Telegram's own menu)."""
        text = i18n.get(lang, "menu." + name, "")
        if not text or text == "menu." + name:
            text = i18n.get(i18n.DEFAULT_LANG, "menu." + name, name)
        return text

    def _sync_bot_menu(self) -> None:
        """Publish or clear the Telegram command menu from web/settings.json.

        botmenu.enabled=false -> deleteMyCommands (the default scope AND every
        per-language scope we may have published); enabled (or an absent
        block = the shipped default ON) -> setMyCommands with botmenu.commands
        (absent/empty = every BOT_COMMANDS entry), each described by the
        `menu.<cmd>` pack key.

        0.5.122 (owner ask: the menu must follow the reply language): every
        discovered pack gets its OWN menu — the default pack publishes with no
        `language_code` (Telegram's fallback for locales we have no pack for),
        each other pack under its own code. Dropping a new `overlay/locales/
        <code>.json` file is therefore enough to get a menu in that language;
        no code change, exactly like the reply packs themselves.
        Fail-soft by contract: any settings read problem or Telegram error is
        one log line — the poll loop starts either way.
        """
        block = self._settings_doc().get("botmenu")
        block = block if isinstance(block, dict) else {}
        langs = i18n.languages() or [i18n.DEFAULT_LANG]
        try:
            if block.get("enabled") is False:
                for code in [None] + [c for c in langs
                                      if c != i18n.DEFAULT_LANG]:
                    try:
                        self.tg.delete_my_commands(language_code=code)
                    except TgError as e:
                        self.log.write("BOT_MENU_ERR",
                                       f"lang={code or 'default'}",
                                       f"err={str(e)[:120]}")
                self.log.write("BOT_MENU", "action=delete",
                               f"langs={len(langs)}")
                return
            names = block.get("commands")
            if not isinstance(names, list):
                names = []
            known = [n for n in names if n in BOT_COMMANDS]  # hand-edited junk
            if len(known) != len(names):
                self.log.write("BOT_MENU", "action=set",
                               "note=dropped_unknown_command")
            if not known:                      # absent / empty / all-invalid
                known = list(BOT_COMMANDS)
            published = 0
            first_err = ""
            for code in langs:
                menu = [{"command": n,
                         "description": self._menu_description(code, n)}
                        for n in known]
                # the DEFAULT pack owns Telegram's fallback scope
                scope = None if code == i18n.DEFAULT_LANG else code
                try:
                    self.tg.set_my_commands(menu, language_code=scope)
                    published += 1
                except TgError as e:
                    first_err = first_err or str(e)[:120]
                    self.log.write("BOT_MENU_ERR", f"lang={code}",
                                   f"err={str(e)[:120]}")
            self.log.write("BOT_MENU", "action=set", f"n={len(known)}",
                           f"langs={published}")
            if published == 0 and first_err:
                self.log.write("BOT_MENU_ERR", f"err={first_err}")
        except TgError as e:
            self.log.write("BOT_MENU_ERR", f"err={str(e)[:120]}")
        except Exception as e:          # noqa: BLE001 — never break the loop
            self.log.write("BOT_MENU_ERR", f"err={type(e).__name__}")

    # ------------------------------------------- inline menu (0.5.122) ---
    def _cast_label(self, cast: str) -> str:
        """The localized persona name (pack key `cast.<id>`)."""
        return self._t("cast." + cast)

    def _tone_label(self, tone: str) -> str:
        """The localized tone name (pack key `tone.<id>`)."""
        return self._t("tone." + tone)

    # ----------------------------- adaptive shortcuts (car N-C, design 2.4) --
    def _menu_plan(self) -> dict:
        """The live FREQUENT plan: one derive over the stored counter file.

        `sync()` is the module's ONE derivation writer (it persists only when
        `mycore.menu.auto_add` is on and the set actually changed). With the
        shipped defaults this is a read, so painting the menu can never
        create the thing the owner has not allowed.
        """
        cfg, err = menuusage.safe_config(menuusage.settings_block(self.repo))
        if err:
            self.log.write("USAGE_ERR", "phase=config")
        try:
            return menuusage.sync(self.state, cfg, now=self._now(),
                                  log=self.log.write)
        except Exception:  # noqa: BLE001 — a derived row never breaks a menu
            self.log.write("USAGE_ERR", "phase=derive")
            return menuusage.derive(menuusage.fresh_state(), cfg,
                                    now=self._now())

    def _menu_shortcuts(self) -> list[str]:
        """The shortcuts this chat would be offered (empty = no FREQUENT)."""
        plan = self._menu_plan()
        return list(plan["shortcuts"]) if plan["enabled"] else []

    def _menu_text(self, page: str, chat_id: int | str) -> str:
        """The text of one menu page (localized to the CURRENT language, so a
        switch immediately shows itself)."""
        if page == "model":
            text = self._t("menu.page.model",
                           model=self._model_for_chat(chat_id).model)
            extra = len(self._allowed_models()) - MENU_MODEL_ROWS
            if extra > 0:                  # honest: the rest is one command away
                text += "\n" + self._t("menu.page.modelMore", n=extra)
            return text
        if page == "lang":
            return self._t("menu.page.lang", lang=self.lang)
        if page == "voice":
            # Car N-D: the page shows the ACTIVE choice and its wording, so a
            # tap is never a blind switch (the style line is what makes the
            # character audible in the reply text too).
            cfg, _err = self._conversation_cfg()
            style = voicecast.style_line(cfg["cast"], cfg.get("custom")) \
                or self._t("cmd.voice.noStyle")
            return self._t("menu.page.voice",
                           cast=self._cast_label(cfg["cast"]),
                           tone=self._tone_label(cfg["tone"]),
                           style=style)
        if page == "more":
            return self._t("menu.page.more")
        if page == "frequent":
            # Car N-C: the page names the window it ranks over, so a row is
            # never a mystery (and an empty page explains itself instead of
            # showing a lone Back button with no words).
            if not self._menu_shortcuts():
                return self._t("menu.page.frequentEmpty")
            return self._t("menu.page.frequent")
        return self._t("menu.page.top")

    def _menu_keyboard(self, page: str, chat_id: int | str) -> dict:
        """The inline keyboard of one menu page — pure presentation.

        Every button carries only what the handler re-verifies: a page name, a
        POSITION in the live whitelist / persona table, a pack code, an item
        fingerprint, or one of the read-only command names in MENU_CMDS. No
        model id, no persona id, no path, no setting value and no user text
        ever enters callback_data (Telegram stores it in plain text on its own
        servers and echoes it back). A long model id is truncated in the LABEL
        only; the index it carries stays exact.
        """
        rows: list[list[dict]] = []
        if page == "model":
            ids = self._allowed_models()
            cur = self._model_for_chat(chat_id).model
            # MENU_MODEL_ROWS choices + the Back row = 11 rows, inside the
            # transport's 12-row bound even for the full 32-id whitelist.
            for idx, mid in enumerate(ids[:MENU_MODEL_ROWS]):
                label = mid if len(mid) <= MENU_MAX_MODEL_BTN else \
                    mid[:MENU_MAX_MODEL_BTN - 1] + "\u2026"
                label = self._mask_outbound(label)[0]   # a label is OUTBOUND too
                rows.append([{"text": ("\u2713 " + label if mid == cur
                                        else label),
                              "callback_data": f"{MENU_CB_PREFIX}:model:{idx}:"
                                               f"{menu_model_fp(mid)}"}])
        elif page == "lang":
            for code in i18n.languages():
                name = i18n.get(code, "lang.name", code)
                rows.append([{"text": ("\u2713 " + name if code == self.lang
                                        else name),
                              "callback_data": f"{MENU_CB_PREFIX}:lang:{code}"}])
        elif page == "voice":
            # Car N-D (design N9: a STATIC page — a voice is a preference, not
            # a habit). One row per persona (6 built-in + custom), then the
            # active persona's own tones (<= MENU_VOICE_TONES so the page stays
            # inside the 12-row bound even for `custom`), then Back.
            cfg, _err = self._conversation_cfg()
            cur = cfg["cast"]
            for idx, cid in enumerate(voicecast.CAST_IDS + ("custom",)):
                label = self._mask_outbound(self._cast_label(cid))[0]
                rows.append([{"text": ("\u2713 " + label if cid == cur
                                        else label),
                              "callback_data": f"{MENU_CB_PREFIX}:cast:{idx}:"
                                               f"{menu_model_fp(cid)}"}])
            tones = voicecast.tones_for(cur)[:MENU_VOICE_TONES]
            for idx, tone in enumerate(tones):
                label = self._mask_outbound(self._tone_label(tone))[0]
                rows.append([{"text": ("\u2713 " + label
                                        if tone == cfg["tone"] else label),
                              "callback_data": f"{MENU_CB_PREFIX}:tone:{idx}:"
                                               f"{menu_model_fp(tone)}"}])
        elif page == "more":
            # The rest of the read-only commands, two per row (a phone column
            # is narrow; the top page keeps only the three everyone needs).
            names = list(MENU_MORE_CMDS)
            for i in range(0, len(names), 2):
                row = []
                for name in names[i:i + 2]:
                    row.append({"text": self._t("menu.btn." + name),
                                "callback_data":
                                    f"{MENU_CB_PREFIX}:cmd:{name}"})
                rows.append(row)
        elif page == "frequent":
            # Car N-C (design 2.4): one row per derived shortcut, the label
            # from the template's own `menu.btn.<template>` key, the payload
            # a POSITION plus the template's fingerprint. Tapping one RUNS
            # the capability it stands for (the same path `mm:cmd:<name>`
            # takes) — no new gate, no new permission (decision N10).
            for idx, template in enumerate(
                    self._menu_shortcuts()[:MENU_FREQUENT_ROWS]):
                label = self._mask_outbound(self._t("menu.btn." + template))[0]
                rows.append([
                    {"text": label,
                     "callback_data": f"{MENU_CB_PREFIX}:shortcut:{idx}:"
                                      f"{menu_model_fp(template)}"}])
        else:
            rows.append([
                {"text": self._t("menu.btn.model"),
                 "callback_data": f"{MENU_CB_PREFIX}:model"},
                {"text": self._t("menu.btn.lang"),
                 "callback_data": f"{MENU_CB_PREFIX}:lang"},
            ])
            # Car N-C: the Frequent row is present ONLY while the owner lets
            # the dog create shortcuts and there is one to show (design N12:
            # turning `auto_add` off hides the row again, and the row budget
            # is unchanged either way).
            second = [{"text": self._t("menu.btn.voice"),
                       "callback_data": f"{MENU_CB_PREFIX}:voice"}]
            if self._menu_shortcuts():
                second.append({"text": self._t("menu.btn.frequent"),
                               "callback_data": f"{MENU_CB_PREFIX}:frequent"})
            rows.append(second)
            rows.append([
                {"text": self._t("menu.btn.status"),
                 "callback_data": f"{MENU_CB_PREFIX}:cmd:status"},
                {"text": self._t("menu.btn.help"),
                 "callback_data": f"{MENU_CB_PREFIX}:cmd:help"},
            ])
            rows.append([
                {"text": self._t("menu.btn.version"),
                 "callback_data": f"{MENU_CB_PREFIX}:cmd:version"},
                {"text": self._t("menu.btn.more"),
                 "callback_data": f"{MENU_CB_PREFIX}:more"},
            ])
        if page != "top":
            rows.append([{"text": self._t("menu.btn.back"),
                          "callback_data": f"{MENU_CB_PREFIX}:top"}])
        return {"inline_keyboard": rows}

    def _answer(self, cq_id: str, text: str | None = None) -> None:
        """Best-effort ack (the client's spinner stops either way)."""
        if self.dry_run:
            return
        try:
            self.tg.answer_callback_query(cq_id, text=text)
        except TgError as e:
            self.log.write("MENU_ERR", "phase=answer", f"err={str(e)[:100]}")

    def _menu_edit(self, chat_id: int, message_id: int, text: str,
                   markup: dict | None, *,
                   remove_markup: bool = False) -> bool:
        """Replace the menu message in place (the one message the user tapped,
        so the chat never fills with menu copies). "message is not modified" is
        a NORMAL outcome (tapping the page you are on) and stays silent; every
        other failure is one honest log line and leaves the old message.

        `remove_markup` (car P-B) detaches a one-shot keyboard (the PROACTIVE
        MUTE/MORE row): `markup=None` would leave it on screen, so the caller
        that wants it gone says so."""
        text, masked = self._mask_outbound(text)
        if masked:
            self.log.write("OUTBOUND_MASK", f"hits={masked}")
        if self.dry_run:
            self.log.write("DRYRUN_MENU", f"chat={redact_chat(chat_id)}",
                           f"chars={len(text)}")
            return False
        try:
            self.tg.edit_message(chat_id, message_id, text,
                                 reply_markup=markup,
                                 remove_markup=remove_markup)
            return True
        except TgError as e:
            if "not modified" not in str(e):
                self.log.write("MENU_ERR", "phase=edit",
                               f"chat={redact_chat(chat_id)}",
                               f"err={str(e)[:100]}")
            return False

    def _menu_show(self, chat_id: int, message_id: int, page: str) -> None:
        """Paint one page into the tapped message."""
        self._menu_edit(chat_id, message_id, self._menu_text(page, chat_id),
                        self._menu_keyboard(page, chat_id))

    def handle_callback_query(self, upd: dict) -> None:
        """One inline-button press -> (auth gate) -> the ONE action it names.

        Same fail-closed order as a message: an unauthenticated press is
        ignored (throttled DENY log, no chat message, no state change). It IS
        acked with an EMPTY body, so the client's spinner stops and the answer
        carries no information at all (a presser already sees the message the
        button is attached to; the ack adds nothing). Everything a
        button can do already exists as a command (/model, /lang, /status,
        /help, /version); this is a second WAY TO ASK, never a second gate.
        """
        cq = upd.get("callback_query")
        if not isinstance(cq, dict):
            return
        cq_id = cq.get("id")
        frm = cq.get("from") if isinstance(cq.get("from"), dict) else {}
        uid = frm.get("id")
        msg = cq.get("message") if isinstance(cq.get("message"), dict) else {}
        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        cid = chat.get("id")
        mid = msg.get("message_id")
        if not isinstance(cq_id, str) or not cq_id:
            self.log.write("NOTE", "kind=callback_without_id ignored")
            return
        if not isinstance(cid, int) or isinstance(cid, bool):
            self.log.write("NOTE", "kind=callback_without_chat ignored")
            self._answer(cq_id)
            return
        self.log.write("IN", f"chat={redact_chat(cid)}", "kind=callback")
        self._refresh_lang()               # a console language pick lands here
        # THE gate: the presser's user id, exactly like a message (an attacker
        # cannot forge `from.id`). `message.chat.id` is where the button was
        # drawn and where the repaint goes — the same chat a command reply
        # would use, so gating it again would only break group chats.
        if uid not in self.allowlist:
            self._warn_denied(cid)
            self._answer(cq_id)          # empty ack: no text, no state change
            return
        if not isinstance(mid, int) or isinstance(mid, bool):
            # no message to repaint (a keyboard attached to an inline-mode
            # result, which this bot never sends): ack and change nothing —
            # a menu action always belongs to the message it was drawn on.
            self.log.write("NOTE", "kind=callback_without_message ignored")
            self._answer(cq_id)
            return
        data = cq.get("data")
        if isinstance(data, str) and data.startswith(PRO_CB_PREFIX + ":"):
            # Car P-B: a MUTE/MORE press on a PUSHED observation — its own
            # grammar (pro:...), the SAME allowlist gate above, and the one
            # tag rule below. It never repaints a menu page.
            self._handle_proactive_callback(cq_id, cid, mid, msg, data)
            return
        if isinstance(data, str) and data.startswith(PICK_CB_PREFIX + ":"):
            # Car B-4: a /pick button. Its own grammar (pk:...), the SAME
            # allowlist gate above; it never repaints a menu page.
            self._handle_pick_callback(cq_id, cid, mid, msg, data)
            return
        if isinstance(data, str) and data.startswith("aw:"):
            # Car V-4: an approve/reject press on an AWAY message. Its own
            # grammar (aw:...), the SAME allowlist gate above; the approval
            # itself happens in the console (this is the remote finger).
            self._handle_away_callback(cq_id, cid, mid, msg, data)
            return
        if isinstance(data, str) and data.startswith("cp:"):
            # Desktop control approval buttons: same owner gate, plan row
            # must belong to this chat and still be pending.
            self._handle_computer_callback(cq_id, cid, mid, msg, data)
            return
        parsed = parse_menu_callback(data)
        if parsed is None:
            self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                           "reason=unknown_data")
            self._answer(cq_id, self._t("menu.stale"))
            return
        kind, arg = parsed
        # Car N-B: recording point TWO — a menu navigation or pick, named by
        # the page and (when it is a closed value) the item. Never the tap's
        # payload, never a persona id, never a language name the packs do not
        # have: `_menu_usage_id` maps a validated callback onto the vocabulary.
        self._usage(_menu_usage_id(kind, arg))
        ctid = msg.get("message_thread_id")
        ctid = ctid if isinstance(ctid, int) and not isinstance(ctid, bool) \
            else None
        try:
            if kind == "page":
                self._answer(cq_id)
                self._menu_show(cid, mid, str(arg))
                return
            if kind == "model":
                ids = self._allowed_models()
                idx, fp = arg if isinstance(arg, tuple) else (-1, "")
                if idx < 0 or idx >= len(ids):
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=model_index_out_of_range")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "model")
                    return
                model = ids[idx]
                if fp and fp != menu_model_fp(model):
                    # the whitelist moved under the button: refuse, do not
                    # guess which model the user meant
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=model_fingerprint_mismatch")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "model")
                    return
                try:
                    self._write_override(cid, model)
                except OSError:
                    self.log.write("MODEL_SET_ERR", f"chat={redact_chat(cid)}",
                                   "err=write_failed")
                    self._answer(cq_id, self._t("cmd.model.save_err"))
                    return
                self.log.write("MODEL_SET", f"chat={redact_chat(cid)}",
                               f"model={self._mask_outbound(model)[0]}",
                               f"idx={idx}", "via=menu")
                self._answer(cq_id, self._mask_outbound(
                    self._t("cmd.model.set", model=model))[0])
                self._menu_show(cid, mid, "model")
                return
            if kind == "lang":
                code = str(arg).strip().lower()
                if not i18n.has_lang(code):
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=unknown_lang")
                    self._answer(cq_id, self._t("menu.stale"))
                    return
                if self._set_lang(code, cid) != "ok":
                    self._answer(cq_id, self._t("cmd.lang.save_err"))
                    return
                # the command menu itself follows the new language
                # immediately (owner ask), then the page repaints in it
                self._sync_bot_menu()
                self._answer(cq_id, self._t("cmd.lang.set", lang=code))
                self._menu_show(cid, mid, "lang")
                return
            if kind == "cast":
                # Car N-D: the Voice page's persona row. The button carries a
                # POSITION + the persona's fingerprint, both re-checked here
                # against the live table — a stale page answers `menu.stale`
                # and repaints instead of silently switching to whatever slid
                # into that slot (design acceptance 3).
                ids = voicecast.CAST_IDS + ("custom",)
                idx, fp = arg if isinstance(arg, tuple) else (-1, "")
                cur, _err = self._conversation_cfg()
                if idx < 0 or idx >= len(ids):
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=cast_index_out_of_range")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "voice")
                    return
                cast = ids[idx]
                if fp != menu_model_fp(cast):
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=cast_fingerprint_mismatch")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "voice")
                    return
                tones = voicecast.tones_for(cast)
                # A tone belongs to a persona: switching the persona keeps the
                # current tone when it is legal there and otherwise falls back
                # to the persona's first tone — and the confirmation names the
                # tone that actually landed, so the fallback is never silent.
                tone = cur["tone"] if cur["tone"] in tones else tones[0]
                ok, _cfg = self._voice_write(cid, cast=cast, tone=tone,
                                             via="menu")
                if not ok:
                    self._answer(cq_id, self._t("cmd.voice.save_err"))
                    return
                self._answer(cq_id, self._t("cmd.voice.set",
                                            cast=self._cast_label(cast),
                                            tone=self._tone_label(tone)))
                self._menu_show(cid, mid, "voice")
                return
            if kind == "tone":
                idx, fp = arg if isinstance(arg, tuple) else (-1, "")
                cur, _err = self._conversation_cfg()
                tones = voicecast.tones_for(cur["cast"])
                if idx < 0 or idx >= len(tones):
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=tone_index_out_of_range")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "voice")
                    return
                tone = tones[idx]
                if fp and fp != menu_model_fp(tone):
                    # the persona changed under the page (its tone list did
                    # too): refuse, never switch to the tone that moved here
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=tone_fingerprint_mismatch")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "voice")
                    return
                ok, _cfg = self._voice_write(cid, tone=tone, via="menu")
                if not ok:
                    self._answer(cq_id, self._t("cmd.voice.save_err"))
                    return
                self._answer(cq_id, self._t("cmd.voice.set",
                                            cast=self._cast_label(cur["cast"]),
                                            tone=self._tone_label(tone)))
                self._menu_show(cid, mid, "voice")
                return
            if kind == "go":
                # 2026-12-07: "continue" — the ordinary chat turn, run again
                # in the same session so the model still has the work it had
                # already done. Typed and tapped take the identical path.
                self._answer(cq_id)
                tid = msg.get("message_thread_id")
                tid = tid if isinstance(tid, int) and not isinstance(tid, bool) \
                    else None
                skey = f"{cid}:{tid}" if tid is not None else cid
                self._kb = None
                reply = self._pipeline(cid, self._t("cont.text"),
                                       session_key=skey, thread_id=tid,
                                       stream=not self._reply_is_spoken("text"))
                kb = self._kb
                self._kb = None
                if reply:
                    self._finish_reply(cid, reply, thread_id=tid,
                                       reply_markup=kb)
                self._drain_photos(cid, tid)
                self._drain_files(cid, tid)
                return
            if kind == "shortcut":
                # Car N-C: a FREQUENT row. The button carries a POSITION plus
                # the template's fingerprint, both re-checked against the live
                # derived list — a stale row answers `menu.stale` and repaints
                # the page instead of running whatever moved into that slot,
                # and NOTHING is written (no settings, no counter beyond the
                # tap itself).
                names = self._menu_shortcuts()
                idx, fp = arg if isinstance(arg, tuple) else (-1, "")
                if idx < 0 or idx >= len(names):
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=shortcut_index_out_of_range")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "top")
                    return
                template = names[idx]
                if fp != menu_model_fp(template):
                    self.log.write("MENU_REJECT", f"chat={redact_chat(cid)}",
                                   "reason=shortcut_fingerprint_mismatch")
                    self._answer(cq_id, self._t("menu.stale"))
                    self._menu_show(cid, mid, "top")
                    return
                # the SAME path `mm:cmd:<name>` takes: the template's name IS
                # the command that owns the capability (design N10 — never a
                # second gate, never a new permission)
                self._answer(cq_id)
                out = self._command(cid, "/" + template, thread_id=ctid)
                self._menu_edit(cid, mid, out,
                                self._menu_keyboard("top", cid))
                return
            if kind == "cmd":
                name = str(arg)
                self._answer(cq_id)
                out = self._command(cid, "/" + name, thread_id=ctid)
                self._menu_edit(cid, mid, out,
                                self._menu_keyboard("top", cid))
                return
        except Exception as e:      # noqa: BLE001 — one bad press, one line
            self.log.write("MENU_ERR", f"chat={redact_chat(cid)}",
                           f"err={type(e).__name__}")

    # ------------------------------------------------------------- auth -----
    def _warn_denied(self, chat_id: object) -> None:
        """Throttled WARN for unauthorized senders. Never replies to them."""
        key = str(chat_id)
        nowt = self._now()
        last = self._deny_stamp.get(key)
        if last is None or nowt - last >= DENY_WARN_THROTTLE:
            self._deny_stamp[key] = nowt
            self.log.write("DENY", f"chat={redact_chat(chat_id)}",
                           "reason=not-in-allowlist")

    def handle_update(self, upd: dict) -> None:
        """One update -> (auth gate) -> command or chat turn -> single send."""
        if not isinstance(upd, dict):
            return
        # 0.5.122: an inline-button press is its own update kind (it carries no
        # `message`), so it is routed BEFORE the message branch. It passes the
        # SAME allowlist gate — see handle_callback_query.
        if isinstance(upd.get("callback_query"), dict):
            try:
                self.handle_callback_query(upd)
            except Exception as e:   # noqa: BLE001 — a hostile button must not
                # kill the poll loop: one line, the update is spent.
                self.log.write("MENU_ERR", "phase=update",
                               f"err={type(e).__name__}")
            return
        msg = upd.get("message")
        if not isinstance(msg, dict):
            self.log.write("NOTE", "kind=non_message_update ignored")
            return
        frm = msg.get("from") or {}
        uid = frm.get("id")
        chat = msg.get("chat") or {}
        cid = chat.get("id")
        if not isinstance(cid, int):
            self.log.write("NOTE", "kind=missing_chat_id ignored")
            return
        # Inbound observability (owner 2026-11-13): one IN line per fetched
        # update BEFORE the allowlist gate — without it a silent turn is
        # indistinguishable from "never fetched". Kind only, never content.
        if isinstance(msg.get("text"), str) and msg.get("text").strip():
            in_kind = "text"
        elif any(isinstance(msg.get(k), dict)
                 for k in ("voice", "audio", "video_note", "photo",
                           "document", "sticker")):
            in_kind = "media"
        else:
            in_kind = "other"
        self.log.write("IN", f"chat={redact_chat(cid)}", f"kind={in_kind}")
        self._refresh_lang()               # a console language pick lands here
        if uid not in self.allowlist:
            self._warn_denied(cid)
            return                                   # no reply, ever
        # Car A-3: an authenticated inbound message acknowledges the last
        # unprompted one (the decay streak resets). Counters only — no
        # content, no chat id, one atomic write.
        self._proactive_note_inbound()
        text = msg.get("text")
        # Forum topic (car 4a-M3): a threaded message keeps ITS OWN pipeline
        # session under "{cid}:{tid}" so two topics never share context;
        # commands (/cron, /checkpoint, /model, ...) stay chat-level by
        # design — their state is chat-wide. The reply threads back via
        # message_thread_id when the update carried one (tg.send_message).
        # Computed BEFORE the voice branch so voice replies thread identically.
        tid = msg.get("message_thread_id")
        if not isinstance(tid, int) or isinstance(tid, bool):
            tid = None
        if not isinstance(text, str) or not text.strip():
            # Car 4c: a voice/audio note (no usable text) -> STT -> the very
            # same command/pipeline path below. C2 B-2: a round VIDEO note
            # rides the identical path (its mp4 carries an audio track, and
            # stt._decode picks the audio stream, so nothing else changes).
            # Anything else without text is still ignored, exactly as before.
            med = msg.get("voice")
            if not isinstance(med, dict):
                med = msg.get("audio")
            if not isinstance(med, dict):
                med = msg.get("video_note")
            if isinstance(med, dict):
                self._handle_voice(cid, med, tid)
                return
            # File transfer car (0.5.90): a document with no usable text is
            # the same story as a voice note — save it, then run the note
            # through the VERY same command/pipeline path below.
            doc = msg.get("document")
            if isinstance(doc, dict):
                self._handle_document(cid, doc, tid)
            return
        text = text.strip()
        # car C1 (A-2): a REPLY carries the target message's text — /rewind
        # uses it to locate the message (other commands ignore it).
        reply_text = None
        rtm = msg.get("reply_to_message")
        if isinstance(rtm, dict):
            cand = rtm.get("text") or rtm.get("caption")
            if isinstance(cand, str) and cand.strip():
                reply_text = cand.strip()
        try:
            if text.startswith("/"):
                self._kb = None
                ctype = chat.get("type")
                reply = self._command(cid, text, reply_text=reply_text,
                                      thread_id=tid,
                                      chat_type=ctype if isinstance(ctype, str)
                                      else "")
                kb = self._kb            # a command may attach the inline menu
                self._kb = None
            else:
                skey = f"{cid}:{tid}" if tid is not None else cid
                # a chat turn may attach the one-tap CONTINUE button (only
                # when it ended at the segment ceiling) — same seam a
                # command uses, so _finish_reply stays the single sender
                self._kb = None
                reply = self._pipeline(cid, text, session_key=skey,
                                       thread_id=tid,
                                       stream=not self._reply_is_spoken("text"))
                kb = self._kb
                self._kb = None
        except Exception as e:  # noqa: BLE001 — one bad update must not kill the loop
            self.log.write("UPDATE_ERR", f"chat={redact_chat(cid)}",
                           f"err={type(e).__name__}")
            reply = self._t("err.internal")
            kb = None
        if reply:
            # car G (owner ask #7): the staged one-shot release notice rides
            # the next NON-command reply — a command already answers itself
            # (/version shows the update), so gluing a note onto /help would
            # be noise. Mark-first inside _take_release_note.
            if not text.startswith("/"):
                note = self._take_release_note()
                if note:
                    reply = f"{reply}\n\n{note}"
            self._finish_reply(cid, reply, thread_id=tid, reply_markup=kb)
            if not text.startswith("/"):
                # Car AD-1: the origin has its answer — now the OTHER phones of
                # the same bridge get ONE text copy. A command belongs to the
                # phone that pressed it (never mirrored), and media stays at
                # the origin (voice/document turns never reach this branch).
                self._mirror_turn(f"{cid}:{tid}" if tid is not None else cid,
                                  "telegram", text, reply)
        else:
            self._tw = None          # nothing to deliver — drop any preview
        self._drain_photos(cid, tid)      # text first, photos after (car 4c)
        self._drain_files(cid, tid)       # then queued files (file car)

    def _handle_voice(self, chat_id: int, med: dict,
                      tid: int | None) -> None:
        """Voice/audio/VIDEO note -> getFile -> download -> STT -> the SAME
        text path as a typed message (car 4c; C2 B-2 added video notes).

        Fail-soft by contract: every failure replies with an honest locale
        line (voice.stt.*) and NEVER raises into the poll loop. Logs carry
        chat/ms/lang/chars only — never transcript content, never a URL
        (download/getFile URLs embed the token; TgError already sanitizes)."""
        try:
            dur = med.get("duration")
            if (isinstance(dur, (int, float)) and not isinstance(dur, bool)
                    and dur > VOICE_MAX_SECONDS):
                self._send(chat_id,
                           self._t("voice.stt.tooLong", n=int(dur)),
                           thread_id=tid)
                return
            file_id = med.get("file_id")
            if not isinstance(file_id, str) or not file_id:
                raise TgError("missing file_id")
            meta = self.tg.get_file(file_id)
            # Size for the pre-download cap: getFile reports `file_size`,
            # but a video note's update blob carries `byte_size` instead
            # (Bot API field name differs by media type) — walk both sources
            # so the cap cannot be bypassed by the field rename, and skip the
            # check when NEITHER reports a size (never a false reject).
            size = None
            for src in (meta, med):
                if not isinstance(src, dict):
                    continue
                for key in ("file_size", "byte_size"):
                    val = src.get(key)
                    if isinstance(val, int) and not isinstance(val, bool):
                        size = val
                        break
                if size is not None:
                    break
            if (isinstance(size, int) and not isinstance(size, bool)
                    and size > VOICE_MAX_BYTES):
                # Oversize BEFORE downloading: honest failure, no wasted pull.
                reason = "file too large (5MB limit)"
                self.log.write("STT_FAIL", f"chat={redact_chat(chat_id)}",
                               f"err={reason}")
                self._send(chat_id,
                           self._t("voice.stt.failed", reason=reason),
                           thread_id=tid)
                return
            file_path = meta.get("file_path") if isinstance(meta, dict) else None
            if not isinstance(file_path, str) or not file_path:
                raise TgError("missing file_path")
            t0 = self._now()
            data = self.tg.download_file(file_path)
            from . import stt        # delayed: media module is optional (4c-A)
            res = stt.transcribe(data)
        except Exception as e:  # noqa: BLE001 — one bad note must not kill the loop
            reason = _scrub_paths(str(e)).strip()[:120] or type(e).__name__
            self.log.write("STT_FAIL", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}:{reason[:80]}")
            self._send(chat_id,
                       self._t("voice.stt.failed", reason=reason),
                       thread_id=tid)
            return
        out = res.get("text") if isinstance(res, dict) else ""
        reply = str(out or "").strip()
        if not reply:
            self.log.write("STT_FAIL", f"chat={redact_chat(chat_id)}",
                           "err=empty transcript")
            self._send(chat_id, self._t("voice.stt.empty"), thread_id=tid)
            return
        lang = str((res.get("language") if isinstance(res, dict) else "") or "?")
        self.log.write("STT_OK", f"chat={redact_chat(chat_id)}",
                       f"ms={int(max(0.0, self._now() - t0) * 1000)}",
                       f"lang={lang[:16]}", f"chars={len(reply)}")
        # From here: the EXACT typed-text path (command, session key rule,
        # single _send) — voice is only another input method.
        try:
            if reply.startswith("/"):
                out_text = self._command(chat_id, reply)
            else:
                skey = f"{chat_id}:{tid}" if tid is not None else chat_id
                out_text = self._pipeline(chat_id, reply, session_key=skey,
                                          thread_id=tid,
                                          stream=not self._reply_is_spoken("voice"))
        except Exception as e:  # noqa: BLE001 — one bad turn must not kill the loop
            self.log.write("UPDATE_ERR", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            out_text = self._t("err.internal")
        if out_text:
            self._finish_reply(chat_id, out_text, thread_id=tid,
                               input_kind="voice")
        else:
            self._tw = None          # nothing to deliver — drop any preview
        self._drain_photos(chat_id, tid)
        self._drain_files(chat_id, tid)

    def _handle_document(self, chat_id: int, med: dict,
                         tid: int | None) -> None:
        """A received document -> getFile -> size cap -> download -> save
        into <state>/inbox/ -> a short note through the SAME text path as a
        typed message (file transfer car, 0.5.90).

        Fail-soft by contract: every failure replies with an honest locale
        line (file.inbound.*) and NEVER raises into the poll loop. Logs
        carry chat/name/bytes only — never content, never a URL (getFile
        and download URLs embed the token; TgError already sanitizes)."""
        try:
            file_id = med.get("file_id")
            if not isinstance(file_id, str) or not file_id:
                raise TgError("missing file_id")
            meta = self.tg.get_file(file_id)
            # Same dual-source size walk as _handle_voice: getFile reports
            # `file_size`, an update blob may carry `byte_size` — walk both
            # so the cap cannot be bypassed by a field rename; skip the
            # check when NEITHER reports a size (never a false reject).
            size = None
            for src in (meta, med):
                if not isinstance(src, dict):
                    continue
                for key in ("file_size", "byte_size"):
                    val = src.get(key)
                    if isinstance(val, int) and not isinstance(val, bool):
                        size = val
                        break
                if size is not None:
                    break
            if (isinstance(size, int) and not isinstance(size, bool)
                    and size > INBOX_MAX_BYTES):
                # Oversize BEFORE downloading: honest failure, no wasted pull.
                reason = "file too large (5MB limit)"
                self.log.write("FILE_FAIL", f"chat={redact_chat(chat_id)}",
                               f"err={reason}")
                self._send(chat_id,
                           self._t("file.inbound.failed", reason=reason),
                           thread_id=tid)
                return
            file_path = meta.get("file_path") if isinstance(meta, dict) else None
            if not isinstance(file_path, str) or not file_path:
                raise TgError("missing file_path")
            data = self.tg.download_file(file_path)
            raw_name = med.get("file_name")
            if not isinstance(raw_name, str) or not raw_name.strip():
                raw_name = file_path.rsplit("/", 1)[-1]
            if str(raw_name).lower().endswith(".aidog"):
                # Car F4 (2026-12-10): an ENVELOPE, not a file to read. It is
                # opened here and delivered into the sender's thread; it is
                # never saved into the inbox and never handed to the model as
                # text (the payload is ciphertext, and a courier letter is
                # data, not a file to grep).
                self._handle_envelope_document(chat_id, data, tid)
                return
            saved = self._save_inbox(raw_name, data)
        except Exception as e:  # noqa: BLE001 — one bad document must not kill the loop
            reason = _scrub_paths(str(e)).strip()[:120] or type(e).__name__
            self.log.write("FILE_FAIL", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}:{reason[:80]}")
            self._send(chat_id,
                       self._t("file.inbound.failed", reason=reason),
                       thread_id=tid)
            return
        name = saved.name
        self.log.write("FILE_OK", f"chat={redact_chat(chat_id)}",
                       f"name={name}", f"bytes={len(data)}")
        # From here: the EXACT typed-text path (session key rule, single
        # reply) — the note tells the model what arrived and where it sits,
        # so it can read the file with read_file and answer about it.
        note = self._t("file.inbound.received", name=name,
                       size=len(data), path=str(saved))
        try:
            skey = f"{chat_id}:{tid}" if tid is not None else chat_id
            out_text = self._pipeline(chat_id, note, session_key=skey,
                                      thread_id=tid, stream=True)
        except Exception as e:  # noqa: BLE001 — one bad turn must not kill the loop
            self.log.write("UPDATE_ERR", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            out_text = self._t("err.internal")
        if out_text:
            self._finish_reply(chat_id, out_text, thread_id=tid)
        else:
            self._tw = None          # nothing to deliver — drop any preview
        self._drain_photos(chat_id, tid)
        self._drain_files(chat_id, tid)

    def _handle_envelope_document(self, chat_id: int, data: bytes,
                                  tid: int | None) -> None:
        """One forwarded `.aidog` envelope -> its peer's thread (car F4).

        Fail-soft by contract: every outcome is one honest line and nothing
        raises into the poll loop. The refusal is the module's own WORD wrapped
        in a sentence — never a decrypted fragment, never a key, never the
        sender's text back into the chat (the thread row is the record)."""
        from . import courier as couriermod
        from . import federation as fedmod
        block = fedmod.settings_block(self._settings_doc())
        gate = couriermod.telegram_allowed(block)
        if gate:
            self.log.write("COURIER_IN", f"chat={redact_chat(chat_id)}",
                           f"ok=0 word={gate}",
                           f"bytes={len(data) if data else 0}")
            self._send(chat_id,
                       self._t("courier.inbound.leg",
                               leg=couriermod.courier_leg(block)),
                       thread_id=tid)
            return
        try:
            result = couriermod.open_raw(block, data)
        except Exception as e:  # noqa: BLE001 — one bad file, one line
            self.log.write("COURIER_IN", f"chat={redact_chat(chat_id)}",
                           "ok=0 word=error", f"err={type(e).__name__}")
            self._send(chat_id,
                       self._t("courier.inbound.err",
                               reason=self._courier_word("shape")),
                       thread_id=tid)
            return
        self.log.write("COURIER_IN", f"chat={redact_chat(chat_id)}",
                       f"ok={int(bool(result.get('ok')))}",
                       f"word={result.get('reason') or 'ok'}",
                       f"bytes={len(data) if data else 0}")
        if not result.get("ok"):
            self._send(chat_id,
                       self._t("courier.inbound.err",
                               reason=self._courier_word(result.get("reason"))),
                       thread_id=tid)
            return
        addr = str(result.get("addr") or "")
        self._send(chat_id,
                   self._t("courier.inbound.ok",
                           name=str(result.get("name") or "-"),
                           addr=addr[len(fedmod.ADDRESS_PREFIX):][:8],
                           chars=len(str(result.get("text") or ""))),
                   thread_id=tid)

    def _save_inbox(self, raw_name: str, data: bytes) -> Path:
        """Persist a received file under <state>/inbox/ (file car) — the
        shared filebox helper owns the name sanitizing and collision rule;
        any OSError surfaces to the caller as one honest locale line."""
        from . import filebox  # local import: keeps the module graph acyclic
        return filebox.save_inbox(self.state, raw_name, data)

    def _drain_photos(self, chat_id: int, tid: int | None) -> None:
        """Send images generated during this turn (car 4c): text reply
        FIRST, photos after; a photo failure only logs — it can never touch
        the delivered text. dry-run previews without transmitting.

        imagegen is optional (car 4c-A): an import failure is a silent no-op,
        so a partially-landed tree never breaks the loop."""
        try:
            from . import imagegen
        except Exception:  # noqa: BLE001 — media module absent = no-op
            return
        try:
            items = imagegen.drain_outbox()
        except Exception as e:  # noqa: BLE001 — drain must never bubble up
            self.log.write("PHOTO_DRAIN_FAIL", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            return
        if not items:
            return
        for item in items:
            try:
                path, prompt = item[0], str(item[1])
                name = Path(path).name
            except Exception:  # noqa: BLE001 — malformed entry: skip, keep going
                continue
            if self.dry_run:
                self.log.write("DRYRUN_SEND_PHOTO", f"chat={redact_chat(chat_id)}",
                               f"name={name}")
                continue
            try:
                self.tg.send_photo(chat_id, Path(path), caption=prompt[:1000],
                                   thread_id=tid)
                self.log.write("SEND_PHOTO_OK", f"chat={redact_chat(chat_id)}",
                               f"name={name}")
            except Exception as e:  # noqa: BLE001 — photo failure never harms text
                self.log.write("SEND_PHOTO_FAIL", f"chat={redact_chat(chat_id)}",
                               f"name={name}",
                               f"err={type(e).__name__}:"
                               f"{_scrub_paths(str(e))[:80]}")

    def _drain_files(self, chat_id: int, tid: int | None) -> None:
        """Send files staged by the send_file tool during this turn (file
        transfer car, 0.5.90): text reply FIRST, files after; a file
        failure only logs — it can never touch the delivered text. dry-run
        stages but previews instead of transmitting (same contract as
        _drain_photos)."""
        try:
            from . import filebox
        except Exception:  # noqa: BLE001 — module absent = no-op
            return
        try:
            items = filebox.drain_outbox()
        except Exception as e:  # noqa: BLE001 — drain must never bubble up
            self.log.write("FILE_DRAIN_FAIL", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            return
        if not items:
            return
        for item in items:
            try:
                path, name = Path(item[0]), str(item[1])
            except Exception:  # noqa: BLE001 — malformed entry: skip, keep going
                continue
            if self.dry_run:
                self.log.write("DRYRUN_SEND_FILE",
                               f"chat={redact_chat(chat_id)}", f"name={name}")
                continue
            try:
                self.tg.send_document(chat_id, path, filename=name,
                                      thread_id=tid)
                self.log.write("SEND_FILE_OK", f"chat={redact_chat(chat_id)}",
                               f"name={name}")
            except Exception as e:  # noqa: BLE001 — file failure never harms text
                self.log.write("FILE_DRAIN_FAIL",
                               f"chat={redact_chat(chat_id)}", f"name={name}",
                               f"err={type(e).__name__}:"
                               f"{_scrub_paths(str(e))[:80]}")

    def _send(self, chat_id: int, text: str,
              thread_id: int | None = None,
              reply_markup: dict | None = None,
              receipt: list | None = None) -> bool:
        """The single Telegram outbound point (dry-run stops here; channel
        replies go through _channel_send with the same dry-run contract).
        `thread_id` threads the reply back into its forum topic (None =
        plain chat reply, unchanged payload).
        `reply_markup` (0.5.122) attaches the inline menu — None omits the
        field, so every pre-menu send stays byte-identical.
        `receipt` (car V-4), when a caller passes a list, collects the far
        side's own evidence: the `message_id` Telegram assigned. Away mode
        needs it to edit its own message when a button is pressed; every
        pre-V-4 caller passes nothing and is byte-identical.

        C3 L1: the mask happens HERE, on the outbound side, so no secret
        shape can leave through Telegram even if it was read from disk.
        The count is logged (a number, never a value)."""
        text, masked = self._mask_outbound(text)
        if masked:
            self.log.write("OUTBOUND_MASK", f"hits={masked}")
        if self.dry_run:
            preview = _scrub_paths(text)[:120]
            self.log.write("DRYRUN_SEND", f"chat={redact_chat(chat_id)}",
                           f"chars={len(text)}")
            print(f"[dry-run] would send chat={redact_chat(chat_id)} "
                  f"chars={len(text)} preview={preview!r}")
            return False
        try:
            doc = self.tg.send_message(chat_id, text, thread_id=thread_id,
                                       reply_markup=reply_markup)
            self.log.write("SEND_OK", f"chat={redact_chat(chat_id)}",
                           f"chars={len(text)}")
            if isinstance(receipt, list) and isinstance(doc, dict):
                res = doc.get("result") if isinstance(doc.get("result"), dict) else {}
                mid = res.get("message_id")
                if isinstance(mid, int) and not isinstance(mid, bool):
                    receipt.append(mid)
            return True
        except TgError as e:
            self.log.write("SEND_FAIL", f"chat={redact_chat(chat_id)}",
                           f"err={str(e)[:120]}")
            return False

    # ------------------------------------------- car V-4: away mode --------
    def _away_cfg(self) -> dict:
        """The `away` settings block over the LIVE document (module grammar)."""
        from . import away as away_mod
        doc = self._settings_doc()
        raw = doc.get("away") if isinstance(doc, dict) else None
        return away_mod.settings_block(raw)[0]

    def _narrate_host(self, text: object) -> None:
        """Speak an owner alert through this computer's own speakers.

        Only when `computer_use.narrate_alerts` is enabled; bounded text,
        non-blocking daemon thread, honest one-line log on failure. Never
        runs in dry_run mode.
        """
        body = " ".join(str(text or "").split())[:240]
        if not body:
            return
        try:
            from . import computer_use as cu
            cfg, _err = cu.settings_block(
                self._settings_doc().get("computer_use"))
            if not cfg.get("narrate_alerts"):
                return
        except Exception:  # noqa: BLE001 — a settings read never breaks a send
            return
        if self.dry_run:
            self.log.write("DRYRUN_NARRATE", f"chars={len(body)}")
            return
        import threading

        def _run() -> None:
            try:
                from . import desktop_input as di
                di.speak(body)
                self.log.write("COMPUTER_NARRATE", "ok=1")
            except Exception as e:  # noqa: BLE001
                self.log.write("COMPUTER_NARRATE", "ok=0",
                               f"err={type(e).__name__}:{str(e)[:80]}")

        threading.Thread(target=_run, daemon=True).start()

    def _away_text(self, event: dict, plans: list[dict]) -> str:
        """One event -> the words the phone shows (packs, never raw paths).

        `needs` leads with the decision (that is what the buttons are for),
        `done` leads with the fact that the turn finished. The answer itself
        is quoted up to `DONE_CHARS`, and an answer that did not fit says so
        instead of ending mid-sentence with no explanation."""
        from . import away as away_mod
        body = str(event.get("text") or "").strip()
        try:
            total = int(event.get("chars") or 0)
        except (TypeError, ValueError):
            total = len(body)
        lines: list[str] = []
        if plans:
            lines.append(self._t("away.needs.head",
                                 "Waiting for your decision: {n}",
                                 n=len(plans)))
            for i, plan in enumerate(plans, 1):
                title = str(plan.get("title") or "").strip()
                if title:
                    lines.append(self._t("away.needs.line", "{n}. {title}",
                                         n=i, title=title))
                else:
                    lines.append(self._t("away.needs.plain",
                                         "{n}. a change with no title", n=i))
            if body:
                lines.append("")
                lines.append(body[:away_mod.DONE_CHARS])
        else:
            head = (self._t("away.done.failed",
                            "That run stopped with an error while you were "
                            "away.")
                    if event.get("stop") == "model_error"
                    else self._t("away.done.head",
                                 "Finished while you were away"))
            lines.append(head)
            if body:
                lines.append("")
                lines.append(body[:away_mod.DONE_CHARS])
        if total > away_mod.DONE_CHARS:
            lines.append(self._t("away.done.more",
                                 "…the rest is in the console."))
        return "\n".join(lines)

    def _away_keyboard(self, plans: list[dict]) -> dict | None:
        """One row per waiting plan: [approve][reject]. A numbered label is
        only added when there is more than one plan (a single decision needs
        no index to disambiguate)."""
        from . import away as away_mod
        rows: list[list[dict]] = []
        many = len(plans) > 1
        approve = self._t("away.btn.approve", "Approve")
        reject = self._t("away.btn.reject", "Reject")
        for i, plan in enumerate(plans, 1):
            kind = plan.get("kind")
            pid = plan.get("id")
            if kind not in away_mod.KINDS or not isinstance(pid, str):
                continue
            suffix = f" {i}" if many else ""
            rows.append([
                {"text": approve + suffix,
                 "callback_data": away_mod.press_data(kind, pid, "a")},
                {"text": reject + suffix,
                 "callback_data": away_mod.press_data(kind, pid, "r")},
            ])
        return {"inline_keyboard": rows} if rows else None

    def _maybe_aipay(self) -> None:
        """AI wallet: run one bounded auto top-up pass when the owner enabled
        it and five minutes have passed. Disabled by default; tick never
        raises and never writes a secret into the log or state file. Only a
        change of outcome is logged (action + sanitized reason)."""
        try:
            from . import aipay as aipay_mod
            cfg = self._settings_doc()
            raw = cfg.get("aipay") if isinstance(cfg, dict) else None
            block, err = aipay_mod.settings_block(raw)
            if err or not block.get("enabled") or not block["auto_topup"].get("enabled"):
                return
            nowt = self._now()
            if nowt - self._aipay_check < aipay_mod.CHECK_INTERVAL_SEC:
                return
            self._aipay_check = nowt
            res = aipay_mod.tick(cfg, state_dir=self.state, now=nowt)
            act = str(res.get("action") or "unknown")[:32]
            reason = str(res.get("reason") or "")[:48]
            if self._aipay_note != (act, reason):
                self._aipay_note = (act, reason)
                self.log.write("AIPAY", f"action={act}", f"reason={reason}")
        except Exception as e:  # noqa: BLE001 -- wallet leg never kills the loop
            note = ("error", type(e).__name__)
            if self._aipay_note != note:
                self._aipay_note = note
                self.log.write("AIPAY_ERR", f"err={type(e).__name__}")

    def _maybe_away(self) -> None:
        """Car V-4: drain the console's away spool into the owner's phone.

        One event = one turn. The console wrote it because no client was
        present; this leg re-checks the audience (the owner may be back by
        now), applies the pure policy, and speaks through the same `_send`
        as every other Telegram leg. A decision row in the out file is the
        dedupe: a restart, a second tick or a re-drained event can never
        send the same turn twice."""
        from . import away as away_mod
        nowt = self._now()
        if nowt - self._away_check < AWAY_CHECK_SEC:
            return
        self._away_check = nowt
        if not self._away_cfg().get("enabled"):
            return
        try:
            events = away_mod.load_events()
        except Exception as e:  # noqa: BLE001 — a spool read never kills the loop
            self.log.write("AWAY_ERR", "phase=read", f"err={type(e).__name__}")
            return
        if not events:
            return
        out_doc = away_mod.load_out()
        try:
            audience_now = away_mod.audience(away_mod.load_presence(), nowt)
        except Exception:  # noqa: BLE001 — unknown presence reads as away
            audience_now = "away"
        for event in events:
            key = str(event.get("key") or "")
            try:
                at = float(event.get("at") or 0)
            except (TypeError, ValueError):
                at = 0.0
            facts = {"enabled": True, "key": key,
                     "already": away_mod.already(out_doc, key),
                     "audience": audience_now,
                     "stop": event.get("stop"),
                     "text_chars": event.get("chars"),
                     "plans": event.get("plans") or [],
                     "sent_hour": away_mod.sent_last_hour(out_doc, nowt),
                     "cap": away_mod.PUSH_CAP_HOUR,
                     "age_s": nowt - at}
            verdict = away_mod.decide(facts)
            if not verdict.get("push"):
                if verdict.get("reason") == "duplicate":
                    continue                  # already delivered: silent
                self.log.write("AWAY_SKIP", f"key={key[:16]}",
                               f"reason={verdict.get('reason')}")
                away_mod.mark_row(key, {"at": at, "status": "skipped",
                                        "reason": verdict.get("reason")})
                out_doc = away_mod.load_out()
                continue
            plans = verdict.get("plans") or []
            target = self._wd_chat_target()
            row = {"at": at, "status": "skipped", "reason": "no_target"}
            if isinstance(target, int):
                got: list[int] = []
                away_body = self._away_text(event, plans)
                sent = self._send(target, away_body,
                                  reply_markup=self._away_keyboard(plans),
                                  receipt=got)
                if sent:
                    self._narrate_host(away_body)
                if sent and got:
                    row = {"at": at, "status": "sent", "kind": verdict["kind"],
                           "chat": target, "message_id": got[0],
                           "plans": plans, "decisions": {}}
                elif sent:
                    # Dry-run or a platform answer without an id: the turn
                    # was spoken, so it is not spoken again — buttons just
                    # cannot be pressed (there is no message to attach to).
                    row = {"at": at, "status": "sent", "kind": verdict["kind"],
                           "chat": target, "message_id": None,
                           "plans": plans, "decisions": {}}
                else:
                    row = {"at": at, "status": "skipped", "reason": "send"}
                    if self.dry_run:
                        row["reason"] = "dry_run"
            self.log.write("AWAY_PUSH", f"key={key[:16]}",
                           f"kind={verdict['kind']}", f"plans={len(plans)}",
                           f"result={row['status']}")
            away_mod.mark_row(key, row)
            out_doc = away_mod.load_out()

    def _handle_away_callback(self, cq_id: str, cid: int, mid: int,
                              msg: dict, data: str) -> None:
        """One APPROVE/REJECT press on an away message -> the console's own
        approval route, then the message says what happened.

        The press is allowed only when the out file holds a row for THIS
        chat and THIS message: a callback that carries a plan id from
        somewhere else has no row and is refused as stale. The approval
        itself is never performed here — it is the same Bearer `POST` the
        console's card makes, so both surfaces obey one validator."""
        from . import away as away_mod
        parsed = away_mod.parse_press(data)
        nowt = self._now()
        out_doc = away_mod.load_out()
        row = away_mod.find_row(out_doc, cid, mid, now=nowt) if parsed else None
        if parsed is None or row is None:
            self.log.write("AWAY_PRESS", f"chat={redact_chat(cid)}",
                           "result=unknown_row")
            self._answer(cq_id, self._t("away.apply.norow",
                                        "This button belongs to a message this "
                                        "service no longer tracks."))
            return
        kind, plan_id, action = parsed
        base, token = "", ""
        try:
            from . import ckxbackup
            base = ckxbackup.console_base()
            token = (os.environ.get("WEB_TOKEN", "").strip()
                     or envslots.slot_value("WEB_TOKEN").strip())
        except Exception as e:  # noqa: BLE001 — a missing port/token is unreachable
            self.log.write("AWAY_PRESS", f"chat={redact_chat(cid)}",
                           f"result=no_console err={type(e).__name__}")
            base, token = "", ""
        result = away_mod.apply_press(parsed, base=base, token=token)
        reason = str(result.get("reason") or "error")
        if reason == "ok":
            key = "away.apply.approved" if action == "a" else "away.apply.rejected"
            fallback = ("Approved — the console applied it." if action == "a"
                        else "Rejected — nothing was applied.")
            answer = self._t(key, fallback)
        else:
            fallbacks = {
                "stale": "That one was already decided.",
                "unknown": "No such request any more.",
                "denied": "The console refused this window's key — open the "
                          "console and try there.",
                "invalid": "The console refused this request — see the console "
                           "for the reason.",
                "unreachable": "Could not reach the console — is it running?",
            }
            answer = self._t("away.apply." + reason,
                             fallbacks.get(reason, "The console could not "
                                                   "finish this — try there."))
        self._answer(cq_id, answer)
        self.log.write("AWAY_PRESS", f"chat={redact_chat(cid)}",
                       f"result={reason}", f"kind={kind}")
        # Record the decision on the row (one dict per plan, so three plans
        # on one message stay three independent decisions).
        try:
            decisions = row.get("decisions")
            decisions = decisions if isinstance(decisions, dict) else {}
            decisions[plan_id] = {"action": action, "result": reason,
                                  "at": nowt}
            away_mod.patch_row(row.get("key", ""), {"decisions": decisions})
        except Exception as e:  # noqa: BLE001 — bookkeeping only
            self.log.write("AWAY_ERR", "phase=press", f"err={type(e).__name__}")
        # Repaint the message: the outcome line plus whatever decisions are
        # still open (a decided plan loses its two buttons).
        try:
            plans = row.get("plans") if isinstance(row.get("plans"), list) else []
            decided = decisions if isinstance(decisions, dict) else {}
            open_plans = [p for p in plans
                          if isinstance(p, dict)
                          and str(p.get("id")) not in decided]
            titles = {str(p.get("id")): str(p.get("title") or "").strip()
                      for p in plans if isinstance(p, dict)}
            label = titles.get(plan_id) or plan_id
            # The original body is not re-read here (it belongs to the console's
            # event): the message gains ONE honest outcome line plus whatever
            # decisions are still open — never a rewritten history.
            mark = "\u2713" if reason == "ok" and action == "a" else (
                "\u2715" if reason == "ok" else "!")
            line = f"{mark} {label}: {answer}"
            base = str(msg.get("text") or "").strip()
            has_prose = bool(base) and not base.startswith(mark)
            edit_text = (base + "\n\n" + line) if has_prose else line
            edit_markup = self._away_keyboard(open_plans)
            if has_prose and open_plans:
                again = self._away_keyboard(open_plans)
                extra = [[{"text": "\u21bb " + label,
                           "callback_data": away_mod.press_data(kind, plan_id, action)}]]
                if isinstance(again, dict) and isinstance(again.get("inline_keyboard"), list):
                    edit_markup = {"inline_keyboard": again["inline_keyboard"] + extra}
            if self.dry_run:
                self.log.write("DRYRUN_SEND", "phase=away_edit")
            else:
                self.tg.edit_message(cid, mid, edit_text,
                                     reply_markup=edit_markup)
        except TgError as e:
            self.log.write("AWAY_ERR", "phase=edit", f"err={str(e)[:80]}")
        except Exception as e:  # noqa: BLE001 — a repaint never breaks the press
            self.log.write("AWAY_ERR", "phase=edit", f"err={type(e).__name__}")

    def _conversation_cfg(self) -> tuple[dict, str]:
        """The reply matrix (`mycore.conversation`) over the LIVE settings
        document. Absent or malformed block answers the shipped defaults
        (design M12: text on Telegram, except a voice note in kind), with
        the parse error returned so a caller can note it — speech never
        breaks because of a hand-edited settings file."""
        from . import conversation
        return conversation.safe_config(self._settings_block().get("conversation"))

    def _reply_is_spoken(self, input_kind: str) -> bool:
        """True when the matrix says this turn is spoken — the streaming
        preview is then suppressed, because a typewriter already emitted the
        text and the owner would receive both. Length is decided later (in
        `_finish_reply`, with the real char count): a long answer flips to
        text there and is delivered as one ordinary message."""
        from . import conversation
        cfg, _err = self._conversation_cfg()
        return conversation.reply_modality(cfg, "tg", _matrix_kind(input_kind),
                                          chars=0) != "text"

    def _finish_reply(self, chat_id: int, text: str,
                      thread_id: int | None = None,
                      reply_markup: dict | None = None,
                      input_kind: str = "text") -> bool:
        """Deliver a pipeline reply (backlog, owner 2026-11-02; recovery
        added owner 2026-11-05). When THIS turn streamed, the live preview
        owns delivery: one final edit carries the complete text (the
        release note is already appended by the caller); if that edit
        fails — dead preview or transient error — the complete text goes
        out as ONE new message, so a reply is never left silently
        truncated. Everything else takes the ordinary single send —
        byte-identical to the pre-backlog path.

        0.5.122: `reply_markup` (the inline menu) belongs to the FINAL
        message. A streamed preview cannot carry a keyboard (the typewriter
        owns it), so the markup is delivered as a follow-up ONLY when one was
        asked for: the command path that builds a menu returns its text in
        one shot and takes the plain-send branch below.

        Car M-B: `input_kind` ("text" | "voice") feeds the reply matrix
        (conversation.reply_modality) — "voice" speaks the answer, "both"
        sends the text and then speaks it. The default keeps every pre-M-B
        caller byte-identical (shipped matrix: TG typed = text)."""
        tw = self._tw
        self._tw = None
        if tw is not None and tw.started:
            tw.finalize(text)
            if reply_markup is not None:
                # the typewriter owns this message; a menu is only ever built
                # by a command, and a command never streams — log the miss
                # instead of sending a stray second message.
                self.log.write("MENU_SKIP", event="streamed")
            return True
        from . import conversation
        cfg, _err = self._conversation_cfg()
        # The ONE decision (design §2.2). A long answer never becomes audio:
        # reply_modality yields text above max_voice_chars, and the skip is
        # logged below so a "why is this silent" question has an answer.
        modality = conversation.reply_modality(cfg, "tg",
                                              _matrix_kind(input_kind),
                                              chars=len(text))
        if modality == "text":
            if input_kind == "voice" and len(text) > int(
                    cfg.get("max_voice_chars") or 0):
                self.log.write("VOICE_SKIP", "channel=tg", "reason=long",
                               f"chars={len(text)}")
            return self._send(chat_id, text, thread_id=thread_id,
                              reply_markup=reply_markup)
        if modality == "both":
            ok = self._send(chat_id, text, thread_id=thread_id,
                            reply_markup=reply_markup)
            self._send_voice(chat_id, text, thread_id=thread_id)
            return ok
        # "voice": speak it. _send_voice falls back to text on any failure,
        # so the owner always receives exactly one reply.
        return self._send_voice(chat_id, text, thread_id=thread_id)

    def _send_voice(self, chat_id: int, text: str,
                    thread_id: int | None = None) -> bool:
        """Speak `text` as a Telegram voice note (car M-B).

        Mask -> resolve the cast -> synthesise (mycore.tts) -> upload
        (tg.send_voice) -> one log line. Returns True when a voice note was
        delivered; ANY failure sends the text instead — exactly once, never a
        silent no-op and never a second message — and logs
        `VOICE_FALLBACK reason=rate|absent|timeout|engine`.

        The spoken text is the same string the text reply would carry, so the
        mask happens before synthesis: a secret can never be spoken either.
        """
        text, masked = self._mask_outbound(text)
        if masked:
            self.log.write("OUTBOUND_MASK", f"hits={masked}")
        if self.dry_run:
            self.log.write("DRYRUN_SEND_VOICE", f"chat={redact_chat(chat_id)}",
                           f"chars={len(text)}")
            print(f"[dry-run] would send voice chat={redact_chat(chat_id)} "
                  f"chars={len(text)}")
            return False
        try:
            from . import conversation, tts, voicecast
            conv, _err = self._conversation_cfg()
            lang = conversation.reply_lang(conv, self.lang)
            spec = conversation.voice_spec(conv, lang,
                                          available=voicecast.available())
            if not tts.rate_ok():
                self.log.write("VOICE_FALLBACK", f"chat={redact_chat(chat_id)}",
                               "reason=rate", f"chars={len(text)}")
                self._send(chat_id, text, thread_id=thread_id)
                return False
            audio = tts.synth_edge(text, lang, spec)
            seconds = tts.mp3_seconds(audio)
            self.tg.send_voice(
                chat_id, audio, thread_id=thread_id,
                duration=int(round(seconds)) if seconds else None)
            self.log.write("VOICE_OK", f"chat={redact_chat(chat_id)}",
                           f"cast={spec.get('cast', '?')}",
                           f"tone={spec.get('tone', '?')}",
                           f"chars={len(text)}", f"bytes={len(audio)}")
            return True
        except Exception as e:  # noqa: BLE001 — text is the guaranteed delivery
            low = str(e).lower()
            reason = ("timeout" if "timed out" in low
                      else "absent" if "unavailable" in low
                      or "no such file" in low
                      else "engine")
            self.log.write("VOICE_FALLBACK", f"chat={redact_chat(chat_id)}",
                           f"reason={reason}", f"err={type(e).__name__}",
                           f"detail={_scrub_paths(str(e))[:80]}",
                           f"chars={len(text)}")
            self._send(chat_id, text, thread_id=thread_id)
            return False

    # ---------------------------------------------------------- commands ----
    def _settings_doc(self) -> dict:
        """The raw web/settings.json document. {} on any read/parse failure
        (callers fail closed on absence, never crash — same contract the
        mycore block reader has always had)."""
        try:
            doc = json.loads(pp.settings_path(self.repo).read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return doc if isinstance(doc, dict) else {}

    def _settings_block(self) -> dict:
        mc = self._settings_doc().get("mycore")
        return mc if isinstance(mc, dict) else {}

    # ---------------------------------- usage counter (car N-B, design 2.3) --
    def _usage(self, action: str) -> None:
        """Record ONE action id. Never raises, never delays the caller.

        The four call sites (command dispatcher, callback dispatcher, tool
        executor, skill router) each pass an already-closed-vocabulary id;
        this only owns the state-dir seam and the "never break the action it
        counts" promise. `mycore.menu.record` owns the switch, the bounds and
        the log lines, so an off switch is zero writes and a bad value is one
        `USAGE_ERR` — either way the command/tool/turn proceeds untouched.
        """
        if not action:
            return
        try:
            menuusage.record(action, state_dir=self.state, now=self._now(),
                             log=self.log.write, repo=self.repo)
        except Exception:  # noqa: BLE001 — a counter never breaks a command
            try:
                self.log.write("USAGE_ERR", "err=hook")
            except Exception:  # noqa: BLE001
                pass

    def _write_settings_partition(self, key: str, block: dict) -> None:
        """Merge ONE `mycore.<key>` partition into the stored settings file
        atomically (the chat-side twin of the console's validated save).

        The caller has already parsed the block through the owning module's
        grammar, so this only owns the write: read the RAW document (never
        load_settings()'s filtered view — an unknown hand-written key must
        survive), merge, replace via a sibling temp file, and let OSError
        propagate to the caller (which reports an honest save failure)."""
        path = pp.settings_path(self.repo)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        mc = doc.get("mycore")
        if not isinstance(mc, dict):
            mc = {}
            doc["mycore"] = mc
        mc[key] = block
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)

    def _write_settings_top(self, key: str, block: dict) -> None:
        """Merge ONE top-level settings block (e.g. computer_use) atomically."""
        path = pp.settings_path(self.repo)
        try:
            doc = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        doc[key] = block
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
        tmp.write_text(json.dumps(doc, ensure_ascii=False, indent=2) + "\n",
                       encoding="utf-8")
        os.replace(tmp, path)

    # ------------------------------------------- voice page (car N-A/N-D) ---
    # The persona/tone choice lives in `mycore.conversation` (voicecast owns
    # its grammar); the console card (car P-A2), the inline Voice page and
    # `/voice` are three surfaces over ONE block and ONE strict partition
    # write (design N8/V5). Nothing here keeps a second copy.
    def _voice_write(self, chat_id: int | str, *, cast: str | None = None,
                     tone: str | None = None, via: str) -> tuple[bool, dict]:
        """Write the cast/tone choice through the ONE partition gate.

        Returns (ok, cfg). The whole block is rebuilt from the shipped shape
        (`parse_config`), so a strict write can never drop a field the console
        also owns, and a pair the grammar refuses (`cast` + `tone` that do not
        belong together) is never stored. Logs the two NAMES only — never a
        voice id, never a setting value (voicecast_design 2.7).
        """
        cur, _err = self._conversation_cfg()
        want = dict(cur)
        want["cast"] = cast if cast is not None else cur["cast"]
        want["tone"] = tone if tone is not None else cur["tone"]
        try:
            whole = conversation_mod.parse_config(want)
        except (conversation_mod.ConversationError,
                voicecast.VoicecastError) as e:
            self.log.write("VOICE_SET_ERR", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}", f"via={via}")
            return (False, cur)
        try:
            self._write_settings_partition("conversation", dict(whole))
        except OSError:
            self.log.write("VOICE_SET_ERR", f"chat={redact_chat(chat_id)}",
                           "err=write_failed", f"via={via}")
            return (False, cur)
        self.log.write("VOICE_SET", f"chat={redact_chat(chat_id)}",
                       f"cast={whole['cast']}", f"tone={whole['tone']}",
                       f"via={via}")
        return (True, dict(whole))

    def _budget(self) -> int | None:
        """Compaction budget: web/settings.json mycore.budget when present,
        else the cli default (same number the one-shot runner uses)."""
        raw = self._settings_block().get("budget")
        if isinstance(raw, bool):
            raw = None
        if isinstance(raw, int):
            return raw if raw > 0 else None
        if isinstance(raw, str) and raw.isascii() and raw.isdigit():
            return int(raw) if int(raw) > 0 else None
        return cli.DEFAULT_BUDGET_CHARS

    def _allowed_models(self) -> list[str]:
        """Configured /model picker list: web/settings.json mycore.models when
        present, else only the currently configured model id."""
        models = self._settings_block().get("models")
        if isinstance(models, list):
            # a blank/whitespace id can never be a button label (the keyboard
            # seam refuses empty text), so it is dropped here like any junk.
            out = [m.strip() for m in models
                   if isinstance(m, str) and m.strip()]
            if out:
                return out
        return [cli.resolve_model_config().model]

    # ------------------------------------- shared threads (car AD-1) ------
    def _bridge_cfg(self) -> dict:
        """The normalized `channels.bridges` block, cached under the settings
        file's own signature (a console save in another process changes its
        mtime and size; `_br_ready` tells "never read" apart from "absent").
        Every failure answers the empty set — no bridge, no mapping, no
        mirror: a settings problem can degrade the feature, never a turn."""
        try:
            st = pp.settings_path(self.repo).stat()
            sig: tuple | None = (st.st_mtime_ns, st.st_size)
        except OSError:
            sig = None
        if self._br_ready and sig == self._br_sig:
            return self._br_doc
        try:
            doc = self._settings_doc()
            block = doc.get("channels")
            out = bridges_mod.normalize(block if isinstance(block, dict) else {})
        except Exception:            # noqa: BLE001 — degrade to no bridge
            out = {"bridges": [], "problems": []}
        self._br_sig, self._br_doc, self._br_ready = sig, out, True
        return out

    def _bridge_stem(self, chat_id: int | str) -> str | None:
        """The SHARED transcript stem of this conversation key, or None when
        the key is not on a bridge (then every path below is byte-identical
        to the pre-bridge product)."""
        cfg = self._bridge_cfg()
        if not cfg["bridges"]:
            return None
        key = bridges_mod.member_key(chat_id)
        if key is None:
            return None
        bridge = bridges_mod.bridge_of(cfg["bridges"], key)
        return bridges_mod.shared_key(bridge) if bridge is not None else None

    def _session_path(self, chat_id: int | str) -> Path:
        # THE one seam every thread-derived fact goes through (transcript,
        # /model override, steering key, /sessions), so a bridge is mapped
        # here once and can never disagree with itself.
        stem = self._bridge_stem(chat_id)
        return self.sessions / f"{chat_id if stem is None else stem}.jsonl"

    def _override_path(self, chat_id: int | str) -> Path:
        # Same seam: a bridge shares ONE /model choice, like it shares the
        # transcript it applies to.
        stem = self._bridge_stem(chat_id)
        return self.sessions / f"{chat_id if stem is None else stem}{MODEL_EXT}"

    def _mirror_turn(self, origin: object, route: str, question: str,
                     reply: str) -> None:
        """Car AD-1: hand ONE text copy of this turn to every OTHER member of
        the origin's bridge. Called strictly AFTER the origin's own delivery;
        never retried, never raised, never able to change the turn's result —
        an unreachable phone costs one log line and nothing else."""
        try:
            cfg = self._bridge_cfg()
            if not cfg["bridges"]:
                return
            key = bridges_mod.member_key(origin)
            bridge = bridges_mod.bridge_of(cfg["bridges"], key) if key else None
            if bridge is None or bridge.get("mirror") != "turn":
                return
            qs, cut_q = bridges_mod.clip(question)
            as_, cut_a = bridges_mod.clip(reply)
            lines = [self._t("bridge.head", 'shared thread "{name}" · from {route}',
                             name=bridge["name"], route=route),
                     self._t("bridge.q", "Q: {text}", text=qs),
                     self._t("bridge.a", "A: {text}", text=as_)]
            if cut_q or cut_a:
                lines.append(self._t("bridge.clip", "[text clipped]"))
            text = "\n".join(lines)
            for member in bridges_mod.others(bridge, key):
                self._mirror_one(member, text, bridge["name"])
        except Exception as e:      # noqa: BLE001 — a mirror never breaks a turn
            self.log.write("BRIDGE_ERR", f"err={type(e).__name__}")

    def _mirror_one(self, member: str, text: str, name: str) -> None:
        """Deliver one mirror text over the member's OWN route: the Telegram
        sender for a `telegram:` member (the very _send the origin used), the
        adapter's send for any channel route. One outcome line each; the
        member id itself never enters the log (last-4 redaction only)."""
        parsed = bridges_mod.parse_member(member)
        if parsed is None:
            self.log.write("BRIDGE_SEND_FAIL", f"bridge={name}",
                           "reason=member")
            return
        route, target = parsed
        if self.dry_run:
            self.log.write("DRYRUN_MIRROR", f"bridge={name}", f"route={route}",
                           f"chars={len(text)}")
            return
        ok = False
        if route == "telegram":
            ok = self._send(int(target), text)
        else:
            chan = self._channel_map().get(route)
            if chan is not None:
                ok = self._channel_send(chan, route, target, text)
        if ok:
            self.log.write("BRIDGE_MIRROR", f"bridge={name}", f"route={route}",
                           f"chars={len(text)}")
        else:
            self.log.write("BRIDGE_SEND_FAIL", f"bridge={name}",
                           f"route={route}",
                           f"chat={redact_chat(target)}")

    def _read_override(self, chat_id: int | str) -> str | None:
        try:
            val = self._override_path(chat_id).read_text(encoding="utf-8").strip()
        except OSError:
            return None
        return val or None

    def _write_override(self, chat_id: int | str, model: str) -> None:
        self.sessions.mkdir(parents=True, exist_ok=True)
        self._override_path(chat_id).write_text(model + "\n", encoding="utf-8")

    def _model_for_chat(self, chat_id: int | str):
        """Effective ModelConfig for this chat: cli resolution + override."""
        cfg = cli.resolve_model_config()
        override = self._read_override(chat_id)
        if override:
            cfg.model = override
        return cfg

    def _archive_session(self, chat_id: int | str):
        """Rotate the chat's session file into sessions/archive/ (/reset and
        car C1 /rewind). Returns the archive Path (truthy) or None — the
        /reset caller only needs the boolean, rewind needs the path to put
        the file back when a later rename fails."""
        src = self._session_path(chat_id)
        if not src.is_file():
            return None
        arch = self.sessions / ARCHIVE_DIR
        arch.mkdir(parents=True, exist_ok=True)
        stamp = int(self._now())
        stem = self._bridge_stem(chat_id)
        dst = arch / f"{chat_id if stem is None else stem}.{stamp}.jsonl"
        n = 0
        while dst.exists():                        # same-second collisions
            n += 1
            dst = arch / f"{chat_id if stem is None else stem}.{stamp}.{n}.jsonl"
        shutil.move(str(src), str(dst))
        self.log.write("ARCHIVE", f"chat={redact_chat(chat_id)}")
        return dst

    def _rewind_session(self, chat_id: int | str, keep: int) -> tuple[str, int]:
        """Car C1 (A-2): truncate this chat's session to its first `keep`
        messages (message-level /rewind). Returns (result, dropped) where
        result is 'ok' | 'not_found' | 'bad_range'. Crash-safe in the X20
        order: prefix -> entropy tmp in the sessions dir, rotate the current
        file into archive/ (the dropped tail survives byte-identical),
        atomic rename; a rename failure moves the archive back first, so
        the live path always ends whole. `keep` comes from a resolved index
        (message match or a count the caller already validated)."""
        from .session import write_session_file   # local: no import cycle
        path = self._session_path(chat_id)
        try:
            sess = Session(path)
            msgs = sess.load()
            meta = sess.meta()
        except OSError:
            return "not_found", 0
        # A FORGOTTEN message is not carried into the truncated session
        # (D31): the kept prefix is filtered through the same session
        # suppressor the model-context read uses. The pre-rewind transcript
        # still survives byte-identically in archive/ (D10).
        msgs = visible_session_messages(msgs, directory=self.sessions)
        if not msgs:
            return "not_found", 0
        if not isinstance(keep, int) or isinstance(keep, bool) \
                or not 0 <= keep < len(msgs):
            return "bad_range", 0
        tmp = path.with_name(path.name +
                             f".rewind-{int(self._now())}."
                             f"{os.urandom(4).hex()}.jsonl.tmp")
        try:
            write_session_file(tmp, meta, msgs[:keep])
        except OSError:
            return "bad_range", 0               # nothing committed; caller 4xxs
        archived = self._archive_session(chat_id)
        if archived is None and path.is_file():
            try:
                tmp.unlink()
            except OSError:
                pass
            return "not_found", 0
        try:
            os.replace(str(tmp), str(path))
        except OSError:
            restored = True
            if archived is not None:
                try:
                    shutil.move(str(archived), str(path))
                except OSError:
                    restored = False
            try:
                tmp.unlink()
            except OSError:
                pass
            self.log.write("REWIND_ERR", f"chat={redact_chat(chat_id)}",
                           f"restored={int(restored)}")
            return "not_found", 0
        dropped = len(msgs) - keep
        self.log.write("REWIND", f"chat={redact_chat(chat_id)}",
                       f"kept={keep}", f"dropped={dropped}")
        return "ok", dropped

    def _rewind_command(self, chat_id: int | str, arg: str,
                        reply_text: str | None = None) -> str:
        """`/rewind` — the car C1 (A-2) TG minimal face, two forms:
          * as a REPLY to a message: truncate to BEFORE the replied message
            (matched from the end by content — exact, or prefix when the
            reply is a shortened rendering), so the target and everything
            after it are dropped; then re-ask in a new message.
          * `/rewind <n>`: drop the last n VISIBLE messages — the same rows
            GET /api/chat/history renders (user/assistant WITH text), so
            tool rows and textless intermediate rows never count.
        Same crash-safe truncation as the console rewind (_rewind_session,
        archive-first), and the same "drop the target + tail" rule — the
        kept prefix always ends at a natural turn boundary (a real session's
        turn rows land together, so no trim is needed). Refusals are honest:
        empty session, no match, or n covering the whole conversation
        (-> /reset is the right tool).
        The reply reports the VISIBLE rows dropped — the count the user can
        actually see, never an inflated row total."""
        from .session import Session as _Session
        try:
            msgs = _Session(self._session_path(chat_id)).load()
        except OSError:
            msgs = []
        # A FORGOTTEN message is not a rewind target and is not a visible
        # turn any more (D31) — it cannot be matched, counted or kept.
        msgs = visible_session_messages(msgs, directory=self.sessions)
        if not msgs:
            return self._t("cmd.rewind.empty")

        def visible(m: dict) -> bool:
            return m.get("role") in ("user", "assistant") \
                and isinstance(m.get("content"), str)

        keep: int | None = None
        if reply_text:
            rt = reply_text.strip()
            for i in range(len(msgs) - 1, -1, -1):     # nearest first
                m = msgs[i]
                c = m.get("content")
                if visible(m) and isinstance(c, str) and c and (
                        c == rt or (len(rt) >= 20 and c.startswith(rt))):
                    keep = i                            # drop target + tail
                    break
            if keep is None:
                return self._t("cmd.rewind.no_match")
        else:
            toks = arg.split()
            if len(toks) != 1 or not toks[0].isdigit() or int(toks[0]) < 1:
                return self._t("cmd.rewind.usage")
            n = int(toks[0])
            vis = [i for i, m in enumerate(msgs) if visible(m)]
            if n >= len(vis):                       # would empty the chat
                return self._t("cmd.rewind.too_many", n=len(vis))
            keep = vis[-n]                          # drop from there onward
        result, _dropped = self._rewind_session(chat_id, keep)
        if result != "ok":
            return self._t("cmd.rewind.fail")
        vis_dropped = sum(1 for m in msgs[keep:] if visible(m))
        return self._t("cmd.rewind.ok", n=vis_dropped)

    def _command(self, chat_id: int | str, text: str,
                 reply_text: str | None = None,
                 thread_id: int | None = None,
                 chat_type: str = "") -> str:
        """`chat_type` (car B-4) is Telegram's `chat.type` verbatim —
        `private`, `group`, `supergroup`, `channel` — or "" when the caller
        does not know it (a channel route key, a test). Only the branches
        that must refuse a shared room read it."""
        parts = text.split()
        name = parts[0][1:].split("@", 1)[0].lower()   # strip "/" and "@botname"
        arg = " ".join(parts[1:]).strip()
        self.log.write("CMD", f"chat={redact_chat(chat_id)}", f"cmd={name}")
        # Car N-B (design 2.3): the command dispatcher is recording point ONE.
        # One line, a closed-vocabulary id (`cmd:<name>`) and nothing else —
        # an unrecognized name is not an action and is never invented here.
        self._usage(f"cmd:{name}" if name in USAGE_COMMANDS else "")

        # Beginner surface (N1): Telegram's Start button sends `/start`, so
        # without this branch the FIRST thing a non-technical user pressed
        # answered "unknown command". The reply is a plain-language welcome
        # (pack keys cmd.start.*) — no engine names, no paths, no internals.
        if name == "start":
            # 0.5.122: the welcome carries the inline menu (tap instead of
            # typing) and names the two things a beginner looks for next —
            # the console, and how to switch the reply language.
            self._kb = self._menu_keyboard("top", chat_id)
            codes = ", ".join(i18n.languages())
            return (self._t("cmd.start.title") + "\n"
                    + self._t("cmd.start.body") + "\n\n"
                    + self._t("cmd.start.console") + "\n"
                    + self._t("cmd.lang.show", lang=self.lang, codes=codes))
        if name == "help":
            self._kb = self._menu_keyboard("top", chat_id)
            return (self._t("cmd.help.title") + "\n"
                    + self._t("cmd.help.body"))
        if name in ("side", "btw"):
            # P2-3: answer a side question from the current session without
            # writing history and without dispatching tools.
            if not arg:
                return self._t("cmd.side.empty")
            try:
                from . import sideask as _side
                from .session import Session as _Session
                hist = []
                sp = self._session_path(chat_id)
                try:
                    hist = _Session(sp).load()
                except Exception:  # noqa: BLE001
                    hist = []
                cfg = self._model_for_chat(chat_id)
                from . import tools as _tools
                import tempfile as _tempfile
                roots = (str(cli.REPO), _tempfile.gettempdir(),
                         *_tools._settings_extra_roots())
                refs = _side.explain_file_refs(arg, hist)
                result = _side.run_side(ChatClient(cfg, chat_key="side").chat,
                                        hist, arg, files=refs[:4], roots=roots)
                if result.get("ok"):
                    return result.get("answer") or self._t("cmd.side.empty")
                return self._t("cmd.side.error", reason=result.get("error", "?"))
            except Exception as e:  # noqa: BLE001
                return self._t("cmd.side.error", reason=type(e).__name__)
        if name in ("cancel", "continue"):
            # P2-1: cancel a scheduled usage-limit continuation, or resume it
            # immediately. Not published in the menu (the closed command set
            # stays untouched); answered when the owner types it.
            try:
                from . import ratelimit as _rl
                prefix = f"tg-{chat_id}|"
                for row in _rl.load_pending():
                    if str(row.get("key") or "").startswith(prefix):
                        _rl.cancel(str(row.get("key")))
                if name != "continue":
                    self._rate_resume.pop(chat_id, None)
                    return self._t("cmd.cancel.done")
                rec = self._rate_resume.get(chat_id)
                if rec:
                    rec["due"] = self._now() - 1
                    return self._t("cmd.continue.ready")
            except Exception:  # noqa: BLE001
                pass
            if name != "continue":
                return self._t("cmd.cancel.done")
            return self._t("cmd.continue.none")
        if name == "reset":
            rotated = self._archive_session(chat_id)
            return (self._t("cmd.reset.archived") if rotated
                    else self._t("cmd.reset.empty"))
        if name == "rewind":
            return self._rewind_command(chat_id, arg, reply_text)
        if name == "pick":
            # car B-4: pick up a conversation from ANOTHER terminal. A
            # sub-action of /sessions (answered, never published — N2).
            return self._pick_command(chat_id, arg, chat_type=chat_type)
        if name == "model":
            cfg = self._model_for_chat(chat_id)
            if not arg:
                self._kb = self._menu_keyboard("model", chat_id)
                return self._t("cmd.model.show", model=cfg.model,
                               host=endpoint_host(cfg.base_url))
            if arg not in self._allowed_models():
                return self._t("cmd.model.unknown",
                               ids=", ".join(self._allowed_models()))
            try:
                self._write_override(chat_id, arg)
            except OSError:
                self.log.write("MODEL_SET_ERR", f"chat={redact_chat(chat_id)}",
                               "err=write_failed")
                return self._t("cmd.model.save_err")
            self.log.write("MODEL_SET", f"chat={redact_chat(chat_id)}",
                           f"model={self._mask_outbound(arg)[0]}")
            return self._t("cmd.model.set", model=arg)
        if name == "status":
            # A FORGOTTEN message is not a turn any more (D31): the count
            # stays a count, and it counts what the model would see.
            turns = len(visible_session_messages(
                Session(self._session_path(chat_id)).load(),
                directory=self.sessions))
            cfg = self._model_for_chat(chat_id)
            up = fmt_uptime(self._now() - self._started)
            return self._t("cmd.status.line", turns=turns, model=cfg.model,
                           uptime=up)
        if name == "lang":
            if not arg:
                self._kb = self._menu_keyboard("lang", chat_id)
            return self._lang_command(chat_id, arg)
        if name == "budget":
            # Car B-3: the read-only budget face — the install guardrails plus
            # THIS chat's row when a per-chat cap is set. Typed, never in the
            # menu (N2 stands: `setMyCommands` is untouched). Writes nothing.
            settings = self._settings_doc()
            guard = leash.budget_status(settings)
            hashed = chatbudget.hash_key(f"tg:{chat_id}")
            caps = leash.chat_status(settings, {hashed: ""})
            lines = [
                self._t("cmd.budget.title"),
                self._t("cmd.budget.guard",
                       usd=self._t("gr." + (guard["usd"]["state"] or "off")),
                       tokens=self._t("gr." + (guard["tokens"]["state"]
                                                or "off"))),
            ]
            if not caps["enabled"]:
                lines.append(self._t("cmd.budget.capOff"))
            elif not caps["available"]:
                lines.append(self._t("cmd.budget.unknown"))
            else:
                row = next((r for r in caps["rows"]
                            if r.get("hashed") == hashed), None)
                limit = int(caps["tokens_day"] or 0)
                state = self._t("gr.over" if row and row.get("over")
                                else "gr.ok")
                lines.append(self._t(
                    "cmd.budget.row",
                    used=f"{int(row['tokens']) if row else 0:,}",
                    limit=f"{limit:,}" if limit else "-",
                    calls=int(row["calls"]) if row else 0,
                    state=state))
                if caps["exempt"]:
                    lines.append(self._t("cmd.budget.exempt",
                                         keys=", ".join(caps["exempt"])))
            return "\n".join(lines)
        # Car V-2: the second signature, typed by the OWNER in their own chat.
        # These two branches are reachable only through handle_update, which
        # drops every sender outside the allowlist BEFORE dispatch — so a model
        # that can send itself messages still cannot produce this update. A
        # chat has no second click, so the signature and the decision it
        # authorizes are applied together inside _broker_command.
        if name == "approve":
            return self._broker_command("approve", arg)
        if name == "reject":
            return self._broker_command("reject", arg)
        if name == "peer":
            # Car F (F3): the typed face of the FRIENDS card — `list` (read
            # only), `add <invitation>` (one pasted line -> one peer row) and
            # `say <prefix> <text>` (one message, because the OWNER typed it).
            # Answered, never published: setMyCommands stays byte-identical
            # (N2), which is also why it is in BOT_COMMANDS_UNPUBLISHED.
            return self._peer_command(chat_id, arg, thread_id=thread_id)
        # Car N-A: the five new published entries. Each is a SECOND WAY TO
        # ASK an existing capability (design N10) — no new gate, no new
        # permission, no new budget.
        if name == "image":
            return self._image_command(chat_id, arg, thread_id=thread_id)
        if name == "research":
            return self._research_command(chat_id, arg)
        if name == "memory":
            return self._memory_command(chat_id, arg)
        if name == "sessions":
            return self._sessions_command(chat_id, arg)
        if name == "voice":
            return self._voice_command(chat_id, arg)
        if name == "learn":
            return self._learn_command(arg)
        if name == "reflect":
            return self._reflect_command(arg)
        if name == "evolution":
            return self._evolution_command()
        if name == "cron":
            return self._cron_command(chat_id, arg)
        if name == "checkpoint":
            return self._checkpoint_command(chat_id, arg)
        if name == "sniff":
            return self._sniff_command(chat_id, arg)
        if name == "fleet":
            return self._fleet_command(arg)
        if name == "version":
            return self._version_command()
        if name == "desk":
            return self._desk_command()
        if name == "wallet":
            return self._wallet_command(chat_id, arg)
        if name == "approvals":
            return self._approvals_command()
        if name == "computer":
            return self._computer_command(chat_id, arg, thread_id=thread_id)
        if name == "forget":
            return self._forget_command(chat_id, arg)
        return self._t("cmd.unknown")

    # ------------------------------- car N-A: the five new bot entries ---
    def _wallet_command(self, chat_id: int | str, arg: str) -> str:
        """`/wallet` — owner wallet permissions from Telegram (P4).

        Read-only by default. Changes are two-step: `set`/`on`/`off` propose
        and print `/wallet confirm <id>`; only the allowlisted owner reaches
        this method (Telegram sender check happens before `_command`).
        """
        from . import walletpolicy
        parts = (arg or "").strip().split()
        verb = parts[0].lower() if parts else "show"
        try:
            if verb in ("propose", "confirm", "cancel", "audit"):
                if verb == "confirm":
                    if len(parts) < 2:
                        return self._t("cmd.wallet.usage")
                    res = walletpolicy.confirm_change(parts[1], actor="telegram")
                    if not res.get("ok"):
                        return self._t("cmd.wallet.bad", reason=str(
                            res.get("error") or "refused"))
                    self.log.write("WALLET_POLICY", "action=confirm",
                                   f"actor=telegram")
                    return self._t("cmd.wallet.confirmed")
                if verb == "cancel":
                    if len(parts) < 2:
                        return self._t("cmd.wallet.usage")
                    res = walletpolicy.cancel_change(parts[1], actor="telegram")
                    return (self._t("cmd.wallet.cancelled") if res.get("ok")
                            else self._t("cmd.wallet.bad",
                                         reason=str(res.get("error") or "unknown")))
                if verb == "audit":
                    return self._render_wallet_audit(walletpolicy.audit_rows(12))
            if verb in ("on", "off"):
                res = walletpolicy.propose_change(
                    {"enabled": verb == "on"}, actor="telegram")
                self.log.write("WALLET_POLICY", "step=propose",
                               f"enabled={verb}")
                return self._t("cmd.wallet.proposed",
                               id=res["challenge_id"],
                               summary=str(res.get("summary") or "")[:200],
                               command=res.get("confirm_command", ""))
            if verb == "set":
                if len(parts) < 3:
                    return self._t("cmd.wallet.usage")
                cat, mode = parts[1].lower(), parts[2].lower()
                patch_cat = {"mode": mode}
                try:
                    if len(parts) > 3 and parts[3]:
                        patch_cat["per_tx_cents"] = int(round(float(parts[3]) * 100))
                    if len(parts) > 4 and parts[4]:
                        patch_cat["daily_cents"] = int(round(float(parts[4]) * 100))
                    if len(parts) > 5 and parts[5]:
                        patch_cat["monthly_cents"] = int(round(float(parts[5]) * 100))
                except ValueError:
                    return self._t("cmd.wallet.bad", reason="amount")
                if len(parts) > 6 and parts[6]:
                    patch_cat["merchants"] = [x for x in parts[6].split(",") if x]
                res = walletpolicy.propose_change(
                    {"categories": {cat: patch_cat}}, actor="telegram")
                self.log.write("WALLET_POLICY", "step=propose", f"cat={cat}",
                               f"mode={mode}")
                return self._t("cmd.wallet.proposed",
                               id=res["challenge_id"],
                               summary=str(res.get("summary") or "")[:200],
                               command=res.get("confirm_command", ""))
        except walletpolicy.PolicyError as e:
            return self._t("cmd.wallet.bad", reason=str(e))
        except Exception as e:  # noqa: BLE001 — one honest line, never a crash
            self.log.write("WALLET_CMD_ERR", f"err={type(e).__name__}")
            return self._t("cmd.wallet.bad", reason=type(e).__name__)
        # default: readable summary
        try:
            doc = walletpolicy.summary()
            lines = [self._t("cmd.wallet.title",
                             state=self._t("cmd.wallet.state." +
                                           ("on" if doc["enabled"] else "off")))]
            bal = self._t("cmd.wallet.balanceUnknown")
            try:
                from . import aipay as _aipay
                status = _aipay.collect_status(self._settings_doc(), probe=True)
                ts = status.get("tokenshubs") or {}
                if ts.get("state") == "ok" and ts.get("balance_usd") is not None:
                    bal = self._t("cmd.wallet.balance",
                                  usd=str(ts["balance_usd"]))
                else:
                    bal = self._t("cmd.wallet.balanceNone",
                                  reason=str(ts.get("reason") or "offline"))
            except Exception:  # noqa: BLE001
                pass
            lines.append(bal)
            lines.append(self._t("cmd.wallet.hint"))
            for row in doc["categories"]:
                if row["mode"] == "approve_each" and row["category"] not in (
                        "model_credit", "shopping"):
                    continue
                key = ("cmd.wallet.mode." + row["mode"])
                lines.append(self._t(
                    "cmd.wallet.row",
                    category=self._t("cmd.wallet.cat." + row["category"]),
                    mode=self._t(key) if key else row["mode"]))
                if row["category"] in ("model_credit", "shopping"):
                    lines.append(self._t(
                        "cmd.wallet.caps",
                        per=f"{row['per_tx_cents']/100:.2f}",
                        day=f"{row['daily_cents']/100:.2f}",
                        month=f"{row['monthly_cents']/100:.2f}",
                        merchants=", ".join(row["merchants"]) or "-"))
            pending = doc.get("pending") or []
            lines.append(self._t("cmd.wallet.pendingHeading", n=str(len(pending))))
            for p in pending[:4]:
                br = p.get("broker_id") or ""
                lines.append(self._t(
                    "cmd.wallet.pendingRow", id=br,
                    summary=str(p.get("summary") or p.get("category") or "")[:80],
                    command=f"/approve {br}"))
            lines.append(self._t("cmd.wallet.setHint"))
            return "\n".join(lines)
        except Exception as e:  # noqa: BLE001
            return self._t("cmd.wallet.bad", reason=type(e).__name__)

    def _render_wallet_audit(self, rows: list[dict]) -> str:
        if not rows:
            return self._t("cmd.wallet.auditNone")
        lines = [self._t("cmd.wallet.auditTitle")]
        for row in rows[:12]:
            lines.append(self._t(
                "cmd.wallet.auditRow", action=str(row.get("action") or ""),
                outcome=str(row.get("outcome") or ""),
                ref=str(row.get("ref") or "")[:24],
                reason=str(row.get("reason") or "")[:60]))
        return "\n".join(lines)

    def _approvals_command(self) -> str:
        """`/approvals` — everything waiting for your signature (read-only)."""
        from . import broker as broker_mod
        try:
            rows = broker_mod.pending(state_dir=self.state)
        except Exception:  # noqa: BLE001
            rows = []
        if not rows:
            return self._t("cmd.approvals.none")
        lines = [self._t("cmd.approvals.title", n=str(len(rows)))]
        for r in rows[:8]:
            rid = str(r.get("id") or "")
            lines.append(self._t(
                "cmd.approvals.row", id=rid,
                kind=str(r.get("kind") or ""),
                summary=str(r.get("summary") or "")[:100],
                command=f"/approve {rid}"))
        return "\n".join(lines)

    def _backend_line(self, st: dict) -> str:
        """One localized sentence for a desk_backend status dict."""
        state = str(st.get("state") or "missing")
        sha = str(st.get("sha256_short") or st.get("sha256") or "")
        if state == "missing":
            line = self._t("cmd.computer.backendMissing")
        elif state == "unverified":
            line = self._t("cmd.computer.backendUnverified", sha=sha or "?")
        elif state == "error":
            line = self._t("cmd.computer.backendError",
                           reason=str(st.get("why") or "error"))
        elif state == "enabled":
            line = self._t("cmd.computer.backendEnabledState",
                           version=str(st.get("version") or "?"), sha=sha)
        else:
            line = self._t("cmd.computer.backendReady",
                           version=str(st.get("version") or "?"), sha=sha)
        if st.get("fallback"):
            line += " " + self._t("cmd.computer.backendFallback")
        return line

    def _computer_command(self, chat_id: int | str, arg: str,
                          thread_id: int | None = None) -> str:
        """`/computer` — owner remote desktop control from Telegram.

        Low-risk reads run directly (status, screenshot, OCR, process list);
        every high-risk input step (coordinate mouse, global keyboard, process
        kill) is filed as a fleetplan and needs `/computer approve <plan_id>`
        typed by the allowlisted owner. Settings toggles write the shared
        settings file.
        """
        from . import computer_use as cu
        from . import desktop_cmd as dcmd
        from . import desktop_input as di
        from . import screensense as ss
        cfg = cu.read_settings()
        try:
            spec = dcmd.parse(arg)
        except dcmd.CmdError as e:
            return self._t("cmd.computer.failed", reason=str(e))
        verb = spec.get("verb")
        if verb == "toggle":
            raw_doc = self._settings_doc()
            block, _err = cu.settings_block(raw_doc.get("computer_use"))
            key = spec.get("key")
            val = bool(spec.get("value"))
            block[key] = val
            if key == "input_enabled" and val:
                block["enabled"] = True
            try:
                self._write_settings_top("computer_use", block)
            except OSError:
                return self._t("cmd.computer.failed", reason="settings_write_failed")
            self.log.write("COMPUTER_CFG", f"chat={redact_chat(chat_id)}",
                           f"key={key}", f"value={val}")
            if key == "narrate_alerts":
                return self._t("cmd.computer.narrateSaved",
                               state=self._t("cmd.computer.state." +
                                             ("on" if block.get("narrate_alerts") else "off")))
            return self._t("cmd.computer.saved",
                           enabled=self._t("cmd.computer.state." +
                                           ("on" if block.get("enabled") else "off")),
                           input=self._t("cmd.computer.input." +
                                         ("on" if block.get("input_enabled") else "off")))
        if verb == "status":
            cap = cu.platform_probe()
            inp = di.capability()
            lines = [self._t(
                "cmd.computer.status",
                enabled=self._t("cmd.computer.state." + ("on" if cfg.get("enabled") else "off")),
                input=self._t("cmd.computer.input." + ("on" if cfg.get("input_enabled") else "off")),
                narrate=self._t("cmd.computer.state." + ("on" if cfg.get("narrate_alerts") else "off")),
                backend=str(cap.get("platform") or "?") + " · "
                        + str(cap.get("backend") or "none") + " · "
                        + ("available" if cap.get("available")
                           else str(cap.get("why") or "unavailable")),
                input_backend=str(inp.get("backend") or "none") + " · "
                              + ("available" if inp.get("available")
                                 else str(inp.get("why") or "unavailable")))]
            try:
                pend = dcmd.pending(now=self._now())
            except Exception:  # noqa: BLE001
                pend = []
            if pend:
                lines.append(self._t("cmd.computer.pendingHead", n=str(len(pend))))
                for p in pend[:5]:
                    lines.append(self._t("cmd.computer.pendingRow",
                                         plan_id=p["plan_id"],
                                         summary=p["summary"],
                                         n=str(p["steps"])))
            else:
                lines.append(self._t("cmd.computer.pendingNone"))
            lines.append(self._t("cmd.computer.usage"))
            return "\n".join(lines)
        if verb == "shot":
            if not (cfg.get("enabled") and cfg.get("input_enabled")):
                return self._t("cmd.computer.needInput")
            try:
                shot = di.screenshot()
            except di.InputError as e:
                return self._t("cmd.computer.shotFailed", reason=str(e))
            path = Path(shot["path"])
            if self.dry_run:
                self.log.write("DRYRUN_SEND_PHOTO",
                               f"chat={redact_chat(chat_id)}",
                               "name=desktop-shot")
                return self._t("cmd.computer.shotDry", bytes=str(shot.get("bytes") or 0))
            if isinstance(chat_id, str):
                # A channel route (feishu/discord/...): send the file over the
                # SAME route when its adapter carries files; otherwise say
                # honestly that this route cannot deliver images.
                route, sep, target = chat_id.partition(":")
                chan = None
                if sep and target:
                    try:
                        chan = self._channel_map().get(route)
                    except Exception:  # noqa: BLE001
                        chan = None
                if chan is None:
                    return self._t("cmd.computer.shotSendFail",
                                   reason="channel route unavailable")
                if not getattr(chan, "send_files", False):
                    return self._t("cmd.computer.shotNoFile",
                                   bytes=str(shot.get("bytes") or 0))
                try:
                    ok = bool(chan.send_file(target, path, name=path.name))
                except Exception as e:  # noqa: BLE001
                    ok = False
                    self.log.write("SEND_PHOTO_FAIL",
                                   f"chat={redact_chat(chat_id)}",
                                   "name=desktop-shot",
                                   f"err={type(e).__name__}")
                if not ok:
                    return self._t("cmd.computer.shotSendFail",
                                   reason="route send failed")
                self.log.write("COMPUTER_SHOT", f"chat={redact_chat(chat_id)}",
                               f"bytes={shot.get('bytes') or 0}",
                               f"route={route}")
                return self._t("cmd.computer.shotChannelSent",
                               bytes=str(shot.get("bytes") or 0))
            try:
                self.tg.send_photo(chat_id, path,
                                   caption=self._t("cmd.computer.shotCaption",
                                                   bytes=str(shot.get("bytes") or 0)),
                                   thread_id=thread_id)
            except Exception as e:  # noqa: BLE001
                self.log.write("SEND_PHOTO_FAIL",
                               f"chat={redact_chat(chat_id)}",
                               "name=desktop-shot", f"err={type(e).__name__}")
                return self._t("cmd.computer.shotSendFail",
                               reason=type(e).__name__)
            self.log.write("COMPUTER_SHOT", f"chat={redact_chat(chat_id)}",
                           f"bytes={shot.get('bytes') or 0}")
            return ""
        if verb == "ocr":
            if not (cfg.get("enabled") and cfg.get("input_enabled")):
                return self._t("cmd.computer.needInput")
            try:
                got = ss.ocr_auto()
            except di.InputError as e:
                return self._t("cmd.computer.shotFailed", reason=str(e))
            if not got.get("text"):
                return self._t("cmd.computer.ocrEmpty")
            return self._t("cmd.computer.ocrTitle",
                           chars=str(got.get("chars") or 0),
                           text=(got.get("text") or "-")[:1200])
        if verb == "see":
            if not (cfg.get("enabled") and cfg.get("input_enabled")):
                return self._t("cmd.computer.needInput")
            try:
                got = ss.describe(question=str(spec.get("question") or ""))
            except di.InputError as e:
                return self._t("cmd.computer.shotFailed", reason=str(e))
            if got.get("vision_rejected"):
                return self._t("cmd.computer.seeRejected")
            if not got.get("text"):
                return self._t("cmd.computer.seeEmpty")
            return self._t("cmd.computer.seeTitle",
                           text=str(got.get("text") or "")[:1600])
        if verb in ("guide_text", "guide_point", "guide_box", "guide_clear"):
            from . import guide as guide_mod
            try:
                if verb == "guide_clear":
                    guide_mod.clear()
                    self.log.write("COMPUTER_GUIDE",
                                   f"chat={redact_chat(chat_id)}", "k=clear")
                    return self._t("cmd.computer.guideCleared")
                if verb == "guide_text":
                    ev = guide_mod.highlight_text(
                        str(spec.get("text") or ""),
                        label=str(spec.get("label") or "") or None,
                        source="telegram")
                elif verb == "guide_point":
                    ev = guide_mod.show_point_px(
                        spec.get("x"), spec.get("y"),
                        label=str(spec.get("label") or ""), source="telegram")
                else:
                    ev = guide_mod.show_box_px(
                        spec.get("x"), spec.get("y"), spec.get("w"),
                        spec.get("h"), label=str(spec.get("label") or ""),
                        source="telegram")
            except guide_mod.GuideError as e:
                return self._t("cmd.computer.guideFailed", reason=str(e))
            self.log.write("COMPUTER_GUIDE", f"chat={redact_chat(chat_id)}",
                           f"kind={ev.get('kind')}")
            return self._t("cmd.computer.guideShown",
                           label=str(ev.get("label") or "")[:80],
                           ttl=str(int(ev.get("ttl") or 0)))
        if verb in ("backend_status", "backend_verify", "backend_trust",
                    "backend_enable", "backend_disable", "backend_install"):
            from . import desk_backend as bk
            action = verb[len("backend_"):]
            if action == "install":
                try:
                    res = bk.install()
                except Exception as e:  # noqa: BLE001
                    if type(e).__name__ == "DeskDiveError":
                        return self._t("cmd.computer.backendInstallFail",
                                       reason=str(e))
                    return self._t("cmd.computer.failed",
                                   reason=type(e).__name__)
                raw_doc = self._settings_doc()
                block, _err = cu.settings_block(raw_doc.get("computer_use"))
                block["backend"] = "deskdive"
                try:
                    self._write_settings_top("computer_use", block)
                except OSError:
                    return self._t("cmd.computer.failed",
                                   reason="settings_write_failed")
                st = bk.status(settings=block)
                self.log.write("COMPUTER_BACKEND",
                               f"chat={redact_chat(chat_id)}", "action=install")
                return self._t("cmd.computer.backendInstalled",
                               version=str(st.get("version") or "?"),
                               sha=str(st.get("sha256_short") or "")[:24])
            if action == "trust":
                res = bk.trust_detected()
                if not res.get("ok"):
                    return self._t("cmd.computer.failed",
                                   reason=str(res.get("error") or "trust failed"))
                st = res.get("status") or bk.status()
                self.log.write("COMPUTER_BACKEND",
                               f"chat={redact_chat(chat_id)}", "action=trust")
                line = self._backend_line(st)
                return self._t("cmd.computer.backendTrusted",
                               sha=str(st.get("sha256_short") or "")[:24]) + "\n" + line
            if action in ("enable", "disable"):
                if action == "enable":
                    st = bk.verify()
                    if not st.get("installed"):
                        return self._t("cmd.computer.backendNotInstalled")
                    if not st.get("verified"):
                        return self._t("cmd.computer.backendNeedTrust",
                                       sha=str(st.get("sha256_short") or "?"))
                    want = "deskdive"
                else:
                    want = "builtin"
                raw_doc = self._settings_doc()
                block, _err = cu.settings_block(raw_doc.get("computer_use"))
                block["backend"] = want
                try:
                    self._write_settings_top("computer_use", block)
                except OSError:
                    return self._t("cmd.computer.failed",
                                   reason="settings_write_failed")
                if want == "builtin":
                    bk.close_session()
                st = bk.status(settings=block)
                self.log.write("COMPUTER_BACKEND",
                               f"chat={redact_chat(chat_id)}",
                               f"action={action}")
                if want == "deskdive":
                    return self._t("cmd.computer.backendEnabled",
                                   version=str(st.get("version") or "?"),
                                   sha=str(st.get("sha256_short") or "")[:24])
                return self._t("cmd.computer.backendDisabled")
            st = bk.verify() if action == "verify" else bk.status()
            return self._t("cmd.computer.backendStatus",
                           configured=str(st.get("configured") or "builtin"),
                           effective=str(st.get("effective") or "builtin"),
                           line=self._backend_line(st))
        if verb == "procs":
            if not (cfg.get("enabled") and cfg.get("input_enabled")):
                return self._t("cmd.computer.needInput")
            try:
                got = di.processes("list", limit=200)
            except di.InputError as e:
                return self._t("cmd.computer.failed", reason=str(e))
            flt = str(spec.get("filter") or "").strip().lower()
            rows = got.get("processes") or []
            if flt:
                rows = [r for r in rows
                        if flt in str(r.get("name") or "").lower()
                        or flt in str(r.get("title") or "").lower()
                        or flt == str(r.get("pid"))]
            if not rows:
                return self._t("cmd.computer.procsNone")
            lines = [self._t("cmd.computer.procsHead", n=str(len(rows)))]
            for r in rows[:12]:
                lines.append(self._t("cmd.computer.procsRow",
                                     pid=str(r.get("pid")),
                                     name=str(r.get("name") or "")[:60],
                                     title=str(r.get("title") or "")[:60]))
            return "\n".join(lines)
        if verb in ("approve", "reject"):
            chat_key = chat_id if isinstance(chat_id, (int, str)) \
                and not isinstance(chat_id, bool) else None
            if verb == "approve":
                res = dcmd.approve(spec["plan_id"], cfg=cfg,
                                   now=self._now(), chat_id=chat_key)
                if res.get("ok"):
                    self.log.write("COMPUTER_APPROVE", f"chat={redact_chat(chat_id)}",
                                   f"plan={spec['plan_id']}")
                    return self._t("cmd.computer.approved",
                                   plan_id=str(spec["plan_id"]))
                return self._t("cmd.computer.failed",
                               reason=str(res.get("error") or "failed"))
            res = dcmd.reject(spec["plan_id"], now=self._now(),
                              chat_id=chat_key)
            if res.get("ok"):
                return self._t("cmd.computer.rejected",
                               plan_id=str(spec["plan_id"]))
            return self._t("cmd.computer.failed",
                           reason=str(res.get("error") or "failed"))
        # high-risk input steps: propose (files a plan) or report error
        res = dcmd.propose(
            spec, cfg=cfg, now=self._now(),
            chat_id=chat_id if isinstance(chat_id, (int, str))
            and not isinstance(chat_id, bool) else None)
        if res.get("kind") == "approval_required":
            pid = str(res.get("plan_id") or "")
            a_data = dcmd.press_data(pid, "a")
            r_data = dcmd.press_data(pid, "r")
            if a_data and r_data:
                self._kb = {"inline_keyboard": [[
                    {"text": self._t("cmd.computer.approveBtn", "Approve"),
                     "callback_data": a_data},
                    {"text": self._t("cmd.computer.rejectBtn", "Reject"),
                     "callback_data": r_data},
                ]]}
            return self._t("cmd.computer.proposed",
                           plan_id=pid,
                           summary=str(res.get("summary") or ""),
                           approve=f"/computer approve {pid}",
                           reject=f"/computer reject {pid}")
        if res.get("ok"):
            return self._t("cmd.computer.done")
        return self._t("cmd.computer.failed",
                       reason=str(res.get("error") or "failed"))

    def _handle_computer_callback(self, cq_id: str, cid: int, mid: int,
                                  msg: dict, data: str) -> None:
        """Approve/reject press on a `/computer` proposal message.

        The press is bound to the chat that received the proposal and the
        plan row must still be pending. Execution is the same single-use
        fleetplan path the typed command uses; the message is repainted with
        the outcome and the buttons removed."""
        from . import computer_use as cu
        from . import desktop_cmd as dcmd
        parsed = dcmd.parse_press(data)
        if parsed is None:
            self.log.write("COMPUTER_PRESS", f"chat={redact_chat(cid)}",
                           "result=malformed")
            self._answer(cq_id, self._t("cmd.computer.callbackStale",
                                        "This button is no longer valid."))
            return
        pid, act = parsed
        nowt = self._now()
        row = dcmd.pending_row(pid, now=nowt)
        owner = row.get("chat") if row else None
        if row is None or (isinstance(owner, int) and owner != cid):
            self.log.write("COMPUTER_PRESS", f"chat={redact_chat(cid)}",
                           "result=stale")
            self._answer(cq_id, self._t("cmd.computer.callbackStale",
                                        "This button is no longer valid."))
            return
        if act == "a":
            res = dcmd.approve(pid, cfg=cu.read_settings(), now=nowt,
                               chat_id=cid)
            if res.get("ok"):
                outcome = self._t("cmd.computer.approved", plan_id=pid)
                self.log.write("COMPUTER_APPROVE", f"chat={redact_chat(cid)}",
                               f"plan={pid}", "via=button")
            else:
                outcome = self._t("cmd.computer.failed",
                                  reason=str(res.get("error") or "failed"))
        else:
            res = dcmd.reject(pid, now=nowt, chat_id=cid)
            if res.get("ok"):
                outcome = self._t("cmd.computer.rejected", plan_id=pid)
                self.log.write("COMPUTER_REJECT", f"chat={redact_chat(cid)}",
                               f"plan={pid}", "via=button")
            else:
                outcome = self._t("cmd.computer.failed",
                                  reason=str(res.get("error") or "failed"))
        self._answer(cq_id, outcome[:200])
        base = str(msg.get("text") or msg.get("caption") or "").strip()
        if not base:
            base = self._t("comp.title", "Desktop control")
        self._menu_edit(cid, mid, base + "\n\n" + outcome, None,
                        remove_markup=True)

    def _desk_command(self) -> str:
        """`/desk` — read-only capability and print-queue summary (P0).

        Writes nothing and approves nothing: printing stays a human decision
        in the console's Desk card, and this command only says what the local
        machine can do right now (documents, ffmpeg, printers, waiting asks).
        """
        from . import docgen, media, printjob
        lines = [self._t("cmd.desk.title")]
        docs = docgen.detect()
        lines.append(self._t(
            "cmd.desk.doc",
            formats=", ".join(str(x) for x in docs["formats"]),
            backends=", ".join(str(x) for x in docs["pdf"]["backends"])
            or "builtin"))
        med = media.detect()
        lines.append(self._t("cmd.desk.video") if med.get("available")
                     else self._t("cmd.desk.noFfmpeg"))
        printers = printjob.list_printers()
        if printers.get("error"):
            lines.append(self._t("cmd.desk.printOff",
                                 reason=str(printers["error"])[:120]))
        else:
            names = [str(r.get("name")) for r in printers.get("printers") or []]
            lines.append(self._t("cmd.desk.print",
                                 count=str(len(names)),
                                 names=", ".join(names[:4]) or "-"))
        waiting = [r for r in printjob.summarize()
                   if r.get("status") == "pending"]
        if waiting:
            lines.append(self._t("cmd.desk.waiting", n=str(len(waiting))))
            for r in waiting[:4]:
                lines.append("  " + str(r.get("id")) + "  "
                             + str(r.get("name")) + " -> "
                             + (str(r.get("printer")) or "default"))
        else:
            lines.append(self._t("cmd.desk.none"))
        lines.append(self._t("cmd.desk.console"))
        return "\n".join(lines)

    def _image_command(self, chat_id: int | str, arg: str,
                       thread_id: int | None = None) -> str:
        """`/image <what to draw>` — the generate_image tool, asked for.

        ONE ordinary chat turn with a FIXED prefix (pack key `cmd.image.turn`)
        so the model reaches for the tool it already has; the drawn picture
        rides the existing photo outbox (`_drain_photos`), the text replies with
        one short line. Nothing new is granted: the tool keeps its own
        credential and approval rules, and an unconfigured image engine answers
        the tool's own honest error. The prompt itself is never logged.
        """
        ask = arg.strip()
        if not ask:
            return self._t("cmd.image.usage")
        turn = self._t("cmd.image.turn", ask=ask)
        self.log.write("IMAGE_ASK", f"chat={redact_chat(chat_id)}",
                       f"chars={len(ask)}")
        # A real turn: the SAME session file a typed message would use, so a
        # forum topic's picture lands in that topic's conversation (never in
        # the chat's main session).
        skey = f"{chat_id}:{thread_id}" if thread_id is not None else chat_id
        reply = self._pipeline(chat_id, turn, session_key=skey,
                              thread_id=thread_id,
                              stream=not self._reply_is_spoken("text"))
        return reply or self._t("cmd.image.noReply")

    def _research_command(self, chat_id: int | str, arg: str) -> str:
        """`/research <goal>` — start a mission, the console's `start`.

        Same registry, same state machine, same single-mission rule: this
        branch only does what `POST /api/mission {action: start}` does, with
        the chat as the mission's `origin` so its reports come back here. The
        manifest is built by `mission.build_manifest` (names + booleans only);
        the model never runs a console turn either way — the ordinary mission
        leg executes slices.
        """
        goal = arg.strip()
        if not goal:
            return self._t("cmd.research.usage")
        if len(goal) > mission_mod.MAX_GOAL_CHARS:
            return self._t("cmd.research.tooLong",
                           n=mission_mod.MAX_GOAL_CHARS)
        # The SAME registry path the mission leg above reads (`self.state`,
        # not mission.default_path()): a start and a tick must never disagree
        # about which file is the board.
        path = self.state / mission_mod.STATE_FILE_NAME
        now = self._now()
        with _MISSION_WRITE_LOCK:
            try:
                reg = mission_mod.load(path)
                missions = reg["missions"]
                active = mission_mod.active_mission(reg)
                if active is not None:
                    return self._t("cmd.research.busy",
                                   id=str(active.get("id") or "?"))
                if len(missions) >= mission_mod.MAX_MISSIONS:
                    return self._t("cmd.research.full",
                                   n=mission_mod.MAX_MISSIONS)
                settings = self._settings_doc()
                block = self._settings_block().get("mission")
                tier = (block.get("reporting")
                        if isinstance(block, dict) else None)
                if tier not in mission_mod.REPORTING_TIERS:
                    tier = mission_mod.DEFAULT_REPORTING
                rec = mission_mod.create(
                    missions, goal, reporting=tier,
                    budget=mission_mod.settings_budget(block),
                    origin=chat_id,
                    manifest=mission_mod.build_manifest(settings), now=now)
                mission_mod.transition(rec, "running", now,
                                       reason="bot start")
                mission_mod.save(path, reg)
                mission_mod.append_event(path, rec["id"], "state",
                                         {"to": "running", "via": "bot"})
            except mission_mod.MissionError:
                return self._t("cmd.research.refused")
            except (OSError, ValueError):
                return self._t("cmd.research.fail")
        self.log.write("MISSION_START", f"chat={redact_chat(chat_id)}",
                       f"id={rec['id']}", f"tier={rec.get('reporting')}",
                       "via=bot")
        return self._t("cmd.research.started", id=rec["id"],
                       tier=rec.get("reporting"),
                       slices=int(rec.get("slice_iters") or 0))

    def _memory_command(self, chat_id: int | str, arg: str) -> str:
        """`/memory` — what I remember, plus the two writing verbs.

        Read-only by default (a count per slot and the way to search), so a
        BUTTON can run it. The three sub-verbs are routers onto the commands
        that already exist (`/learn`, `/forget`): one grammar, one gate, zero
        duplicated rules.
        """
        words = arg.strip().split(None, 1)
        sub = words[0].lower() if words else ""
        rest = words[1].strip() if len(words) > 1 else ""
        if sub == "learn":
            return self._learn_command(rest)
        if sub == "forget":
            return self._forget_command(chat_id, rest)
        if sub in ("", "list", "show"):
            return self._memory_view()
        # anything else is a local search over the memory slots (read-only)
        return self._memory_view(query=arg.strip())

    def _memory_view(self, query: str = "") -> str:
        """The memory read model, bounded (mycore.memoryview, read-only).

        Counts per slot and, for a query, up to five matching titles. Titles
        are the owner's own words and ride the normal outbound masking; no
        path, no credential and no excerpt ever enters the reply.
        """
        try:
            view = memoryview_mod.collect(self.repo, query=query)
        except Exception:  # noqa: BLE001 — a read model never breaks a command
            return self._t("cmd.memory.unavailable")
        slots = view.get("slots") or []
        if not slots:
            return self._t("cmd.memory.unavailable")
        lines = [self._t("cmd.memory.title")]
        for slot in slots:
            label = str(slot.get("slot") or "?")
            n = len(slot.get("entries") or [])
            if slot.get("available") is False:
                lines.append(self._t("cmd.memory.slotGone", slot=label))
            else:
                lines.append(self._t("cmd.memory.slot", slot=label, n=n))
        if query:
            rows = [e for s in slots for e in (s.get("entries") or [])][:5]
            if rows:
                lines.append(self._t("cmd.memory.matches"))
                for e in rows:
                    lines.append("  · " + str(e.get("title") or "")[:80])
            else:
                lines.append(self._t("cmd.memory.noMatch"))
        lines.append(self._t("cmd.memory.how"))
        return "\n".join(lines)

    def _sessions_command(self, chat_id: int | str, arg: str) -> str:
        """`/sessions` — recent conversations, plus reset/rewind.

        Read-only by default (this chat's turn count and how many sessions are
        archived), and the two writing verbs route onto the commands that
        already exist, so `/sessions reset` IS `/reset`.
        """
        words = arg.strip().split(None, 1)
        sub = words[0].lower() if words else ""
        rest = words[1].strip() if len(words) > 1 else ""
        if sub == "reset":
            return self._command(chat_id, "/reset")
        if sub == "rewind":
            return self._rewind_command(chat_id, rest, None)
        if sub not in ("", "list", "show"):
            return self._t("cmd.sessions.usage")
        try:
            turns = len(visible_session_messages(
                Session(self._session_path(chat_id)).load(),
                directory=self.sessions))
        except (OSError, ValueError):
            turns = 0
        archived = 0
        try:
            archived = sum(1 for _p in
                           (self.sessions / ARCHIVE_DIR).glob("*.jsonl"))
        except OSError:
            archived = 0
        return "\n".join([
            self._t("cmd.sessions.title"),
            self._t("cmd.sessions.this", turns=turns),
            self._t("cmd.sessions.archived", n=archived),
            self._t("cmd.sessions.how"),
            self._t("cmd.sessions.pick")])

    # ------------------------------------- cross-terminal pick-up (car B-4) --
    def _pick_command(self, chat_id: int | str, arg: str,
                      chat_type: str = "") -> str:
        """`/pick` — pick up a conversation from ANOTHER terminal.

        Design authority: docs/design/cross_terminal_continuity_design.md.

            /pick            up to three recent conversations, one button each
            /pick <n>        bridge the n-th row of the list just shown
            /pick <id>       bridge an explicit session id (web, a chat id)

        The bridge COPIES (design D3): the source transcript is opened for
        reading only, so the terminal it belongs to keeps its own thread.
        Only a PRIVATE chat may be the destination (D6): the copied tail may
        hold things said to the dog in private, and a group has other
        readers. A channel route (`<route>:<sender>`, a string key) is
        refused for the same reason — with one line, zero writes.

        Nothing here reads a credential: the module carries user/assistant
        TEXT rows and the receipt sentence. Log lines carry counts and the
        source TERMINAL name only, never a session id or a message."""
        if isinstance(chat_id, str) or (chat_type and chat_type != "private"):
            self.log.write("PICK_REFUSE", f"chat={redact_chat(chat_id)}",
                           "reason=not_private")
            return self._t("pick.privateOnly")
        words = arg.strip().split()
        if not words:
            return self._pick_list(chat_id)
        return self._pick_bridge(chat_id, words[0], via="command")

    def _pick_list(self, chat_id: int | str) -> str:
        """The list face: up to three other owner conversations, newest
        first, plus the buttons. Builds the in-memory fingerprint the
        buttons carry; writes nothing."""
        try:
            rows = continuity_mod.candidates(self.sessions, exclude=str(chat_id),
                                             now=self._now())
        except OSError:
            rows = []
        if not rows:
            self._pick.pop(chat_id, None)
            return self._t("pick.none")
        names = [str(r.get("id") or "") for r in rows]
        fp = menu_model_fp(",".join(names))
        self._pick[chat_id] = {"names": names, "fp": fp}
        lines = [self._t("pick.title"), ""]
        buttons: list[list[dict]] = []
        for i, row in enumerate(rows):
            where = self._pick_where(row)
            age = self._pick_age(self._now() - float(row.get("when") or 0))
            lines.append(self._t("pick.row", n=i + 1, where=where, age=age,
                                 turns=self._pick_turns(row.get("turns")),
                                 preview=row.get("preview") or ""))
            lines.append("")
            buttons.append([{"text": self._t("pick.btn", n=i + 1,
                                              where=where),
                             "callback_data": f"{PICK_CB_PREFIX}:{i}:{fp}"}])
        lines.append(self._t("pick.hint"))
        self._kb = {"inline_keyboard": buttons}
        return "\n".join(lines).strip()

    def _pick_where(self, row: dict) -> str:
        """The episode name a list row / receipt shows. A Telegram source
        names its LAST FOUR digits so two chats never look alike; the console
        needs no id at all."""
        if row.get("terminal") == continuity_mod.CONSOLE:
            return self._t("pick.where.console")
        return self._t("pick.where.telegram",
                       hint=continuity_mod.short_id(row.get("id")))

    def _pick_age(self, seconds: object) -> str:
        unit, n = continuity_mod.age_parts(seconds)
        return self._t("pick.age." + unit, n=n)

    def _pick_turns(self, turns: object) -> str:
        """`12 turns` / `1 turn` — plural-free wording in the packs, and a
        count that is never invented (a non-int reads as 0)."""
        n = turns if isinstance(turns, int) and not isinstance(turns, bool) \
            and turns > 0 else 0
        return self._t("pick.turns.one" if n == 1 else "pick.turns", n=n)

    def _pick_resolve(self, chat_id: int | str, target: str) -> str:
        """`/pick 2` -> the 2nd row of the list THIS chat was last shown;
        anything else is an explicit session id. A stale or absent list
        falls back to a fresh candidates() read, so a restarted service still
        answers `/pick 1` with the newest conversation."""
        names = (self._pick.get(chat_id) or {}).get("names") or []
        if not (isinstance(target, str) and target.isascii()
                and target.isdigit()):
            return target
        idx = int(target)
        if 1 <= idx <= len(names):
            return names[idx - 1]
        try:
            rows = continuity_mod.candidates(self.sessions,
                                             exclude=str(chat_id),
                                             now=self._now())
        except OSError:
            rows = []
        if 1 <= idx <= len(rows):
            return str(rows[idx - 1].get("id") or "")
        return target

    def _pick_reason(self, planned: dict) -> str:
        key = {"same": "pick.self", "not_found": "pick.missing",
               "bad_id": "pick.missing", "nothing_to_carry": "pick.nothing",
               "unavailable": "pick.unavailable",
               "channel": "pick.unsupported",
               "other": "pick.unsupported"}.get(
                   str(planned.get("reason") or ""), "pick.missing")
        return self._t(key)

    def _pick_bridge(self, chat_id: int | str, target: str, *,
                     via: str = "command") -> str:
        """Copy one conversation's tail into THIS chat and answer with the
        receipt. The receipt is also the transcript row (design D5), so the
        model and the owner read the same seam."""
        sid = self._pick_resolve(chat_id, target) if via == "command" \
            else str(target)
        try:
            planned = continuity_mod.plan(self.sessions, sid,
                                          exclude=str(chat_id),
                                          now=self._now())
        except OSError:
            planned = {"ok": False, "reason": "unavailable"}
        if not planned.get("ok"):
            self.log.write("PICK_REFUSE", f"chat={redact_chat(chat_id)}",
                           f"reason={planned.get('reason') or 'unknown'}")
            return self._pick_reason(planned)
        where = self._pick_where(planned)
        age = self._pick_age(planned.get("age_sec"))
        receipt = self._t("pick.done",
                          turns=self._pick_turns(planned.get("turns")),
                          where=where, age=age,
                          preview=planned.get("preview") or "")
        try:
            continuity_mod.apply(self._session_path(chat_id), planned,
                                 receipt, now=self._now())
        except OSError:
            self.log.write("PICK_ERR", f"chat={redact_chat(chat_id)}",
                           "phase=write")
            return self._t("pick.writeFail")
        self.log.write("PICK", f"chat={redact_chat(chat_id)}",
                       f"via={via}",
                       f"from={planned.get('terminal')}",
                       f"rows={planned.get('rows')}",
                       f"turns={planned.get('turns')}")
        return receipt

    def _handle_pick_callback(self, cq_id: str, cid: int, mid: int,
                              msg: dict, data: object) -> None:
        """One pressed /pick button. The list fingerprint must still match
        what this chat was shown; anything else is answered as stale and
        writes NOTHING (a button must never pick whatever moved into that
        slot). On success the pressed message is edited to carry the receipt
        and the keyboard is detached (a one-shot control must not linger)."""
        parsed = parse_pick_callback(data)
        if parsed is None:
            self.log.write("PICK_REJECT", f"chat={redact_chat(cid)}",
                           "reason=bad_callback")
            self._answer(cq_id, self._t("pick.badPick"))
            return
        idx, fp = parsed
        cache = self._pick.get(cid) or {}
        names = cache.get("names") or []
        if not names or cache.get("fp") != fp or not 0 <= idx < len(names):
            self.log.write("PICK_REJECT", f"chat={redact_chat(cid)}",
                           "reason=stale")
            self._answer(cq_id, self._t("pick.badPick"))
            return
        chat = msg.get("chat") if isinstance(msg.get("chat"), dict) else {}
        ctype = chat.get("type") if isinstance(chat.get("type"), str) else ""
        if ctype and ctype != "private":
            self._answer(cq_id, self._t("pick.privateOnly"))
            return
        self._answer(cq_id)
        receipt = self._pick_bridge(cid, names[idx], via="callback")
        self._pick.pop(cid, None)
        prev = msg.get("text") if isinstance(msg.get("text"), str) else ""
        self._menu_edit(cid, mid, (prev + "\n\n" if prev else "") + receipt,
                        None, remove_markup=True)

    def _broker_command(self, verb: str, arg: str) -> str:
        """/approve <id> · /reject <id> — the chat-side signature (car V-2).

        The provenance is Telegram: `handle_update` refuses a non-allowlisted
        sender before `_command` runs, and a message the owner typed cannot be
        forged by the model (it has no way to post through the bot AS the
        owner). `broker.decide(by_human=True)` writes the signed row; the plan
        itself is then decided in this process, because a chat has no second
        click. Order matters and is deliberate: the signature is consumed
        FIRST (single use), so a decision that fails afterwards leaves nothing
        reusable behind.

        Nothing here echoes a credential; the id, the plan name and the
        module's own reason word are the whole vocabulary."""
        from . import broker as broker_mod
        rid = (arg or "").strip().split()[0] if (arg or "").strip() else ""
        if not rid:
            return self._t("cmd.broker.usage")
        # the ledger lives beside the rest of this install's state, so a
        # second profile signs its own requests and never sees these. This is
        # the INTERNAL row (full digest, signature verified): `pending()`
        # hands out a prefix for display, and a prefix cannot be spent.
        row = broker_mod.waiting_row(rid, state_dir=self.state)
        if row is None:
            return self._t("cmd.broker.unknown", id=rid)
        try:
            broker_mod.decide(rid, verb, state_dir=self.state, by_human=True)
        except broker_mod.BrokerError as exc:
            return self._t("cmd.broker.refused", reason=str(exc))
        state = "skipped"
        if verb == "approve":
            try:
                broker_mod.consume(row["kind"], row["ref"], row["digest"],
                                   state_dir=self.state)
            except broker_mod.BrokerError as exc:
                return self._t("cmd.broker.refused", reason=str(exc))
        try:
            state = self._broker_apply(verb, row)
        except Exception as e:  # noqa: BLE001 — one bad row, one honest line
            self.log.write("BROKER_ERR", f"kind={row.get('kind')}",
                           f"err={type(e).__name__}")
            state = "failed"
        key = ("cmd.broker.approved" if verb == "approve"
               else "cmd.broker.rejected")
        return self._t(key, ref=row["ref"], state=self._t("broker.state." + state))

    def _broker_apply(self, verb: str, row: dict) -> str:
        """Hand the owner's answer to the store that owns the plan. Returns a
        closed-vocabulary state word (done | pending | expired | unknown)."""
        kind = str(row.get("kind") or "")
        ref = str(row.get("ref") or "")
        if kind == "exchange-plan":
            from . import exchanges as exmod
            try:
                exmod.plan_decide(ref, verb, decided_by="owner-chat")
            except exmod.ExchangeError as exc:
                return ("unknown" if str(exc).startswith("unknown plan_id")
                        else "pending")
            return "done"
        if kind == "fleet-plan":
            from . import fleetplan as fmod
            plan, err = fmod.decide(ref, verb, str(row.get("digest") or ""))
            if plan is not None:
                return "done"
            if err == "unknown plan id":
                return "unknown"
            return "expired" if "expired" in (err or "") else "pending"
        if kind == "wallet-policy":
            from . import walletpolicy as wpmod
            res = wpmod.owner_decide(ref, verb, actor="telegram")
            if res.get("ok"):
                return "done"
            err = str(res.get("error") or "")
            return "unknown" if "unknown" in err else "pending"
        return "unknown"

    def _peer_command(self, chat_id: int | str, arg: str,
                      thread_id: int | None = None) -> str:
        """`/peer` — cross-instance federation from the chat (car F, F3).

        Three sub-commands, each with exactly one job:

            /peer                     list my peers (read only)
            /peer add <invitation>    paste ONE aidog:v1:pair line
            /peer say <prefix> <text> send one message to ONE peer
            /peer qr                  my pairing line as a photo (car F5)
            /peer envelope <id> <text>  seal it and send the .aidog as a file
            /peer save <id> <text>      seal it into the outbox (carry it
                                        yourself)

        `qr` renders the invitation LOCALLY (`mycore.qr`, no QR service) and
        sends the image with the line as its caption, so a phone on the other
        side can scan it and a desktop can copy the caption. It writes
        nothing; without an identity it says so instead of inventing one.

        `list` writes nothing. `add` appends one peer row through the ONE
        settings writer (the console card and this command share it), so the
        next FRIENDS read opens the listener. `say` is the owner's own
        action — the agent has no path to it (design D5) — and a failure
        answers with the module's own reason WORD (connect / handshake /
        identity / off / unknown_peer / no_host / seal). A peer is named by
        the first 8 characters of its address body in this chat: short
        enough to type, never ambiguous (an ambiguous prefix is refused).
        No branch echoes a key, a message body or an invitation value."""
        from . import federation as fedmod
        from . import fedlink
        doc = self._settings_doc()
        block = fedmod.settings_block(doc)
        parts = (arg or "").strip().split(None, 1)
        sub = parts[0].lower() if parts else "list"
        rest = parts[1].strip() if len(parts) > 1 else ""

        def short(addr: str) -> str:
            return str(addr or "")[len(fedmod.ADDRESS_PREFIX):][:8]

        if sub in ("list", "") and not rest:
            rows = block.get("peers") or []
            if not rows:
                return self._t("cmd.peer.none")
            state = self._t("cmd.peer.state.on" if block.get("enabled")
                            else "cmd.peer.state.off")
            lines = [self._t("cmd.peer.title", state=state, n=len(rows))]
            for row in rows:
                summary = fedlink.thread_summary(fedmod.state_dir(),
                                                 str(row.get("addr") or ""))
                lines.append(self._t(
                    "cmd.peer.row",
                    name=str(row.get("name") or short(row.get("addr") or "")),
                    addr=short(row.get("addr") or ""),
                    policy=str(row.get("policy") or "manual"),
                    n=summary["rows"]))
            lines.append(self._t("cmd.peer.help"))
            return "\n".join(lines)
        if sub == "qr":
            mine = fedmod.load_identity()
            if mine is None:
                return self._t("cmd.peer.qrNoId")
            try:
                line = fedmod.invite(
                    mine, block.get("my_name") or fedmod.DEFAULT_MY_NAME,
                    block.get("advertise_host") or "")
            except fedmod.FedError:
                return self._t("cmd.peer.qrNoId")
            from . import qr as qrmod
            try:
                image = qrmod.png(qrmod.encode(line), scale=8)
            except qrmod.QrError as e:
                # too long for a symbol: the pasteable line is the fallback,
                # and the refusal names itself (never a half-drawn code)
                return self._t("cmd.peer.qrFail", reason=str(e) or "refused",
                               line=line)
            if self.dry_run:
                self.log.write("DRYRUN_SEND_PHOTO",
                               f"chat={redact_chat(chat_id)}",
                               f"name=peer-qr bytes={len(image)}")
                return self._t("cmd.peer.qrDry", bytes=len(image))
            try:
                self.tg.send_photo(chat_id, image, caption=line,
                                   thread_id=thread_id)
            except Exception as e:  # noqa: BLE001 — a photo never kills the loop
                self.log.write("SEND_PHOTO_FAIL",
                               f"chat={redact_chat(chat_id)}",
                               "name=peer-qr",
                               f"err={type(e).__name__}")
                return self._t("cmd.peer.qrSend", reason=type(e).__name__)
            self.log.write("PEER_QR", f"chat={redact_chat(chat_id)}",
                           f"bytes={len(image)}")
            return ""                       # the caption IS the answer
        if sub == "add":
            try:
                info = fedmod.parse_invitation(rest)
            except fedmod.FedError as e:
                # the message names a FIELD, never the pasted value
                return self._t("cmd.peer.addErr", reason=str(e)[:80])
            mine = fedmod.load_identity()
            if mine is not None and info["addr"] == mine["address"]:
                return self._t("cmd.peer.addSelf")
            if fedmod.peer_row(block, info["addr"]) is not None:
                return self._t("cmd.peer.addDupe")
            rows = list(block.get("peers") or [])
            if len(rows) >= fedmod.PEERS_MAX:
                return self._t("cmd.peer.addFull", n=fedmod.PEERS_MAX)
            rows.append({"addr": info["addr"], "name": info["name"],
                         "policy": "manual", "host": info["host"],
                         "added": int(self._now()),
                         # the PUBLIC half, so a courier letter can be sealed
                         # offline; re-checked against the address on read
                         "key": fedmod.peer_key_text(info["public"])})
            try:
                self._write_settings_partition("federation",
                                               dict(block, peers=rows))
            except OSError:
                return self._t("cmd.peer.saveErr")
            self.log.write("PEER_ADD", f"chat={redact_chat(chat_id)}",
                           f"prefix={short(info['addr'])}")
            return self._t("cmd.peer.added", name=info["name"],
                           addr=short(info["addr"]))
        if sub == "say":
            bits = rest.split(None, 1)
            if len(bits) < 2 or not bits[1].strip():
                return self._t("cmd.peer.help")
            prefix, text = bits[0], bits[1].strip()
            rows = [r for r in (block.get("peers") or [])
                    if short(r.get("addr") or "") == prefix]
            if not rows:
                return self._t("cmd.peer.unknown")
            if len(rows) > 1:
                return self._t("cmd.peer.ambig")
            row = rows[0]
            if len(text) > int(block.get("max_message_chars")
                               or fedmod.TEXT_MAX_CHARS):
                return self._t("cmd.peer.tooLong",
                               n=int(block.get("max_message_chars")
                                     or fedmod.TEXT_MAX_CHARS))
            result = fedlink.dial(fedmod.load_identity(), block,
                                  str(row.get("addr") or ""), text,
                                  max_chars=block.get("max_message_chars"))
            self.log.write("PEER_SAY", f"chat={redact_chat(chat_id)}",
                           f"prefix={prefix} ok={int(bool(result.get('ok')))} "
                           f"reason={result.get('reason') or '-'}")
            if result.get("ok"):
                return self._t("cmd.peer.sayOk", name=row.get("name") or prefix)
            return self._t("cmd.peer.sayErr",
                           reason=str(result.get("reason") or "?"))
        if sub in ("envelope", "save"):
            # Car F4 (2026-12-10): the COURIER legs. Neither side has to be
            # reachable at the same moment — the message becomes one sealed
            # `.aidog` file that travels through a channel the owner already
            # trusts. `envelope` hands that file to Telegram (the chat that
            # is already open); `save` only writes it into the outbox and
            # says where, for a stick / an email / a carrier pigeon.
            bits = rest.split(None, 1)
            if len(bits) < 2 or not bits[1].strip():
                return self._t("cmd.peer.help")
            prefix, text = bits[0], bits[1].strip()
            rows = [r for r in (block.get("peers") or [])
                    if short(r.get("addr") or "") == prefix]
            if not rows:
                return self._t("cmd.peer.unknown")
            if len(rows) > 1:
                return self._t("cmd.peer.ambig")
            row = rows[0]
            from . import courier as couriermod
            gate = (couriermod.telegram_allowed(block) if sub == "envelope"
                    else couriermod.file_allowed(block))
            if gate:
                return self._t("cmd.peer.envErr",
                               reason=self._courier_word(gate))
            sealed = couriermod.save_for_peer(
                block, str(row.get("addr") or ""), text)
            self.log.write("PEER_ENVELOPE", f"chat={redact_chat(chat_id)}",
                           f"prefix={prefix}",
                           f"ok={int(bool(sealed.get('ok')))}",
                           f"reason={sealed.get('reason') or '-'}",
                           f"bytes={sealed.get('bytes') or 0}")
            if not sealed.get("ok"):
                return self._t("cmd.peer.envErr",
                               reason=self._courier_word(sealed.get("reason")))
            if sub == "save":
                return self._t("cmd.peer.envSaveOk",
                               name=sealed.get("name") or "",
                               bytes=sealed.get("bytes") or 0,
                               path=sealed.get("path") or "")
            if self.dry_run:
                self.log.write("DRYRUN_SEND_DOC",
                               f"chat={redact_chat(chat_id)}",
                               "name=peer-envelope",
                               f"bytes={sealed.get('bytes') or 0}")
                return self._t("cmd.peer.envDry",
                               bytes=sealed.get("bytes") or 0)
            caption = self._t(
                "cmd.peer.envCaption",
                name=str(row.get("name") or prefix),
                addr=short(str(row.get("addr") or "")))
            try:
                self.tg.send_document(chat_id, sealed.get("path") or "",
                                      filename=sealed.get("name") or "",
                                      caption=caption, thread_id=thread_id)
            except Exception as e:  # noqa: BLE001 — a file never kills the loop
                self.log.write("SEND_DOC_FAIL",
                               f"chat={redact_chat(chat_id)}",
                               "name=peer-envelope",
                               f"err={type(e).__name__}")
                return self._t("cmd.peer.envSend", reason=type(e).__name__,
                               path=sealed.get("path") or "")
            self.log.write("PEER_ENVELOPE_SENT",
                           f"chat={redact_chat(chat_id)}",
                           f"prefix={prefix}",
                           f"bytes={sealed.get('bytes') or 0}")
            return self._t("cmd.peer.envOk",
                           name=str(row.get("name") or prefix),
                           bytes=sealed.get("bytes") or 0)
        return self._t("cmd.peer.help")

    def _courier_word(self, word: object) -> str:
        """One courier refusal rendered as a sentence, keeping the module's
        own word visible (a novice reads the sentence, a bug report needs the
        word). An unknown word falls back to itself and never to a blank."""
        key = str(word or "?").strip()
        text = self._t(f"courier.word.{key}")
        return text if text and text != f"courier.word.{key}" else key

    def _voice_command(self, chat_id: int | str, arg: str) -> str:
        """`/voice` — who the dog sounds like (car N-D, voice_cast_design 2.4).

        No argument = READ ONLY: the active persona, its tone, the style line
        the persona adds to the reply wording, whether the speech engine is
        installed, and how to change any of it. It never writes.

            /voice <persona>        switch persona (tone falls back to that
                                    persona's first tone and SAYS so)
            /voice cast <persona>   the explicit long form
            /voice tone <tone>      switch tone (an illegal name lists the
                                    legal set — the input is never echoed)
            /voice custom           show the custom persona (configured in the
                                    console CONVERSATION card)

        Every write goes through `_voice_write` (the ONE partition gate) and
        logs the persona/tone NAMES only.
        """
        cfg, _err = self._conversation_cfg()
        words = arg.strip().split()
        if not words:
            return self._voice_view(cfg)
        sub = words[0].lower()
        rest = " ".join(words[1:]).strip()
        if sub == "tone":
            want = rest.lower()
            legal = voicecast.tones_for(cfg["cast"])
            if want not in legal:
                # the refusal lists what IS legal for the ACTIVE persona and
                # never repeats what was typed (a tone name is not a secret,
                # but an echo is an oracle — the repo rule for every refusal)
                self.log.write("VOICE_SET_ERR", f"chat={redact_chat(chat_id)}",
                               "err=unknown_tone", "via=voice")
                return self._t("cmd.voice.toneUnknown",
                               cast=self._cast_label(cfg["cast"]),
                               tones=", ".join(self._tone_label(t)
                                               for t in legal))
            ok, new = self._voice_write(chat_id, tone=want, via="voice")
            if not ok:
                return self._t("cmd.voice.save_err")
            return self._t("cmd.voice.set", cast=self._cast_label(new["cast"]),
                           tone=self._tone_label(new["tone"]))
        if sub == "custom":
            return self._t("cmd.voice.custom",
                           rate=cfg["custom"].get("rate", 0),
                           pitch=cfg["custom"].get("pitch", 0),
                           volume=cfg["custom"].get("volume", 0),
                           habit=(cfg["custom"].get("habit") or ""),
                           cast=self._cast_label(cfg["cast"]))
        want = (rest if sub == "cast" and rest else arg.strip()).lower()
        ids = voicecast.CAST_IDS + ("custom",)
        if want not in ids:
            self.log.write("VOICE_SET_ERR", f"chat={redact_chat(chat_id)}",
                           "err=unknown_cast", "via=voice")
            return self._t("cmd.voice.castUnknown",
                           casts=", ".join(self._cast_label(c) for c in ids))
        tones = voicecast.tones_for(want)
        tone = cfg["tone"] if cfg["tone"] in tones else tones[0]
        ok, new = self._voice_write(chat_id, cast=want, tone=tone, via="voice")
        if not ok:
            return self._t("cmd.voice.save_err")
        if tone != cfg["tone"]:
            # the tone that came with the previous persona is not part of this
            # one: say which tone landed instead of pretending nothing moved
            return self._t("cmd.voice.setFallback",
                           cast=self._cast_label(new["cast"]),
                           tone=self._tone_label(new["tone"]),
                           old=self._tone_label(cfg["tone"]))
        return self._t("cmd.voice.set", cast=self._cast_label(new["cast"]),
                       tone=self._tone_label(new["tone"]))

    def _voice_view(self, cfg: dict) -> str:
        """The read-only `/voice` answer (no write, no voice id)."""
        try:
            engine = shutil.which("edge-tts")
        except (OSError, AttributeError):
            engine = None
        style = voicecast.style_line(cfg["cast"], cfg.get("custom"))
        ids = voicecast.CAST_IDS + ("custom",)
        lines = [
            self._t("cmd.voice.title"),
            self._t("cmd.voice.castLine", cast=self._cast_label(cfg["cast"])),
            self._t("cmd.voice.toneLine", tone=self._tone_label(cfg["tone"])),
            self._t("cmd.voice.styleLine",
                   style=style or self._t("cmd.voice.noStyle")),
            self._t("cmd.voice.engineOn" if engine
                   else "cmd.voice.engineOff"),
            self._t("cmd.voice.howCasts",
                   casts=", ".join(self._cast_label(c) for c in ids)),
            self._t("cmd.voice.howTones",
                   tones=", ".join(self._tone_label(t)
                                   for t in voicecast.tones_for(cfg["cast"]))),
        ]
        return "\n".join(lines)

    def _forget_command(self, chat_id: int | str, arg: str) -> str:
        """`/forget` — the owner-facing forget control (the chat half).

        SAFETY: this branch lives in the SERVICE COMMAND LAYER, which
        answers BEFORE the model pipeline — so the model can never trigger a
        forget, and no tool is registered for it. Only an allowlisted
        sender reaches it at all: the allowlist gate runs before every
        command, and this adds no second, weaker gate.

        A forget RECORDS A TOMBSTONE (mycore.memforget) — it deletes
        nothing: the source stays in its file and only leaves ACTIVE
        memory. The answer says so (D10).

        The pending confirmation lives in the per-profile state root, never
        in a tracked file; the reply never carries an entry body, an
        excerpt, a path or a credential."""
        try:
            return forgetcmd.handle(chat_id, arg, t=self._t, repo=self.repo,
                                     state=self.state, now=self._now)
        except Exception as e:  # noqa: BLE001 — a bad command never kills the loop
            self.log.write("FORGET_ERR", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            return self._t("cmd.forget.fail")

    def _fleet_command(self, arg: str) -> str:
        """`/fleet` — read-only summary of recent clone fleets."""
        if arg.strip().lower() not in ("", "status"):
            return self._t("cmd.fleet.usage")
        try:
            rows = fleet_mod.summary()
        except Exception:  # noqa: BLE001 — report an honest empty board
            return self._t("fleet.unavailable")
        if not rows.get("fleets"):
            return self._t("cmd.fleet.empty")
        out = []
        for item in rows["fleets"][:5]:
            clones = item.get("clones") or []
            ok = sum(1 for c in clones if not c.get("failed"))
            failed = len(clones) - ok
            known = bool(clones) and all(c.get("usage_complete") is True
                                         for c in clones)
            total = 0
            if known:
                for c in clones:
                    total += int(c.get("in_tok") or 0) + int(c.get("out_tok") or 0)
            tokens = fleet_mod._token_text(total) if known else "?"
            out.append(self._t("cmd.fleet.line", fleet=item.get("id", ""),
                               clones=len(clones), ok=ok, failed=failed,
                               tokens=tokens))
        return "\n".join(out)

    def _sniff_command(self, chat_id: int | str, arg: str) -> str:
        """`/sniff` — the SNIFF board's reopen surface in any chat session.

        No argument = status (on/off, paused, last sweep). `run` = turn the
        board back on and sweep now (the same two writes the console's
        RESUME+SWEEP pair performs, persisted so it survives a restart).
        `pause` = deliberate off. The board is read-only by construction, so
        no branch here can actuate anything."""
        action = arg.strip().lower()
        if action not in ("", "run", "pause", "status"):
            return self._t("cmd.sniff.usage")
        try:
            block = sniff.settings_block(self.repo)
            cfg = sniff.parse_config(block, strict_rules=False)
        except Exception:  # noqa: BLE001 — a hand-edited block is not a crash
            return self._t("cmd.sniff.bad")
        if action in ("", "status"):
            state = sniff.load_state()
            last = float(state.get("last_swept") or 0.0)
            when = (self._t("cmd.sniff.never") if not last else
                    fmt_uptime(self._now() - last) + " ago")
            mode = (self._t("cmd.sniff.off") if not cfg["enabled"] else
                    self._t("cmd.sniff.paused") if cfg["pause"] else
                    self._t("cmd.sniff.on"))
            return self._t("cmd.sniff.status", mode=mode,
                           sources=len(cfg["sources"]),
                           rules=len(cfg["rules"]), when=when)
        target = {"enabled": action != "pause",
                  "pause": action == "pause"}
        if action == "run":
            target = {"enabled": True, "pause": False}
        block = dict(block)
        block.update(target)
        try:
            sniff.parse_config(block, strict_rules=False)
            self._write_settings_partition("sniff", block)
        except Exception as e:  # noqa: BLE001
            self.log.write("SNIFF_SET_ERR", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            return self._t("cmd.sniff.save_err")
        self.log.write("SNIFF_SET", f"chat={redact_chat(chat_id)}",
                       f"action={action}")
        if action == "pause":
            return self._t("cmd.sniff.pausedText")
        try:
            report = sniff.tick(now=self._now(), block=block, force=True)
        except Exception as e:  # noqa: BLE001
            self.log.write("SNIFF_ERR", f"err={type(e).__name__}")
            return self._t("cmd.sniff.save_err")
        if report.get("skipped"):
            return self._t("cmd.sniff.skipped", s=str(report["skipped"]))
        if report.get("error"):
            return self._t("cmd.sniff.err")
        return self._t("cmd.sniff.ran", n=int(report.get("findings_new") or 0),
                       sources=len(report.get("sources") or {}))

    def _version_command(self) -> str:
        """`/version` — installed vs latest, honest when the check fails.
        User-initiated → a fresh PAT-backed manifest read (no cache); a
        successful "update available" answer also consumes any staged
        notice so the next message does not repeat what was just shown."""
        try:
            mod = _load_update_mod(self.repo)
            installed = mod.installed_version()
        except Exception as e:  # noqa: BLE001
            return self._t("cmd.version.unknown", installed="?",
                           err=type(e).__name__)
        try:
            latest = str(mod.fetch_manifest().get("version") or "0.0.0")
        except Exception as e:  # noqa: BLE001
            return self._t("cmd.version.unknown", installed=installed,
                           err=type(e).__name__)
        if mod.newer(latest, installed):
            try:
                path = self.state / "release_notice.json"
                st = json.loads(path.read_text(encoding="utf-8")) or {}
                if st.get("pending") == latest:
                    st["notified"] = latest
                    st.pop("pending", None)
                    path.write_text(json.dumps(st), encoding="utf-8")
            except (OSError, ValueError):
                pass
            return self._t("cmd.version.update", installed=installed,
                           latest=latest)
        return self._t("cmd.version.ok", installed=installed)

    def _lang_command(self, chat_id: int | str, arg: str) -> str:
        """`/lang` (show) and `/lang <code>` (switch, persisted service-wide).

        Only discovered packs are switchable — an unknown code changes
        nothing and answers with the honest available list (fail-closed).
        """
        codes = ", ".join(i18n.languages())
        if not arg:
            return self._t("cmd.lang.show", lang=self.lang, codes=codes)
        code = arg.strip().lower()
        if not i18n.has_lang(code):
            return self._t("cmd.lang.bad", codes=codes)
        if self._set_lang(code, chat_id) != "ok":
            return self._t("cmd.lang.save_err")
        return self._t("cmd.lang.set", lang=code)

    def _set_lang(self, code: str, chat_id: int | str) -> str:
        """Switch the service reply language: "ok" | "bad" | "err".

        One implementation for both entry points (/lang and the menu button).
        `lang.json` is the bot's ONE store, written atomically (a temp file
        replaced into place, so a symlinked or half-written file can never be
        truncated in place). The console does not read this file through a
        write: it PROJECTS it (web/server.py: service_reply_language), which
        is what keeps the two surfaces in one language without either side
        rewriting the other's document. The other direction — a console pick
        reaching this bot — writes THIS same file (web/server.py:
        _mirror_lang_to_service), and the running service picks it up on the
        next inbound update (_refresh_lang).
        """
        if not i18n.has_lang(code):
            return "bad"
        if not self._write_lang_file(code):
            self.log.write("LANG_SET_ERR", f"chat={redact_chat(chat_id)}",
                           "err=write_failed")
            return "err"
        self.lang = code
        self.log.write("LANG_SET", f"chat={redact_chat(chat_id)}",
                       f"lang={code}")
        return "ok"

    def _lang_file_path(self) -> Path:
        return self.state / LANG_FILE_NAME

    def _write_lang_file(self, code: str) -> bool:
        """Atomic lang.json write (shared by /lang and the menu button).

        The temp file is created EXCLUSIVELY with a random name in the same
        directory (never a predictable `*.tmp-<pid>`): two writers in one
        process can never share it, and a pre-seeded link with that name can
        never be followed instead of replaced.
        """
        import tempfile
        target = self._lang_file_path()
        try:
            self.state.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=str(self.state), prefix=".lang-",
                                       suffix=".tmp")
            try:
                with os.fdopen(fd, "w", encoding="utf-8") as fh:
                    fh.write(json.dumps({"lang": code}) + "\n")
                os.replace(tmp, target)
            except OSError:
                try:
                    os.unlink(tmp)
                except OSError:
                    pass
                raise
            return True
        except OSError:
            return False

    def _refresh_lang(self) -> None:
        """Follow a language written by the CONSOLE while this process runs.

        One stat per inbound update (the file is tiny and the write is rare);
        the pack is re-read only when the fingerprint changed. Fail-soft: a
        missing/garbage/unknown file keeps the current language and is logged
        once — a settings write from the console must never break a turn.
        """
        target = self._lang_file_path()
        try:
            st = target.stat()
        except OSError:
            self._lang_sig = None
            return
        sig = (st.st_mtime_ns, st.st_size)
        if sig == self._lang_sig:
            return
        self._lang_sig = sig
        code = read_lang_file(target)
        if not code or code == self.lang:
            return
        self.lang = code
        self.log.write("LANG_RELOAD", f"lang={code}")

    # ---------------------------------------------------------- evolution ---
    def _rel_path(self, path: object) -> str:
        """Repo-relative POSIX path for chat replies (machine paths never
        appear in a reply — observation scrubbing rule)."""
        p = Path(str(path))
        try:
            return p.resolve().relative_to(self.repo.resolve()).as_posix()
        except (OSError, ValueError):
            return p.name

    def _rule_labels(self, rules: list[str]) -> str:
        return ", ".join(i18n.fmt(self.lang, f"rule.{r}", r) for r in rules)

    def _wd(self, value: object) -> str:
        """Weekday code -> localized name (wd.mon..wd.sun; unknown value
        passes through untouched so an odd config still reads honestly)."""
        raw = str(value)
        return i18n.fmt(self.lang, "wd." + raw, raw)

    def _evolution_cfg(self) -> dict:
        """Effective evolution settings (fail-closed: absent/invalid = off)."""
        try:
            doc = json.loads(pp.settings_path(self.repo).read_text(
                encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        return evolution.evolution_settings(doc if isinstance(doc, dict) else {})

    def _evo_state_path(self) -> Path:
        return self.state / evolution.STATE_FILE_NAME

    def _learn_command(self, arg: str) -> str:
        """`/learn memory <text>` and `/learn skill <slug> :: <desc> :: <body>`.
        Everything runs through the evolution gate — no write without lint +
        pre-screen, no log line for a reject (service.log carries that)."""
        usage = self._t("cmd.learn.usage")
        words = arg.strip().split(None, 1)
        if not words:
            return usage
        kind = words[0].lower()
        rest = words[1].strip() if len(words) > 1 else ""
        if kind == "memory":
            if not rest:
                return usage
            res = evolution.learn_memory(rest, repo=self.repo)
        elif kind == "skill":
            segs = rest.split("::", 2)
            if len(segs) < 3 or not all(s.strip() for s in segs):
                return usage
            res = evolution.learn_skill(segs[0].strip(), segs[1].strip(),
                                        segs[2].strip(), repo=self.repo)
        else:
            return usage
        if not res.ok:
            self.log.write("LEARN_REJECT", f"kind={kind}",
                           "rules=" + ",".join(res.errors))
            return self._t("cmd.learn.rejected",
                           details=self._rule_labels(res.errors))
        self.log.write("LEARN_OK", f"kind={kind}",
                       f"path={self._rel_path(res.path)}")
        key = "cmd.learn.ok_mem" if kind == "memory" else "cmd.learn.ok_skill"
        msg = self._t(key, path=self._rel_path(res.path))
        if res.prescreen:
            msg += "\n" + self._t("cmd.learn.prescreen",
                                  notes="; ".join(res.prescreen))
        return msg

    def _reflect_command(self, arg: str) -> str:
        """`/reflect [daily|weekly|monthly]` — explicit trigger, same code
        path as the cron leg (the window key is marked done either way)."""
        period = (arg.strip() or "daily").lower()
        if period not in evolution.PERIODS:
            return self._t("cmd.reflect.bad")
        try:
            res = evolution.reflect(period, now=self._now(), repo=self.repo,
                                     state_path=self._evo_state_path())
        except (OSError, ValueError):
            self.log.write("REFLECT_ERR", f"period={period}",
                           "trigger=command")
            return self._t("cmd.reflect.fail")
        self.log.write("REFLECT", f"period={period}",
                       f"created={int(res.created)}", f"file={res.path.name}",
                       "trigger=command")
        if res.created:
            return self._t("cmd.reflect.ok", period=period,
                           path=self._rel_path(res.path),
                           skills=len(res.facts.get("skills") or []),
                           entries=sum((res.facts.get("entries") or {}).values()))
        return self._t("cmd.reflect.exists", period=period,
                       path=self._rel_path(res.path))

    def _evolution_command(self) -> str:
        """`/evolution` — loop status (observed facts only)."""
        cfg = self._evolution_cfg()
        sp = self._evo_state_path()
        st = evolution.load_state(sp)
        summ = evolution.status_summary(repo=self.repo, cfg=cfg,
                                        state_path=sp, now=self._now())
        onoff = self._t("common.on") if cfg.get("enabled") else self._t("common.off")
        lines = [self._t("cmd.evolution.head", enabled=onoff,
                         daily_at=cfg["daily_at"],
                         weekly_day=self._wd(cfg["weekly_day"]),
                         monthly_day=cfg["monthly_day"])]
        if summ.get("due_now"):
            lines.append(self._t("cmd.evolution.due",
                                 periods=", ".join(summ["due_now"])))
        runs = " ".join(f"{p}={st.get(p) or '-'}" for p in evolution.PERIODS)
        lines.append(self._t("cmd.evolution.last", runs=runs))
        lines.append(self._t("cmd.evolution.counts",
                             skills=summ["skills"],
                             learned=f"{summ['learned_bytes']} B",
                             entries=summ["log_entries"],
                             drafts=len(summ["drafts"])))
        tail = summ["log_tail"][-5:]
        if tail:
            lines.append(self._t("cmd.evolution.log"))
            lines += [f"  {e['ts'][:16]} {e['kind']} {e['summary']}"
                      for e in tail]
        else:
            lines.append(self._t("cmd.evolution.log_empty"))
        return "\n".join(lines)

    def _maybe_reflect(self) -> None:
        """Evolution cron leg (dual-driven loop, design differentiation #3): evaluation is
        throttled to REFLECT_CHECK_SEC; off unless evolution.enabled (fail
        closed); each reflect() marks its window, so a period fires once per
        window — with catch-up after downtime."""
        nowt = self._now()
        if nowt - self._reflect_check < REFLECT_CHECK_SEC:
            return
        self._reflect_check = nowt
        # Car 7 (D11): the pause switch holds every automatic leg (owner's
        # kill switch); the budget never silences the reflection loop.
        ok, code, ctx = self._gate(turns=False)
        self._leash_hold("reflect", "" if ok else code, ctx)
        if not ok:
            return
        try:
            cfg = self._evolution_cfg()
            if not cfg.get("enabled"):
                return
            sp = self._evo_state_path()
            due = evolution.is_due(cfg, nowt, evolution.load_state(sp))
            for period in due:
                res = evolution.reflect(period, now=nowt, repo=self.repo,
                                        state_path=sp)
                self.log.write("REFLECT", f"period={period}",
                               f"created={int(res.created)}",
                               f"file={res.path.name}", "trigger=cron")
        except Exception as e:  # noqa: BLE001 — a reflect failure never kills the loop
            self.log.write("REFLECT_ERR", f"err={type(e).__name__}")

    def _maybe_sweep_fleets(self) -> None:
        """Car A-2: resolve clone rows whose owning process is gone.

        The startup reconciliation only runs when the SERVICE restarts, but a
        console-only restart (or a hard kill) can cut a run off just as well,
        and the board then shows it `running` forever. An ownership-aware
        sweep every FLEET_SWEEP_SEC closes that: a row whose recorded pid is
        still alive is skipped, so the service never ends its own live work.
        Fail-soft (one sanitized line), pause-aware (an automatic
        non-essential leg), and free when the ledger is inactive."""
        nowt = self._now()
        if nowt - self._fleet_sweep < FLEET_SWEEP_SEC:
            return
        self._fleet_sweep = nowt
        ok, code, ctx = self._gate(turns=False)
        self._leash_hold("fleet_sweep", "" if ok else code, ctx)
        if not ok:
            return
        try:
            cut_off = fleet_mod.resolve_interrupted(now=nowt)
        except Exception as e:  # noqa: BLE001 — a sweep never kills the loop
            self.log.write("FLEET_INTERRUPT_ERR", f"err={type(e).__name__}")
            return
        if cut_off:
            self.log.write("FLEET_INTERRUPTED", f"n={len(cut_off)}",
                           "runs=" + ",".join(
                               f"{r.get('fleet')}.{r.get('clone')}"
                               f":{r.get('task_digest')}"
                               for r in cut_off[:8]))

    def _maybe_ledger(self) -> None:
        """D2 ledger leg: one anonymous usage report per UTC day (owner
        collect-by-default ruling, docs/design/usage_ledger_design.md).
        Throttled to ledger.CHECK_SEC, holds with the car-7 pause switch
        (an automatic non-essential leg), and every failure is one log line —
        a reporting problem must never kill the loop or the turn."""
        nowt = self._now()
        if nowt - self._ledger_check < ledger_mod.CHECK_SEC:
            return
        self._ledger_check = nowt
        ok, code, ctx = self._gate(turns=False)
        self._leash_hold("ledger", "" if ok else code, ctx)
        if not ok:
            return
        try:
            if ledger_mod.maybe_report(self._settings_doc(), self.state,
                                       now=nowt):
                self.log.write("LEDGER", "sent=1")
        except Exception as e:  # noqa: BLE001 — a report failure never kills the loop
            self.log.write("LEDGER_ERR", f"err={type(e).__name__}")

    def _maybe_release_check(self, *, once: bool = False) -> None:
        """Car G (owner ask #7): at most ONE network version check per UTC
        day, run from the idle loop — it stages a pending notice for the
        user's next message instead of messaging out of the blue. `--once`
        tooling runs skip it (a one-shot E2E process must never wait on
        egress). Every failure is one log word; the day is marked either
        way, so a dead network retries tomorrow, not every message."""
        if once:
            return
        path = self.state / "release_notice.json"
        try:
            st = json.loads(path.read_text(encoding="utf-8")) or {}
        except (OSError, ValueError):
            st = {}
        day = time.strftime("%Y-%m-%d", time.gmtime(self._now()))
        if st.get("day") == day:
            return
        st["day"] = day
        try:
            mod = _load_update_mod(self.repo)
            installed = mod.installed_version()
            latest = str(mod.fetch_manifest().get("version") or "0.0.0")
            if mod.newer(latest, installed):
                if st.get("notified") != latest:
                    st["pending"] = latest
                    st["installed"] = installed
            else:
                st.pop("pending", None)      # already on it (or rolled back)
        except Exception as e:  # noqa: BLE001 — a failed check never kills the loop
            self.log.write("RELEASE_ERR", f"err={type(e).__name__}")
        try:
            path.write_text(json.dumps(st), encoding="utf-8")
        except OSError:
            pass                            # read-only state dir: no notice, no crash

    def _take_release_note(self) -> str:
        """Consume the staged release notice — file reads only, zero network,
        never raises. Mark-first (ledger/mission philosophy): the state write
        lands BEFORE the text leaves this frame, so a crash between them
        loses one notice, never duplicates it. An already-upgraded install
        (pending == VERSION on disk) just clears the stale pending."""
        path = self.state / "release_notice.json"
        try:
            st = json.loads(path.read_text(encoding="utf-8")) or {}
            pending = str(st.get("pending") or "")
            if not pending:
                return ""
            try:
                installed_now = (self.repo / "VERSION").read_text().strip()
            except OSError:
                installed_now = str(st.get("installed") or "")
            if pending == installed_now:
                st.pop("pending", None)
                path.write_text(json.dumps(st), encoding="utf-8")
                return ""
            st["notified"] = pending
            st["pending"] = ""
            path.write_text(json.dumps(st), encoding="utf-8")
            return self._t("cmd.update.note", latest=pending,
                           installed=installed_now)
        except Exception:  # noqa: BLE001 — a notice must never break a reply
            return ""

    def _maybe_auto_update(self, *, once: bool = False) -> None:
        """G2 scheduled auto-apply: at most ONE `aidog_update.py apply` per
        UTC day, and only when mycore.update.auto_apply is explicitly true
        (fail-closed: absent/garbage/off = never — the shipped default is
        OFF). Throttled like the ledger leg, holds with the car-7 pause
        switch, marks the day BEFORE running (a crash mid-apply waits for
        tomorrow, never retries in a loop), and every outcome is one log
        line — a failure never raises into the turn."""
        if once:
            return
        nowt = self._now()
        if nowt - self._auto_update_check < AUTO_UPDATE_CHECK_SEC:
            return
        self._auto_update_check = nowt
        try:
            mc = self._settings_doc().get("mycore")
            upd = mc.get("update") if isinstance(mc, dict) else None
            if not (isinstance(upd, dict) and upd.get("auto_apply") is True):
                return                      # default OFF: fail-closed no-op
            ok, code, ctx = self._gate(turns=False)
            self._leash_hold("autoupdate", "" if ok else code, ctx)
            if not ok:
                return
            path = self.state / "auto_update.json"
            try:
                st = json.loads(path.read_text(encoding="utf-8")) or {}
            except (OSError, ValueError):
                st = {}
            day = time.strftime("%Y-%m-%d", time.gmtime(nowt))
            if st.get("day") == day:
                return
            st["day"] = day
            path.write_text(json.dumps(st), encoding="utf-8")   # mark first
            mod = _load_update_mod(self.repo)
            rc = mod.apply()
            self.log.write("AUTOUPDATE", f"rc={rc}")
        except Exception as e:  # noqa: BLE001 — an apply failure never kills the loop
            self.log.write("AUTOUPDATE_ERR", f"err={type(e).__name__}")

    def _cron_command(self, chat_id: int | str, arg: str) -> str:
        """`/cron` (list) · `/cron add [kind] <spec> :: <text>` ·
        `/cron del <id>` · car C1 (A-3): `/cron pause|resume <id>` ·
        `/cron run <id>` · `/cron catchup <id> on|off`.

        The structured leg of the dual-driven scheduler (the model `cron`
        tool shares this grammar and registry). Creation stamps the origin
        chat so a fired job knows where to answer. `run` sets the queued
        flag and NUDGES the fire leg in-process (same process — the run
        goes through one execution path with the tick, no drift); the reply
        is honest about the outcome: ran, queued (other process), or held."""
        words = arg.strip().split(None, 1)
        sub = (words[0].lower() if words else "list")
        rest = words[1].strip() if len(words) > 1 else ""
        path = self.state / scheduler.STATE_FILE_NAME
        if sub in ("list", "ls"):
            try:
                jobs = scheduler.load_jobs(path)
            except OSError:
                return self._t("cmd.cron.fail")
            if not jobs:
                return self._t("cmd.cron.empty")
            now = self._now()
            lines = [self._t("cmd.cron.list_head", n=len(jobs))]
            for j in jobs:
                if j.get("missed"):
                    state = self._t("cmd.cron.missed")
                elif j.get("done"):
                    state = self._t("cmd.cron.done")
                else:
                    state = ""
                if j.get("paused"):
                    state += self._t("cmd.cron.markPaused")
                # car A-1: a fire that went nowhere is a fact on the job, and
                # it rides the list row (the log line alone is not an answer).
                if j.get("last_delivery") == "none":
                    state += self._t("cmd.cron.lost",
                                     n=scheduler.lost_of(j))
                nf = scheduler.next_fire(j, now)
                delta = scheduler.fmt_delta(nf, now)
                lines.append(
                    f"  {j['id']} · {scheduler.describe(j)} · {j.get('kind')} · "
                    f"{self._t('cmd.cron.next')} "
                    f"{scheduler.fmt_beijing(nf)}"
                    f"{' (' + delta + ')' if delta else ''}"
                    f"{state} · {str(j.get('text', ''))[:40]}")
            return "\n".join(lines)
        if sub in ("add", "new"):
            kind = "message"
            body = rest
            head, sep, tail = rest.partition("::")
            if not sep:
                return self._t("cmd.cron.usage")
            head_words = head.split()
            if head_words and head_words[0].lower() in scheduler.KINDS:
                kind = head_words[0].lower()
                head = " ".join(head_words[1:])
            try:
                job = None
                jobs = scheduler.load_jobs(path)
                job = scheduler.create_job(jobs, head.strip(), tail, kind=kind,
                                           source="command", origin=chat_id,
                                           now=self._now())
                scheduler.save_jobs(path, jobs)
            except scheduler.SpecError as e:
                self.log.write("CRON_REJECT", f"chat={redact_chat(chat_id)}",
                               f"reason={str(e)[:60]}")
                return self._t("cmd.cron.bad_spec", detail=str(e))
            except OSError:
                self.log.write("CRON_ERR", "op=add", "err=write_failed")
                return self._t("cmd.cron.fail")
            self.log.write("CRON_ADD", f"chat={redact_chat(chat_id)}",
                           f"id={job['id']}", f"kind={job['kind']}")
            return self._t("cmd.cron.added", id=job['id'],
                           spec=scheduler.describe(job), kind=job['kind'],
                           nxt=scheduler.fmt_beijing(
                               scheduler.next_fire(job, self._now())))
        if sub in ("del", "delete", "rm"):
            job_id = rest.split()[0] if rest.split() else ""
            if not job_id:
                return self._t("cmd.cron.usage")
            try:
                jobs = scheduler.load_jobs(path)
                removed = scheduler.delete_job(jobs, job_id)
                if removed:
                    scheduler.save_jobs(path, jobs)
            except OSError:
                self.log.write("CRON_ERR", "op=del", "err=write_failed")
                return self._t("cmd.cron.fail")
            if not removed:
                return self._t("cmd.cron.del_miss", id=job_id)
            self.log.write("CRON_DEL", f"chat={redact_chat(chat_id)}",
                           f"id={job_id}")
            return self._t("cmd.cron.deleted", id=job_id)
        # --- car C1 (A-3): pause / resume / run / catchup ---------------
        if sub in ("pause", "resume"):
            job_id = rest.split()[0] if rest.split() else ""
            if not job_id:
                return self._t("cmd.cron.usage")
            try:
                jobs = scheduler.load_jobs(path)
                ok = scheduler.set_paused(jobs, job_id,
                                          sub == "pause")
                if ok:
                    scheduler.save_jobs(path, jobs)
            except OSError:
                self.log.write("CRON_ERR", f"op={sub}", "err=write_failed")
                return self._t("cmd.cron.fail")
            if not ok:
                return self._t("cmd.cron.del_miss", id=job_id)
            self.log.write("CRON_PAUSE" if sub == "pause" else "CRON_RESUME",
                           f"chat={redact_chat(chat_id)}", f"id={job_id}")
            return self._t("cmd.cron.paused" if sub == "pause"
                           else "cmd.cron.resumed", id=job_id)
        if sub in ("run", "now"):
            job_id = rest.split()[0] if rest.split() else ""
            if not job_id:
                return self._t("cmd.cron.usage")
            try:
                jobs = scheduler.load_jobs(path)
                if not scheduler.request_run(jobs, job_id):
                    return self._t("cmd.cron.del_miss", id=job_id)
                scheduler.save_jobs(path, jobs)
            except OSError:
                self.log.write("CRON_ERR", "op=run", "err=write_failed")
                return self._t("cmd.cron.fail")
            self.log.write("CRON_RUN_REQ", f"chat={redact_chat(chat_id)}",
                           f"id={job_id}")
            # Nudge the fire leg in-process (same process as the poll loop):
            # bypass the 60 s throttle ONCE — one execution path with the
            # tick, so the run can never double-fire against the scheduler.
            self._cron_check = 0.0
            self._maybe_fire_cron()
            try:
                jobs = scheduler.load_jobs(path)
                job = scheduler.get_job(jobs, job_id)
            except OSError:
                job = None
            if job is not None and job.get("run_requested_at") is not None:
                # still queued: either the prompt gate held it or the fire
                # leg failed BEFORE consuming the flag — say which, never
                # guess (both are honest; the log has the exact reason).
                ok, _code, _ctx = self._gate()
                if not ok:
                    return self._t("cmd.cron.runHeld", id=job_id)
                return self._t("cmd.cron.runFail", id=job_id)
            return self._t("cmd.cron.runOk", id=job_id)
        if sub == "catchup":
            parts = rest.split()
            if len(parts) != 2 or parts[1].lower() not in ("on", "off"):
                return self._t("cmd.cron.usage")
            job_id, value = parts[0], parts[1].lower()
            try:
                jobs = scheduler.load_jobs(path)
                ok = scheduler.set_catchup(jobs, job_id, value)
                if ok:
                    scheduler.save_jobs(path, jobs)
            except OSError:
                self.log.write("CRON_ERR", "op=catchup", "err=write_failed")
                return self._t("cmd.cron.fail")
            if not ok:
                return self._t("cmd.cron.del_miss", id=job_id)
            self.log.write("CRON_CATCHUP", f"chat={redact_chat(chat_id)}",
                           f"id={job_id}", f"value={value}")
            return self._t("cmd.cron.catchupSet", id=job_id, value=value)
        return self._t("cmd.cron.usage")

    def _checkpoint_command(self, chat_id: int | str, arg: str) -> str:
        """`/checkpoint` (list) · `/checkpoint restore <id>` (rollback) —
        the write safety net (car 1-D2): write_file/edit_file snapshot the
        previous bytes and mycore.checkpoint owns the store. A bare numeric
        arg is accepted as restore. Replies scrub machine paths through
        _rel_path like every other reply."""
        words = arg.strip().split(None, 1)
        sub = words[0].lower() if words else "list"
        rest = words[1].strip() if len(words) > 1 else ""
        if sub in ("list", "ls"):
            entries = checkpoint.list_entries(self.state, limit=10)
            if not entries:
                return self._t("cmd.checkpoint.empty")
            lines = [self._t("cmd.checkpoint.head", n=len(entries))]
            for e in entries:
                lines.append(f"  #{e['id']} · {self._rel_path(e.get('path', ''))} · "
                             f"{checkpoint.fmt_when(float(e.get('ts', 0.0)))}")
            return "\n".join(lines)
        token = rest.split()[0] if rest.split() else ""
        if sub.isdigit():                     # /checkpoint 7 accepted as restore
            token = sub
        elif sub not in ("restore", "undo", "get"):
            return self._t("cmd.checkpoint.usage")
        if not token.isdigit():
            return self._t("cmd.checkpoint.usage")
        entry_id = int(token)
        try:
            entry = checkpoint.restore(entry_id, self.state, now=self._now())
        except checkpoint.CheckpointError as e:
            if str(e).startswith("no checkpoint"):
                return self._t("cmd.checkpoint.miss", id=entry_id)
            self.log.write("CHECKPOINT_ERR", f"chat={redact_chat(chat_id)}",
                           f"id={entry_id}", f"err={str(e)[:60]}")
            return self._t("cmd.checkpoint.fail")
        self.log.write("CHECKPOINT_RESTORE", f"chat={redact_chat(chat_id)}",
                       f"id={entry_id}")
        return self._t("cmd.checkpoint.restored", id=entry_id,
                       path=self._rel_path(entry.get("path", "")),
                       size=entry.get("size", 0))

    def _wd_chat_target(self) -> int | None:
        """Fallback delivery chat: env MYCORE_WD_CHAT when set, else the
        secrets.env slot of the same name (mycore.envslots — env always wins);
        a plain integer is accepted, unset/garbage -> None (log-only, by
        design). The value itself is never logged or echoed."""
        raw = envslots.wd_chat_target()
        return int(raw) if WD_CHAT_RE.fullmatch(raw) else None

    def _mask_outbound(self, text: str) -> tuple[str, int]:
        """One outbound text -> (masked_text, hit_count). Output-side only
        (C3 L1): the model's input is untouched, and `run_bash` keeps its
        declared trust boundary. Never raises — a masking failure leaves the
        text as it is."""
        try:
            from . import redact
            return redact.mask_secrets(text)
        except Exception:  # noqa: BLE001 — masking must never break delivery
            return text, 0

    def _origin_deliver(self, origin, text: str, *,
                        hook_event: str | None = None,
                        reply_markup: dict | None = None,
                        receipt: list | None = None) -> str:
        """The ONE outbound fallback chain (two callers, never a parallel
        copy): a str origin is a channel endpoint `route:target` (the message
        was created inside that channel turn — it answers on the same route,
        and an unknown route or an honest send failure falls through), then
        an int origin, then env/slot MYCORE_WD_CHAT, then log-only ("none").
        `hook_event`, when set, fires hooks before delivery — the cron leg
        passes "cron_fire"; mission reports fire none (mission_tick is a
        per-TICK emission from _maybe_tick_missions, not a per-report one).
        `reply_markup` (car P-B) attaches an inline keyboard, and only to the
        Telegram (int) leg: a channel route has no markup concept, so the
        channel contract stays exactly as it was and the field is ignored
        there. None omits it, so every pre-P-B caller is byte-identical.
        Returns the delivery label (observed fact). `receipt`, when a caller
        passes a list, collects the far side's own evidence — car AG-1: the
        Telegram leg's send answer carries a `message_id`, which proves the
        platform ACCEPTED and assigned the message an identity. Callers that
        pass nothing (every pre-AG-1 caller) are byte-identical."""
        if hook_event:
            self._fire_hooks(hook_event,
                             origin if isinstance(origin, (int, str)) else None)
        # C3 L1: mask secret-shaped values on the OUTBOUND side, right
        # before delivery. The count is logged (a name, never a value); the
        # text that leaves the machine carries the mask.
        text, masked = self._mask_outbound(text)
        if masked:
            self.log.write("OUTBOUND_MASK", f"hits={masked}")
        if isinstance(origin, str):
            route, sep, dest = origin.partition(":")
            if sep and dest:
                try:
                    chan = self._channel_map().get(route)
                except Exception as e:  # noqa: BLE001 — fallback below, loop lives
                    self.log.write("CHANNEL_ERR", "phase=deliver",
                                   f"err={type(e).__name__}")
                    chan = None
                if chan is not None and \
                        self._channel_send(chan, route, dest, text):
                    self._drain_channel_files(chan, route, dest)
                    return f"channel:{route}"
        target = origin if isinstance(origin, int) else self._wd_chat_target()
        if not isinstance(target, int):
            # Log-only delivery: staged files must not linger for someone
            # else's turn to send — take them and say so (file stays put).
            try:
                from . import filebox
                orphaned = filebox.drain_outbox()
            except Exception:  # noqa: BLE001 — drain must never bubble up
                orphaned = []
            for _p, _n in orphaned:
                self.log.write("SEND_FILE_SKIP", "target=none", f"name={_n}")
            return "none"
        res = self._send(target, text, reply_markup=reply_markup)
        # car AG-1: a message id in the answer is the far side's receipt; a
        # send that returned nothing (or an exception caught above) is only
        # "handed to the transport".
        if isinstance(receipt, list) and isinstance(res, dict) \
                and res.get("message_id") not in (None, ""):
            receipt.append("ack")
        self._drain_files(target, None)
        return "origin" if target == origin else "wd"

    def _cron_deliver(self, job: dict, text: str,
                      receipt: list | None = None) -> str:
        """One fired job's output -> the shared fallback chain, with the
        cron_fire hook event (observed contract of the scheduler leg).
        `receipt` (car AG-1) is only asked for by the probe leg."""
        return self._origin_deliver(job.get("origin"), text,
                                    hook_event="cron_fire", receipt=receipt)

    def _cron_prompt_text(self, job: dict) -> str:
        """kind=prompt: run ONE fresh model turn (constitution stack + the
        stored text; tools enabled, no session persistence) and return the
        reply — honest short lines on any stop, same mapping as _pipeline."""
        fleet_mod.begin_turn()
        cfg = cli.resolve_model_config()
        chat_fn = self.chat or ChatClient(
            cfg, chat_key=f"cron:{job.get('id', '?')}").chat
        messages = build_system_stack(
            context_dirs=resolve_context_dirs(),
            user_rules=resolve_user_rules(),
            capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
            runtime_facts=cli.resolve_runtime_facts(cfg.model)) \
            + [{"role": "user",
                "content": job.get("text", "")}]
        stop_base = leash.stop_baseline()   # car 7: STOP can kill this turn too
        try:
            res = run_turn(messages, chat_fn, self.registry,
                           budget_chars=self._budget(),
                           should_stop=lambda: leash.stop_requested(stop_base))
        except Exception as e:  # noqa: BLE001 — run_turn never raises; belt anyway
            self.log.write("CRON_ERR", f"id={job.get('id', '?')}",
                           f"err={type(e).__name__}")
            return self._t("err.internal")
        if res.stop == "final":
            text = res.text.strip() or self._t("err.no_output")
        elif res.stop == "max_iters":
            text = self._t("err.max_iters", n=res.iterations)
        elif res.stop == "aborted":           # car 7: operator STOP, honest line
            self.log.write("CRON_ABORT", f"id={job.get('id', '?')}")
            text = self._t("err.stopped")
        else:
            self.log.write("CRON_ERR", f"id={job.get('id', '?')}",
                           "err=model", f"detail={res.text[:160]}")
            # Car U-1: the scheduler's failure line names the cause too — a
            # cron job that dies on a 401 says so instead of "could not
            # answer".
            from . import failurecopy as _failurecopy
            from .model import effective_timeout as _effective_timeout
            _kind, text = _failurecopy.render(
                self._t, res.text, timeout_sec=_effective_timeout(cfg))
        return fleet_mod.attach_receipt(
            text, "cron", self._t, on_fleets=self._fleet_report,
            parent_usage={"in_tok": res.in_tok, "out_tok": res.out_tok,
                           "usage_complete": res.usage_complete})

    def _maybe_fire_cron(self) -> None:
        """Scheduler leg (Phase B2 + car C1 A-3): throttled to CRON cadence
        like the evolution leg; mark-first-then-execute (a crash loses one
        delivery, never duplicates one); delivery target = origin >
        MYCORE_WD_CHAT > log-only. A fire failure never kills the poll loop.

        Car C1 order: (1) catch-up OFF sweep — skip windows stale beyond
        CATCHUP_GRACE_SEC (mutates anchors / marks a missed one-shot),
        (2) queued MANUAL runs (`run_requested_at`) — executed through the
        same delivery path BEFORE due math so a run of a due job consumes
        that window instead of double-firing, (3) the scheduled due leg.
        kind=message manual runs bypass the gate (a delivery, no tokens —
        pause never blocks an explicit human send); kind=prompt manual runs
        pass the SAME gate as any new turn (pause + budget) and keep their
        flag while held, so they fire once the hold clears."""
        nowt = self._now()
        if nowt - self._cron_check < REFLECT_CHECK_SEC:
            return
        self._cron_check = nowt
        path = self.state / scheduler.STATE_FILE_NAME
        try:
            jobs = scheduler.load_jobs(path)
            # (0) car Y-1: queued probes ("test now") run FIRST — an explicit
            # human action asked for this delivery, so a throttled sweep or a
            # due job must not stand in front of it. Mark-first like every
            # other leg: the flag is cleared and persisted BEFORE the send, so
            # a crash loses one test message and never duplicates one.
            probes = scheduler.take_probes(jobs)
            if probes:
                scheduler.save_jobs(path, jobs)
                for pjob, preq in probes:
                    self._run_cron_probe(pjob, jobs, path, nowt, preq)
            # (1) catch-up OFF sweep — stale windows are dropped, never late
            if scheduler.catchup_sweep(jobs, nowt):
                scheduler.save_jobs(path, jobs)
            # (2) manual run requests (one execution path with the tick)
            for job in scheduler.take_run_requests(jobs):
                self._run_cron_now(job, jobs, path, nowt)
            # (3) scheduled fires
            try:
                from . import eventbatch as _eventbatch
                _jitter = int(_eventbatch.read_settings().get("jitter_sec") or 0)
            except Exception:  # noqa: BLE001
                _jitter = 0
            due = scheduler.due_jobs(jobs, nowt, jitter_sec=_jitter)
            if not due:
                return
            # Car 7 (D11): gate BEFORE mark-first — a held job stays due and
            # fires after the hold clears (pause holds everything; budget
            # holds the prompt turns it would spend tokens on).
            ok, code, ctx = self._gate()
            self._leash_hold("cron", "" if ok else code, ctx)
            if not ok:
                return
            for job in due:
                # Car B-3: a prompt job is its own consumer — the per-chat
                # cap holds it BEFORE mark_fired, so a held job stays due and
                # fires once the cap clears (never a consumed window).
                if job.get("kind") == "prompt":
                    okc, ccode, cctx = self._chat_gate(
                        f"cron:{job.get('id', '?')}")
                    if not okc:
                        self._leash_hold("cron", ccode, cctx)
                        self.log.write("CRON_HELD",
                                       f"id={job.get('id', '?')}",
                                       f"reason={ccode}")
                        continue
                scheduler.mark_fired(job, nowt)
                scheduler.save_jobs(path, jobs)   # persist BEFORE execution
                if job.get("kind") == "prompt":
                    text = self._cron_prompt_text(job)
                else:
                    text = str(job.get("text", ""))
                label = self._cron_deliver(job, text)
                preview = _scrub_paths(text)[:80]
                self.log.write("CRON_FIRE", f"id={job.get('id', '?')}",
                               f"kind={job.get('kind', '?')}",
                               f"type={job.get('type', '?')}",
                               f"delivered={label}", f"preview={preview}")
                self._note_cron_delivery(job, label, jobs, path, nowt)
        except Exception as e:  # noqa: BLE001 — a fire failure never kills the loop
            self.log.write("CRON_ERR", f"err={type(e).__name__}")
            try:
                from . import selfrepair as _sr
                jobs = scheduler.load_jobs(path)
                for job in jobs:
                    plan = _sr.propose(job, f"{type(e).__name__}: {e}",
                                       {"err": type(e).__name__}, nowt)
                    if plan is not None:
                        self.log.write("CRON_DIAG", f"id={job.get('id', '?')}",
                                       f"plan={plan['id']}",
                                       f"code={plan['diagnosis']['code']}")
            except Exception:  # noqa: BLE001
                pass

    def _maybe_resume_durable(self) -> None:
        """P1-2: resume durable subagent tasks left unfinished by a previous
        process (opt-in via delegation.auto_resume). Throttled to 5 minutes;
        never starts without an explicit true, and a restart is the only time
        an interrupted record exists."""
        nowt = self._now()
        if nowt - self._durable_sweep < 300:
            return
        self._durable_sweep = nowt
        try:
            from . import subagent as _sa
            from . import subagent_durable as _du
            cfg = _du.settings()
            if not cfg.get("auto_resume") or self.chat is None:
                return
            rows = _du.pending()
            if not rows:
                return
            done = _sa.resume_pending(chat=self.chat, registry=self.registry,
                                      budget=self._budget(), limit=4)
            if done:
                self.log.write("SUBAGENT_RESUME", f"n={len(done)}")
        except Exception as e:  # noqa: BLE001 — never kill the poll loop
            self.log.write("SUBAGENT_RESUME_ERR", f"err={type(e).__name__}")

    def _maybe_state_gc(self) -> None:
        """P3: retention sweep for the operation-state stores (daily)."""
        nowt = self._now()
        if nowt - self._stategc_sweep < 86400:
            return
        self._stategc_sweep = nowt
        try:
            from . import stategc
            res = stategc.prune_state(now=nowt)
            if res.get("total"):
                self.log.write("STATE_GC", f"removed={res['total']}")
        except Exception as e:  # noqa: BLE001
            self.log.write("STATE_GC_ERR", f"err={type(e).__name__}")

    def _maybe_resume_rate_limit(self) -> None:
        """P2-1: fire due usage-limit continuations (one turn each). The turn
        resumes the chat with the same text after the provider window; tools
        already executed are in the persisted transcript and never re-run
        because the session history carries their results."""
        if not self._rate_resume:
            return
        nowt = self._now()
        due = [cid for cid, r in list(self._rate_resume.items())
               if r.get("due", nowt + 1) <= nowt]
        for cid in due:
            rec = self._rate_resume.pop(cid, None)
            if not rec:
                continue
            if self._stop:
                return
            try:
                self.log.write("RATE_LIMIT_RESUME", f"chat={redact_chat(cid)}")
                reply = self._pipeline(cid, rec["text"], rec.get("session_key"),
                                       thread_id=rec.get("thread_id"),
                                       stream=bool(rec.get("stream")))
                if reply:
                    self.tg.send_message(cid, reply,
                                         thread_id=rec.get("thread_id"))
            except Exception as e:  # noqa: BLE001 — one resume never kills the loop
                self.log.write("RATE_LIMIT_ERR", f"chat={redact_chat(cid)}",
                               f"err={type(e).__name__}")
            try:
                from . import ratelimit as _rl
                _rl.clear(f"tg-{cid}|{rec.get('session_key') or cid}")
            except Exception:  # noqa: BLE001
                pass

    def _run_cron_probe(self, job: dict, jobs: list[dict], path,
                        nowt: float, req: dict) -> None:
        """Deliver ONE line that says it is a test, through the same chain a
        real fire uses (car Y-1), and record which road it took.

        What a probe is NOT: it does not run the job (no model turn, no
        tokens — that is `run`), it does not advance the schedule
        (`mark_fired` stays untouched, so a `once` job is still pending and an
        interval job keeps its window), and it does not touch `lost_count`
        (that counter describes SCHEDULED fires that went nowhere — letting a
        test move it would corrupt the job's own reliability record).

        A job the chain could not reach gets `no_target` WITHOUT calling the
        chain: `_origin_deliver` answers "none" by draining the outbox for
        someone else's turn, and a test that went nowhere must not disturb a
        pending send. The text is a closed-template line naming the job, so a
        message arriving out of schedule cannot be mistaken for the job's
        real output."""
        jid = str(job.get("id", "?"))
        cls, label = "failed", "none"
        got: list = []          # car AG-1: the far side's own evidence
        try:
            if scheduler.destination_of(job, self._wd_chat_target() is not None) \
                    != "none":
                label = self._cron_deliver(job, self._cron_probe_text(job),
                                           receipt=got)
                cls = "sent" if label != "none" else "no_target"
            else:
                cls = "no_target"
        except Exception as e:  # noqa: BLE001 — one bad probe, one line
            cls = "failed"
            self.log.write("CRON_PROBE_ERR", f"id={jid}",
                           f"err={type(e).__name__}")
        scheduler.note_probe(job, cls, label, nowt,
                             receipt="ack" if got else "")
        try:
            scheduler.save_jobs(path, jobs)
        except OSError:
            pass
        waited = 0
        try:
            waited = max(0, int(nowt - float(req.get("at") or nowt)))
        except (TypeError, ValueError):
            waited = 0
        self.log.write("CRON_PROBE", f"id={jid}", f"class={cls}",
                       f"delivered={label}", f"waited={waited}s",
                       f"receipt={'ack' if got else 'none'}")

    def _cron_probe_text(self, job: dict) -> str:
        """The one line a probe sends. Names the job so the owner knows which
        reminder was being tested, and states that nothing was scheduled — a
        message that looks like a fire would be a lie on the phone."""
        name = str(job.get("name") or job.get("text") or job.get("id") or "")
        return self._t("cron.probe.text", name=name[:60])

    def _run_cron_now(self, job: dict, jobs: list[dict], path, nowt: float) -> None:
        """One queued manual run (car C1 A-3). Persist-first like the
        scheduled leg: consume the window ONLY when it had already arrived
        (window_due — an early run never eats a future one-shot), clear the
        flag, save, then execute. kind=prompt re-checks the full gate here;
        a hold keeps the flag (honest CRON_RUN_HELD log) and the run fires
        on a later tick — same "held job fires after the hold clears"
        contract the scheduled leg has."""
        jid = str(job.get("id", "?"))
        if job.get("kind") == "prompt":
            ok, code, ctx = self._gate()
            if not ok:
                self._leash_hold("cron_run", code, ctx)
                self.log.write("CRON_RUN_HELD", f"id={jid}", f"reason={code}")
                return                      # flag stays -> retried next tick
            okc, ccode, cctx = self._chat_gate(f"cron:{jid}")
            if not okc:
                self._leash_hold("cron_run", ccode, cctx)
                self.log.write("CRON_RUN_HELD", f"id={jid}", f"reason={ccode}")
                return                      # flag stays -> retried next tick
        consume = scheduler.window_due(job, nowt)
        if consume:
            scheduler.mark_fired(job, nowt)   # replaces the scheduled fire
        job.pop("run_requested_at", None)
        scheduler.save_jobs(path, jobs)       # persist BEFORE execution
        if job.get("kind") == "prompt":
            text = self._cron_prompt_text(job)
        else:
            text = str(job.get("text", ""))
        label = self._cron_deliver(job, text)
        preview = _scrub_paths(text)[:80]
        self.log.write("CRON_RUN", f"id={jid}",
                       f"kind={job.get('kind', '?')}",
                       f"consumed={int(consume)}",
                       f"delivered={label}", f"preview={preview}")
        self._note_cron_delivery(job, label, jobs, path, nowt)

    def _note_cron_delivery(self, job: dict, label: str, jobs: list[dict],
                            path, nowt: float) -> None:
        """Record the observed delivery of one fire (car A-1). A fire that
        went nowhere used to leave only `delivered=none` inside a log line;
        now the fact lands ON THE JOB (`last_delivery` / `lost_count`), so
        the console row and `/cron list` can say it out loud. Persist is
        best-effort: a read-only registry must not fail a delivery.

        A write happens when the fire was LOST (the counter moved) or when
        the label CHANGED (recovery: the row must stop claiming the last
        fire went nowhere) — a steady stream of healthy fires writes
        nothing, because `mark_fired` already persists the registry."""
        prev = job.get("last_delivery")
        # P2-7: count the run; after N runs a better instruction may be
        # suggested (pending until the owner approves it in the console).
        try:
            from . import routinereview as _rr
            card = _rr.note_run(job, label != "none", nowt)
            if card is not None:
                self.log.write("CRON_REVIEW", f"id={job.get('id', '?')}",
                               f"review={card['id']}",
                               f"reason={card.get('reason', '')[:40]}")
        except Exception:  # noqa: BLE001
            pass
        # P1-4: a self-repair verification run finalizes the plan's outcome.
        try:
            from . import selfrepair as _sr
            _sr.record_run(job, label != "none", label, nowt)
        except Exception:  # noqa: BLE001 — repair bookkeeping never breaks delivery
            pass
        # P1-4: a lost fire becomes a readable diagnosis + owner-approval
        # repair proposal (never applied silently).
        if label == "none":
            try:
                from . import selfrepair as _sr
                plan = _sr.propose(job, "delivered=none", {"label": label}, nowt)
                if plan is not None:
                    self.log.write("CRON_DIAG", f"id={job.get('id', '?')}",
                                   f"plan={plan['id']}",
                                   f"code={plan['diagnosis']['code']}")
            except Exception:  # noqa: BLE001
                pass
        if not scheduler.note_delivery(job, label, nowt):
            if prev == job.get("last_delivery"):
                return                      # steady state: nothing new to say
            try:
                scheduler.save_jobs(path, jobs)
            except OSError:
                pass
            return
        try:
            scheduler.save_jobs(path, jobs)
        except OSError:
            pass
        self.log.write("CRON_LOST", f"id={job.get('id', '?')}",
                       f"kind={job.get('kind', '?')}",
                       f"lost={job.get(scheduler.LOST_KEY)}")

    # ---------------------------------------------------------- proactive ---
    def _proactive_cfg(self) -> dict:
        """The budgeting block (settings `mycore.proactive`) for car A-3.

        A malformed block degrades to the shipped defaults with ONE log
        line: the budget is a constraint on speech, so a typo must never be
        the reason the dog goes silent (mycore.proactive.safe_config)."""
        try:
            block = self._settings_block().get("proactive")
        except Exception:  # noqa: BLE001 — a settings read never breaks a leg
            block = None
        cfg, err = proactive_mod.safe_config(block)
        if err:
            self.log.write("PROACTIVE_ERR", "phase=config", f"err={err[:120]}")
        return cfg

    def _proactive_tag_keyboard(self, tags) -> dict | None:
        """The inline MUTE/MORE keyboard attached to a PUSHED observation:
        one row per interest tag MUTE <slug> | MORE <slug>, at most
        `sniff.INLINE_TAG_CAP` tags. None when the batch carried no tag — a
        tagless push keeps exactly today's payload (no empty keyboard)."""
        rows: list[list[dict]] = []
        for slug in list(tags or [])[:sniff.INLINE_TAG_CAP]:
            if not isinstance(slug, str) or not slug:
                continue
            rows.append([
                {"text": self._t("pro.btnMute", tag=slug),
                 "callback_data": f"{PRO_CB_PREFIX}:mute:{slug}"},
                {"text": self._t("pro.btnMore", tag=slug),
                 "callback_data": f"{PRO_CB_PREFIX}:more:{slug}"},
            ])
        return {"inline_keyboard": rows} if rows else None

    def _proactive_tag_action(self, action: str, tag: object,
                              ) -> tuple[bool, list[str], list[str], str]:
        """The ONE owner control behind both surfaces (design §3.4).

        `mycore.proactive.tag_action` owns the rule (MUTE and MORE are
        mutually exclusive) and `normalize_tag` owns the slug grammar; this
        method is the BOT's adapter — read the live block, apply the rule,
        merge the result back through the partition writer every chat-side
        settings write already uses (the console route is the other adapter:
        its validated whole-document save). Returns
        (ok, muted, tags, error); `error` is a chat-safe field name and shape,
        never a value and never a path."""
        block: dict = {}
        try:
            block = proactive_mod.parse_config(
                self._settings_block().get("proactive"))
            new = proactive_mod.tag_action(action, tag, block)
            self._write_settings_partition("proactive", new)
        except proactive_mod.ProactiveError as e:
            return (False, list(block.get("mute_tags") or []),
                    list(block.get("tags") or []), str(e)[:160])
        except OSError:
            return (False, list(block.get("mute_tags") or []),
                    list(block.get("tags") or []), "settings write failed")
        return (True, list(new["mute_tags"]), list(new["tags"]), "")

    def _handle_proactive_callback(self, cq_id: str, cid: int, mid: int,
                                   msg: dict, data: object) -> None:
        """One pressed MUTE/MORE button on a PUSHED observation (car P-B).

        The press is a REQUEST: the slug is re-validated against the live
        grammar (an untrusted callback_data never reaches the settings file),
        the write goes through the one tag rule, and the pressed message is
        edited in place — one confirmation line appended, the keyboard
        detached (a one-shot control must not linger). Unknown action or bad
        slug: an honest toast, no write, no repaint, no loop. Only the slug is
        ever logged, never the finding it belonged to."""
        parsed = parse_proactive_callback(data)
        if parsed is None:
            self.log.write("PROACTIVE_REJECT", f"chat={redact_chat(cid)}",
                           "reason=unknown_tag_callback")
            self._answer(cq_id, self._t("pro.stale"))
            return
        action, slug = parsed
        ok, _muted, _tags, err = self._proactive_tag_action(action, slug)
        if not ok:
            self.log.write("PROACTIVE_ERR", "phase=tag",
                           f"chat={redact_chat(cid)}", f"err={err[:80]}")
            self._answer(cq_id, self._t("pro.stale"))
            return
        self.log.write("PROACTIVE_MUTE" if action == "mute"
                       else "PROACTIVE_MORE", f"tag={slug}")
        self._answer(cq_id)
        line = self._t("pro.mutedTag" if action == "mute" else "pro.moreTag",
                       tag=slug)
        prev = msg.get("text") if isinstance(msg.get("text"), str) else ""
        self._menu_edit(cid, mid, (prev + "\n" if prev else "") + line,
                        None, remove_markup=True)

    def _proactive_note_inbound(self) -> None:
        """An authenticated owner message acknowledges the pending unprompted
        one, resetting the decay streak. Counters only; a write failure is
        one log line and never touches a turn."""
        try:
            state = proactive_mod.load_state(self.state)
            new, acked = proactive_mod.note_inbound(state, now=self._now())
            if acked:
                proactive_mod.save_state(self.state, new)
                self.log.write("PROACTIVE_ACK", "lane=observation",
                               "streak=0")
        except Exception as e:  # noqa: BLE001 — never break a turn
            self.log.write("PROACTIVE_ERR", "phase=ack",
                           f"err={type(e).__name__}")

    # ------------------------------------------------------------- SENSE ---
    def _maybe_sniff(self) -> None:
        """SENSE leg (SNIFF car): throttled sweep + the ONE delivery chain.

        Sweep half: `mycore.sniff.tick` with the settings document this leg
        just read (interval / disabled / PAUSE gates live there; the leg
        itself returns before both halves while the board is off or paused,
        so a paused board never sweeps AND never speaks).

        Speak half: findings are selected by quiet hours + digest_cap + the
        per-rule `speak` flag inside `sniff.delivery_take`, which marks them
        delivered and persists BEFORE this send (cron/mission mark-first
        philosophy — a crash loses one batch, never duplicates one), then
        the text goes through the SAME fallback chain the cron leg owns
        (origin -> route:target -> MYCORE_WD_CHAT -> log-only; a finding
        carries no chat origin, so it lands on the fallback chat or the log).
        One fire failure never kills the poll loop."""
        nowt = self._now()
        if nowt - self._sniff_check < SNIFF_CHECK_SEC:
            return
        self._sniff_check = nowt
        # Car 7 (D11): the global pause switch holds the sense sweep too
        # (the pause switch holds automatic actions); the budget never silences it.
        ok, code, ctx = self._gate(turns=False)
        self._leash_hold("sniff", "" if ok else code, ctx)
        if not ok:
            return
        try:
            mc = self._settings_doc().get("mycore")
            raw = mc.get("sniff") if isinstance(mc, dict) else None
            if not isinstance(raw, dict):
                return                     # absent partition = nothing to do
            cfg = sniff.parse_config(raw, strict_rules=False)
            if not cfg["enabled"] or cfg["pause"]:
                return                     # PAUSE: no sweep and nothing spoken
            report = sniff.tick(now=nowt, block=raw)
            if report.get("error"):
                self.log.write("SNIFF_ERR", "phase=sweep",
                               f"err={str(report['error'])[:120]}")
            # The closed loop speaks through the SAME chain: when the push
            # mode is `auto`, the profiling lane's own findings are
            # speakable too (one quiet-hours gate, one digest cap, one
            # mark-first write — no second delivery path).
            extra = ()
            try:
                pcfg = profiling_mod.parse_config(
                    profiling_mod.settings_block(self.repo))
                if pcfg["push_mode"] == "auto":
                    extra = (propush_mod.RULE_ID,)
            except profiling_mod.ProfilingError:
                extra = ()
            # Car A-3 (observation budget): the gate runs BEFORE
            # delivery_take, which marks first — a held batch must stay
            # undelivered so the next window retries it instead of losing it.
            # Commissioned lanes (cron / mission / pipeline) never pass here:
            # a reminder the owner scheduled must not be eaten by this cap.
            pcfg = self._proactive_cfg()
            pstate = proactive_mod.load_state(self.state)
            gate = proactive_mod.check(pcfg, pstate, now=nowt, lane="sniff")
            if not gate["ok"]:
                self.log.write("PROACTIVE_HOLD", "lane=sniff",
                               f"reason={gate['reason']}",
                               f"sent={gate['sent']}/{gate['cap']}")
                return
            # Car P-B: the owner's MUTE tags filter the ALREADY RAISED rows
            # (one rule, two call sites — propush.wants_push is the other).
            # The filter runs inside delivery_take BEFORE the mark, so a
            # muted row stays undelivered and an UNMUTE lets it speak.
            take = sniff.delivery_take(cfg, now=nowt, extra_speak=extra,
                                      muted=propush_mod.muted_slugs(pcfg))
            if take.get("held"):
                self.log.write("SNIFF_HELD", f"reason={take['held']}",
                               f"pending={take.get('more', 0)}",
                               f"err={take.get('error', '')[:80]}")
                return
            if not take["count"]:
                return
            parts = [self._t("sniff.say.head", n=take["count"]),
                     *take["lines"]]
            if take["more"]:
                parts.append(self._t("sniff.say.more", n=take["more"]))
            label = self._origin_deliver(
                None, _scrub_paths("\n".join(parts)),
                reply_markup=self._proactive_tag_keyboard(take.get("tags")))
            # Mark-first spend: only a message that actually left the machine
            # costs a slot (log-only delivery spends nothing).
            spent = gate
            if label != "none":
                spent_state = proactive_mod.spend(pstate, now=nowt,
                                                  lane="sniff")
                if proactive_mod.save_state(self.state, spent_state):
                    spent = {"sent": spent_state["sent"],
                             "cap": gate["cap"]}
                else:
                    self.log.write("PROACTIVE_ERR", "phase=spend",
                                   "err=persist")
            self.log.write("PROACTIVE_SAY", "lane=sniff",
                           f"n={take['count']}",
                           f"sent={spent.get('sent', 0)}/{spent.get('cap', 0)}",
                           f"delivered={label}")
            self.log.write("SNIFF_SAY", f"n={take['count']}",
                           f"more={take['more']}", f"delivered={label}")
        except Exception as e:  # noqa: BLE001 — a fire failure never kills the loop
            self.log.write("SNIFF_ERR", f"err={type(e).__name__}")

    # ------------------------------------------------------------- checkin --
    def _checkin_hold(self, reason: str) -> None:
        """One PROACTIVE_HOLD line per reason CHANGE, plus one PROACTIVE_RUN
        line when the hold clears (car 7's `_leash_hold` contract). The leg
        re-checks every cadence, so a per-tick line would flood the log."""
        if self._checkin_reason == reason:
            return
        self._checkin_reason = reason
        if reason:
            self.log.write("PROACTIVE_HOLD", "lane=checkin",
                           f"reason={reason}")
        else:
            self.log.write("PROACTIVE_RUN", "lane=checkin")

    def _checkin_sources(self, pcfg: dict) -> dict:
        """The three prompt sources (design §3.5), read-only and bounded.

        Priority is the module's: the owner's allowed interests, then today's
        UNDELIVERED observations (nothing is taken or marked here — the SENSE
        lane owns the mark), then the newest session's tail. A muted tag is
        dropped exactly as the two delivery call sites drop it, and every
        read failure degrades to an empty source instead of a skipped turn."""
        muted: set[str] = set()
        try:
            muted = {str(t).lower()
                     for t in propush_mod.muted_slugs(pcfg)}
        except Exception:  # noqa: BLE001 — a tag read never blocks the lane
            muted = set()
        tags = [t for t in (pcfg.get("tags") or [])
                if str(t).lower() not in muted]
        findings: list[str] = []
        try:
            today = proactive_mod.day_key(self._now())
            rows: list[dict] = []
            for row in sniff.load_findings():
                if row.get("delivered"):
                    continue
                try:
                    seen = float(row.get("first_seen") or 0.0)
                except (TypeError, ValueError):
                    continue
                if not seen or proactive_mod.day_key(seen) != today:
                    continue
                if str(sniff.finding_keyword(row)).lower() in muted:
                    continue
                rows.append(row)
            findings = sniff.delivery_lines(
                rows[:checkin_mod.PROMPT_FINDING_CAP])
        except Exception:  # noqa: BLE001 — an unreadable board is an empty source
            findings = []
        return {"tags": tags, "findings": findings,
                "thread_tail": self._checkin_thread_tail()}

    def _checkin_thread_tail(self) -> str:
        """The newest session's last few rows as a bounded excerpt. Which
        session is "the last conversation" is the newest file — never a
        chat id picked by hand, and never a guess about the channel."""
        try:
            files = [p for p in self.sessions.glob("*.jsonl") if p.is_file()]
            if not files:
                return ""
            newest = max(files, key=lambda p: p.stat().st_mtime)
            page = session_mod.read_page(
                newest, limit=6,
                keep=lambda row: row.get("role") in ("user", "assistant"))
            rows = [row for _idx, row in (page.get("messages") or [])]
            return checkin_mod.tail_text(rows)
        except Exception:  # noqa: BLE001 — no history is not an error
            return ""

    def _maybe_checkin(self) -> None:
        """Small-talk leg (car P-C, design §3.5): the ONE proactive lane that
        spends model tokens.

        One bounded turn per day, opt-in (`enabled` + `mode=chatty` +
        `checkin_at`), tools off, tiny `max_tokens`, ≤300 characters, and it
        may answer NOTHING — which sends nothing and spends nothing. Every
        bound except the delivery gate lives in `mycore.checkin` (a pure
        module with no client and no transport); this leg owns the ONE model
        call and the ONE delivery chain (`_origin_deliver`), so no second
        path exists. Mark-first spend parity with the SENSE lane: the gate
        runs before the send, the counter is written after it, and an
        exception is one PROACTIVE_ERR line that never kills the poll loop."""
        nowt = self._now()
        if nowt - self._checkin_check < CHECKIN_CHECK_SEC:
            return
        self._checkin_check = nowt
        try:
            # Car 7 (D11): the pause switch holds this leg like every other
            # automatic leg. turns=False on purpose — the leg is not an
            # interactive turn, and its cost is bounded by design (one turn a
            # day, tools off, a small max_tokens).
            ok, code, ctx = self._gate(turns=False)
            self._leash_hold("checkin", "" if ok else code, ctx)
            if not ok:
                return
            pcfg = self._proactive_cfg()
            pstate = proactive_mod.load_state(self.state)
            verdict = checkin_mod.due(pcfg, pstate, now=nowt,
                                      in_flight=self._turn_live)
            if not verdict["ok"]:
                self._checkin_hold(verdict["reason"])
                # Car B-6: the card can now say WHY it did not run (a closed
                # reason word), instead of showing nothing at all.
                proactive_mod.save_state(
                    self.state,
                    checkin_mod.note(pstate, "held", nowt,
                                     str(verdict["reason"] or "")))
                return
            self._checkin_hold("")
            sources = self._checkin_sources(pcfg)
            prompt = checkin_mod.build_prompt(
                pcfg, tags=sources["tags"], findings=sources["findings"],
                thread_tail=sources["thread_tail"],
                lang_name=self._t("lang.name"))
            cfg = cli.resolve_model_config()
            # Car B-3 completeness: a proactive check-in is a background leg,
            # so its spend lands in the same `bg` bucket the mission tick
            # uses — the owner caps "the machine", not each worker.
            chat_fn = self.chat or ChatClient(cfg, chat_key="bg").chat
            # Model accounting is the CLIENT's (mycore.meter): this leg adds
            # no second usage path.
            res = chat_fn([{"role": "user", "content": prompt}], [],
                          max_tokens=CHECKIN_MAX_TOKENS, temperature=0.8)
            text = checkin_mod.clip(first_choice_text(res) or "")
            if checkin_mod.is_nothing(text):
                self.log.write("PROACTIVE_SKIP", "lane=checkin",
                               "reason=nothing")
                proactive_mod.save_state(
                    self.state, checkin_mod.note(pstate, "nothing", nowt))
                return
            gate = proactive_mod.check(pcfg, pstate, now=nowt, lane="checkin")
            if not gate["ok"]:
                self.log.write("PROACTIVE_HOLD", "lane=checkin",
                               f"reason={gate['reason']}",
                               f"sent={gate['sent']}/{gate['cap']}")
                return
            label = self._origin_deliver(None, _scrub_paths(text))
            spent = gate
            if label == "none":
                # No chat target: the turn was spent but nothing left the
                # machine, so no budget slot is taken. The day mark IS kept
                # (that is the lane's own once-a-day bound) — otherwise the
                # leg would burn a model turn every cadence until a target
                # appears.
                marked = checkin_mod.note(
                    checkin_mod.stamp(pstate, now=nowt), "held", nowt,
                    "no_target")
                if not proactive_mod.save_state(self.state, marked):
                    self.log.write("PROACTIVE_ERR", "phase=spend",
                                   "err=persist")
            else:
                spent_state = checkin_mod.note(
                    checkin_mod.stamp(
                        proactive_mod.spend(pstate, now=nowt, lane="checkin"),
                        now=nowt), "sent", nowt)
                if proactive_mod.save_state(self.state, spent_state):
                    spent = {"sent": spent_state["sent"],
                             "cap": gate["cap"]}
                else:
                    self.log.write("PROACTIVE_ERR", "phase=spend",
                                   "err=persist")
            self.log.write("PROACTIVE_SAY", "lane=checkin",
                           f"chars={len(text)}",
                           f"sent={spent.get('sent', 0)}/{spent.get('cap', 0)}",
                           f"delivered={label}")
        except Exception as e:  # noqa: BLE001 — a leg failure never kills the loop
            self.log.write("PROACTIVE_ERR", "lane=checkin",
                           f"err={type(e).__name__}")

    # ------------------------------------------------------------ profiling --
    def _maybe_profile(self) -> None:
        """Owner-profiling leg (need-A, P0): throttled local analysis.

        Reads the session history and the turn ledger, derives the keyword
        profile and stores it under the runtime state. It spends NO model
        tokens and makes NO network call — `mycore.profiling` has neither a
        model client nor a transport (both absences are asserted by the core
        suite). Nothing is ever spoken from here: push is a later, separately
        ruled increment. A failure is one log line and the loop continues."""
        nowt = self._now()
        if nowt - self._profiling_check < PROFILING_CHECK_SEC:
            return
        self._profiling_check = nowt
        try:
            mc = self._settings_doc().get("mycore")
            raw = mc.get("profiling") if isinstance(mc, dict) else None
            if not isinstance(raw, dict):
                return                 # absent partition = nothing to do
            report = profiling_mod.tick(now=nowt, block=raw)
            if report.get("skipped"):
                return                 # disabled / interval / config: silent
            if report.get("error"):
                self.log.write("PROFILING_ERR", f"err={str(report['error'])[:120]}")
                return
            corpus = report.get("corpus") or {}
            self.log.write("PROFILING",
                           f"keywords={len(report.get('keywords') or [])}",
                           f"msgs={int(corpus.get('messages_used') or 0)}",
                           f"days={len(corpus.get('days') or [])}")
        except Exception as e:  # noqa: BLE001 — a leg failure never kills the loop
            self.log.write("PROFILING_ERR", f"err={type(e).__name__}")

    # --------------------------------------------------------- outer search --
    def _maybe_prosearch(self) -> None:
        """Outer-web search leg (need-A, P1): the feature's ONLY egress.

        It runs only when `mycore.search.enabled` is true — the kill switch
        ships false, so a fresh install never sends anything. The leg turns
        the profile's retrieval gaps into knowledge cards and (when the push
        mode says `auto`) raises the urgent rows as SNIFF findings that the
        OWN delivery chain speaks. Every cap is enforced inside
        mycore.prosearch; a failure is one log line and the loop continues."""
        nowt = self._now()
        if nowt - self._prosearch_check < PROSEARCH_CHECK_SEC:
            return
        self._prosearch_check = nowt
        try:
            block = self._settings_block().get("search")
            if not isinstance(block, dict):
                return                     # absent partition = nothing to do
            report = prosearch_mod.tick(now=nowt, block=block)
            if report.get("skipped"):
                return
            if report.get("error"):
                self.log.write("PROSEARCH_ERR",
                               f"err={str(report['error'])[:120]}")
                return
            self.log.write("PROSEARCH",
                           f"status={report.get('status')}",
                           f"searched={report.get('searched')}",
                           f"fetched={report.get('fetched')}",
                           f"cards={report.get('cards_total')}")
            # the closed loop: raise the urgent rows (passive mode records
            # them on the board only; auto mode lets the delivery chain
            # speak them)
            profile = profiling_mod.load_profile()
            try:
                cfg = profiling_mod.parse_config(
                    profiling_mod.settings_block(self.repo))
            except profiling_mod.ProfilingError:
                return
            pushed = propush_mod.raise_findings(
                profile, mode=cfg["push_mode"],
                muted=propush_mod.muted_slugs(self._proactive_cfg()))
            if pushed.get("raised"):
                self.log.write("PROPUSH_RAISE", f"n={pushed['raised']}")
        except Exception as e:  # noqa: BLE001 — a leg failure never kills the loop
            self.log.write("PROSEARCH_ERR", f"err={type(e).__name__}")

    # ------------------------------------------------------------- missions --
    def _mission_deliver(self, mission_rec: dict, text: str) -> str:
        """One mission report -> the SAME four-tier fallback chain the cron
        leg owns (origin -> route:target -> MYCORE_WD_CHAT -> log-only), via
        the single _origin_deliver implementation — nothing is re-copied here.
        Mission reports fire no hook event: `mission_tick` is emitted once
        per active mission per leg tick in _maybe_tick_missions (car 3).
        Reporter egress (credential/path scrub) already ran in
        mycore.mission.emit before the text arrives."""
        label = self._origin_deliver(mission_rec.get("origin"), text)
        if label and label != "none":
            self._narrate_host(text)
        return label

    def _mission_plan_status(self, plan_id: str) -> str | None:
        """Read-only observer for ONE order plan's console decision (car 3).
        Reads the SAME store the console approves in (state-root parity:
        service state == profile state dir == exchanges default), never
        writes, never executes — the approval gate itself lives untouched in
        mycore/exchanges.py. Missing plan or store trouble -> None (the
        subtask keeps waiting; a reader failure never fabricates a verdict)."""
        try:
            from . import exchanges
            for plan in exchanges.plans_list(state_dir=self.state):
                if plan.get("id") == plan_id:
                    return str(plan.get("status") or "")
        except Exception:  # noqa: BLE001 — fail-safe: unknown -> keep waiting
            return None
        return None

    def _mission_tick_hook(self, rec: dict) -> None:
        """Car 3: ONE `mission_tick` hook emission for this active mission.
        Payload carries ONLY mission id (sanitized), state (enum) and
        progress (done/total integers) — no goal text, no origin, no paths:
        the zero-echo / scrub discipline of the hook contract. Fail-soft like
        every hook fire (never raises, never blocks the leg)."""
        try:
            mid = re.sub(r"[^0-9a-z_-]", "", str(rec.get("id") or ""))[:32]
            if not mid:
                return
            state = str(rec.get("state") or "")
            if state not in mission_mod.STATES:
                state = "unknown"
            tasks = rec.get("tasks") or []
            done = sum(1 for t in tasks if isinstance(t, dict)
                       and t.get("status") == "done")
            self._fire_hooks("mission_tick", mission=mid,
                             mission_state=state,
                             mission_progress=f"{done}/{len(tasks)}")
        except Exception:  # noqa: BLE001 — a hook problem never breaks a tick
            pass

    def _maybe_tick_missions(self) -> None:
        """Mission leg (0.5.44 minimal loop, design 3.2): throttled to
        MISSION_TICK_SEC; at most one slice per tick; the mark (slice count +
        tick stamp) is persisted BEFORE execution — a crash loses at most one
        slice, never duplicates one (the cron leg's philosophy); a budget
        guard reached seals the mission with evidence and a final report
        (never a silent stop). No active mission = one fail-soft read and
        return (near-zero overhead, NO hook emission); a pause never executes
        a slice — but a user-paused mission still counts as active for the
        mission_tick hook (a configured hook observes the leg, not the
        model). Car 3 additions: approvals observed BEFORE each tick
        (paused_approve subtasks resolve on the console decision), quiet
        hours + min_interval read live from settings (save = effective), and
        exactly ONE mission_tick hook per active mission per tick. A fire
        failure never kills the poll loop."""
        nowt = self._now()
        if nowt - self._mission_check < MISSION_TICK_SEC:
            return
        self._mission_check = nowt
        # Car 7 (D11): a held mission tick executes NO slice (mark-first
        # stays intact — we return before any state mutation).
        ok, code, ctx = self._gate()
        self._leash_hold("mission", "" if ok else code, ctx)
        if not ok:
            return
        # Car B-3: background legs share ONE bucket (the owner caps "the
        # machine", not each worker) — same return-before-mutation rule.
        okc, ccode, _cctx = self._chat_gate("bg")
        self._leash_hold("mission_bg", "" if okc else ccode, _cctx)
        if not okc:
            return
        path = self.state / mission_mod.STATE_FILE_NAME
        try:
            doc = mission_mod.load(path)
        except OSError:
            return
        missions = doc.get("missions") or []
        # car A-1: a console `stop` seals the mission inside the WEB process,
        # which never talks to a chat; it leaves `report_pending` behind and
        # the four-section final report is delivered HERE, so stopping from
        # the browser reaches the phone exactly like a bot-side stop. Runs
        # BEFORE the active-mission early return, because a stopped mission
        # is terminal by construction.
        pending = [m for m in missions
                   if isinstance(m, dict) and m.get("report_pending")]
        if pending:
            self._deliver_pending_reports(doc, pending, path)
        active = [m for m in missions
                  if m.get("state") in mission_mod.ACTIVE_STATES]
        if not active:
            return                          # no active mission = no emit
        last = doc.get("last_tick")
        if isinstance(last, (int, float)) and nowt - last > MISSION_CATCHUP_SEC:
            self.log.write("MISSION_CATCHUP", f"gap={int(nowt - last)}s")
        doc["last_tick"] = nowt
        # reporter controls: live from settings (face B: save = effective)
        mis_block = self._settings_doc().get("mission")
        quiet_hours = mission_mod.settings_quiet_hours(mis_block)
        min_interval = mission_mod.settings_min_interval(mis_block)
        for rec in active:
            try:
                self._observe_approvals(doc, rec, path, nowt,
                                        quiet_hours, min_interval)
                self._tick_one_mission(doc, rec, path, nowt,
                                       quiet_hours=quiet_hours,
                                       min_interval=min_interval)
            except Exception as e:  # noqa: BLE001 — one bad mission, one line
                self.log.write("MISSION_ERR", f"id={rec.get('id', '?')}",
                               f"err={type(e).__name__}")
                try:
                    mission_mod.save(path, doc)
                except OSError:
                    pass
        # car 3: one mission_tick emission per active mission per tick
        # (payload = id/state/progress only — zero-echo, scrubbed upstream)
        for rec in active:
            self._mission_tick_hook(rec)

    def _deliver_pending_reports(self, doc: dict, recs: list[dict],
                                 path: Path) -> None:
        """Deliver the final report a console `stop` asked for (car A-1).

        Mark-first, same contract as the cron leg: the flag is cleared and
        persisted BEFORE delivery, so a crash loses one report and never
        duplicates one. Any progress fragments still sitting in the throttle
        queue are prepended — a stopped mission is terminal, so nothing else
        would ever flush them. Delivery is best-effort by design (a chat
        failure is an honest label on the event, never an exception)."""
        for rec in recs:
            try:
                text = mission_mod.fmt_final(rec, done=False)
                queued = [str(x) for x in (rec.get("report_queue") or []) if x]
                if queued:
                    text = "\n".join([*queued, text])
                    rec["report_queue"] = []
                rec.pop("report_pending", None)
                try:
                    mission_mod.save(path, doc)
                except OSError:
                    pass
                label = self._mission_deliver(rec, text)
                mission_mod.append_event(path, rec.get("id", ""), "report",
                                         {"event": "final",
                                          "delivered": label,
                                          "via": "console stop"})
                self.log.write("MISSION_FINAL", f"id={rec.get('id', '?')}",
                               "via=console_stop", f"delivered={label}")
            except Exception as e:  # noqa: BLE001 — one bad record, one line
                self.log.write("MISSION_ERR", f"id={rec.get('id', '?')}",
                               f"err={type(e).__name__}")

    def _observe_approvals(self, doc: dict, rec: dict, path: Path,
                           nowt: float, quiet_hours: str,
                           min_interval: int) -> None:
        """Car 3: poll the console decision for subtasks parked on an order
        plan (paused_approve), BEFORE the slice gate. Approval resolves the
        subtask back to pending; a refusal degrades it with a gap + report;
        when nobody waits any more the mission returns to running. Persisted
        immediately (state fold, not execution — mark-first stays about
        slices). No awaiting subtask and no paused_approve state = no-op."""
        if rec.get("state") != "paused_approve" \
                and not mission_mod.awaiting_tasks(rec):
            return
        before = rec.get("state")
        events = mission_mod.observe_approvals(rec, self._mission_plan_status,
                                               nowt)
        moved = rec.get("state") != before
        if not moved and not events:
            return
        if moved:
            mission_mod.append_event(path, rec["id"], "state",
                                     {"to": rec.get("state"),
                                      "via": "approval"})
        mission_mod.save(path, doc)
        deliver = lambda text: self._mission_deliver(rec, text)  # noqa: E731
        for ev in events:
            label = mission_mod.emit(rec, ev["kind"],
                                     mission_mod.fmt_event(rec["id"], ev),
                                     deliver, nowt,
                                     quiet_hours=quiet_hours,
                                     min_interval=min_interval)
            mission_mod.append_event(path, rec["id"], "report",
                                     {"event": ev["kind"],
                                      "delivered": label,
                                      "tier": rec.get("reporting")})
        mission_mod.save(path, doc)
        self.log.write("MISSION_APPROVE", f"id={rec.get('id', '?')}",
                       f"state={rec.get('state')}", f"events={len(events)}")

    def _tick_one_mission(self, doc: dict, rec: dict, path: Path,
                          nowt: float, *, quiet_hours: str = "",
                          min_interval: int = 0) -> None:
        """Exactly one tick of one mission: promote -> budget gate -> mark
        first -> one run_turn slice -> fold markers -> report -> persist.
        `degraded` executes like `running` (car 2 — a degraded point is a
        record on the current subtask, never a stall; set_current moves the
        queue on and the state back to running when the next subtask starts).
        `paused_approve` executes like `running` TOO (car 3): only the
        subtask parked on a pending order plan is skipped by set_current, so
        every other subtask keeps advancing while the owner decides (F4).
        Car 3 also detects a plan the slice prepared: the in-flight subtask
        suspends and the mission enters paused_approve (the approval GATE
        itself — prepare/approve/execute — lives untouched in exchanges).
        Reports go through mission_mod.emit (tier + throttle + quiet hours +
        merge + scrub) into the shared fallback chain; delivery is
        best-effort by design."""
        state = rec.get("state")
        if state == "planned":        # defensive promote (the API lands running)
            mission_mod.transition(rec, "running", nowt, reason="executor tick")
            mission_mod.append_event(path, rec["id"], "state",
                                     {"to": "running", "via": "tick"})
            state = "running"
        if state not in ("running", "degraded", "paused_approve"):
            mission_mod.save(path, doc)   # persist the mark only, no work
            return
        guard = mission_mod.budget_breach(rec, nowt)
        # P2-4: an approved `continue N` buys extra slices before the
        # max_slices guard seals the mission; each consumed slice decrements
        # the queued allowance (never an unbounded override).
        if guard == "max_slices" and int(rec.get("continue_slices") or 0) > 0:
            rec["continue_slices"] = int(rec.get("continue_slices") or 0) - 1
            guard = None
        if guard is not None:
            evidence = [mission_mod.budget_evidence(rec, guard)]
            mission_mod.transition(rec, "sealed", nowt, evidence=evidence)
            mission_mod.save(path, doc)       # seal lands BEFORE the report
            mission_mod.append_event(path, rec["id"], "sealed",
                                     {"guard": guard})
            label = mission_mod.emit(
                rec, "final", mission_mod.fmt_final(rec, done=False),
                lambda text: self._mission_deliver(rec, text), nowt,
                quiet_hours=quiet_hours, min_interval=min_interval)
            mission_mod.save(path, doc)       # persist throttle state
            self.log.write("MISSION_SEAL", f"id={rec['id']}",
                           f"guard={guard}", f"delivered={label}")
            return
        fleet_mod.begin_turn()
        # mark first: slice count + tick stamp persisted BEFORE execution
        counters = rec.setdefault("counters", {})
        counters["slices"] = int(counters.get("slices") or 0) + 1
        rec["last_tick"] = nowt
        rec["updated_at"] = nowt
        mission_mod.save(path, doc)
        mode = "plan" if not rec.get("tasks") else "exec"
        cur_id = None
        if mode == "exec":
            mission_mod.set_current(rec, nowt)
            cur = next((t for t in rec.get("tasks") or []
                        if t.get("status") == "in_progress"), None)
            cur_id = cur.get("id") if cur is not None else None
        prompt = mission_mod.build_slice_prompt(rec, mode=mode)
        # constitution stack: assembly puts SOUL.md first; the goal text only
        # ever enters the USER layer (design 3.3). Car 7: operator rules ride
        # the same stack (a slice obeys the same priority order as a chat).
        messages = build_system_stack(
            context_dirs=resolve_context_dirs(),
            user_rules=resolve_user_rules(),
            capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
            runtime_facts=cli.resolve_runtime_facts()) \
            + [{"role": "user", "content": prompt}]
        chat_fn = self.chat or ChatClient(cli.resolve_model_config(),
                                          chat_key="bg").chat
        try:
            res = run_turn(messages, chat_fn, self.registry,
                           max_iters=int(rec.get("slice_iters") or 25),
                           budget_chars=self._budget())
        except Exception as e:  # noqa: BLE001 — run_turn never raises; belt anyway
            self.log.write("MISSION_ERR", f"id={rec['id']}",
                           f"err={type(e).__name__}")
            mission_mod.save(path, doc)
            return
        mission_mod.note_model_calls(rec, res.iterations, nowt)
        rec["last_progress_at"] = nowt   # heartbeat: the slice DID work (car 3)
        output = res.text or ""
        mission_fleets = fleet_mod.take_fleets("mission")
        report_receipt = fleet_mod.receipt_text(
            mission_fleets, self._t,
            {"in_tok": res.in_tok, "out_tok": res.out_tok,
             "usage_complete": res.usage_complete})
        if mission_fleets:
            self._fleet_report(mission_fleets, mission=rec["id"])
        marks = mission_mod.parse_slice(output)
        events = mission_mod.apply_slice(rec, marks, nowt, mode=mode)
        if res.stop == "model_error":
            events.append({"kind": "error", "level": "WARN",
                           "fact": mission_mod.ZH["error_fact"],
                           "impact": mission_mod.ZH["error_impact"],
                           "next": mission_mod.ZH["error_next"]})
        mission_mod.append_event(path, rec["id"], "slice",
                                 {"n": counters["slices"], "mode": mode,
                                  "stop": res.stop, "iters": res.iterations,
                                  # car 2: delegate usage on the slice event
                                  "delegate": mission_mod.delegate_count(
                                      res.tool_log),
                                  "preview": mission_mod.scrub(output)[:300]})
        # car 3: an order plan this slice prepared and the console has NOT
        # approved yet parks the in-flight subtask — the mission enters
        # paused_approve while every other subtask keeps ticking (F4). The
        # decision report (kind=decision: all tiers, throttle/quiet bypass)
        # tells the owner to approve in the console's exchange panel.
        if report_receipt:
            events.append({"kind": "fleet", "level": "INFO",
                           "fact": report_receipt, "impact": "",
                           "next": ""})
        if mode == "exec" and cur_id:
            plan_ids = mission_mod.approval_plan_ids(res.tool_log)
            pending = [p for p in plan_ids
                       if self._mission_plan_status(p) == "pending"]
            if pending:
                target = next((t for t in rec.get("tasks") or []
                               if t.get("id") == cur_id), None)
                was_state = rec.get("state")
                if target is not None \
                        and mission_mod.suspend_for_approval(rec, target,
                                                             pending, nowt):
                    if rec.get("state") != was_state:
                        mission_mod.append_event(
                            path, rec["id"], "state",
                            {"to": "paused_approve", "via": "slice",
                             "plans": pending})
                    events.append({
                        "kind": "decision", "level": "WARN",
                        "fact": mission_mod.ZH["approve_fact"].format(
                            p=", ".join(pending)),
                        "impact": mission_mod.ZH["approve_impact"],
                        "next": mission_mod.ZH["approve_next"]})
        finished = mode == "exec" and mission_mod.should_finish(rec, marks)
        if finished:
            # P0 unified result verifier: a mission may not seal as done while
            # a file it generated during its lifetime fails verification.
            try:
                from . import verifier as _verifier
                _ver = _verifier.verify_recent(rec.get("created_at") or 0)
                if not _ver.get("ok") and _ver.get("checked"):
                    finished = False
                    bad = [Path(str(r.get("path") or "")).name
                           for r in _ver.get("failed") or []]
                    msg = ("generated file check failed: "
                           + ", ".join(sorted(set(bad))[:5]))
                    rec.setdefault("gaps", [])
                    if msg not in rec["gaps"]:
                        rec["gaps"].append(mission_mod.scrub(msg))
                    events.append({
                        "kind": "degraded", "level": "WARN",
                        "fact": mission_mod.ZH["degraded_fact"].format(
                            g=mission_mod.scrub(msg)[:200]),
                        "impact": mission_mod.ZH["degraded_impact"],
                        "next": mission_mod.ZH["degraded_next"]})
            except Exception:  # noqa: BLE001 — never break the mission loop
                pass
        if finished:
            mission_mod.transition(rec, "done", nowt)
            mission_mod.append_event(path, rec["id"], "state",
                                     {"to": "done", "via": "slice"})
        deliver = lambda text: self._mission_deliver(rec, text)  # noqa: E731
        for ev_index, ev in enumerate(events):
            report_body = mission_mod.fmt_event(rec["id"], ev)
            if report_receipt and ev_index == 0:
                report_body = report_body.rstrip() + "\n\n" + report_receipt
            label = mission_mod.emit(rec, ev["kind"], report_body,
                                     deliver, nowt,
                                     quiet_hours=quiet_hours,
                                     min_interval=min_interval)
            mission_mod.append_event(path, rec["id"], "report",
                                     {"event": ev["kind"],
                                      "delivered": label,
                                      "tier": rec.get("reporting")})
        if finished:
            label = mission_mod.emit(rec, "final",
                                     mission_mod.fmt_final(rec, done=True),
                                     deliver, nowt,
                                     quiet_hours=quiet_hours,
                                     min_interval=min_interval)
            mission_mod.append_event(path, rec["id"], "report",
                                     {"event": "final", "delivered": label,
                                      "tier": rec.get("reporting")})
        tasks = rec.get("tasks") or []
        done_n = sum(1 for t in tasks if t.get("status") == "done")
        self.log.write("MISSION_SLICE", f"id={rec['id']}",
                       f"n={counters['slices']}", f"mode={mode}",
                       f"stop={res.stop}", f"iters={res.iterations}",
                       f"tasks={done_n}/{len(tasks)}")
        mission_mod.save(path, doc)

    # ------------------------------------------------------------ channels --
    def _channel_map(self) -> dict:
        """Route adapters for this evaluation: the injected dict (tests) or
        freshly built from web/settings.json with the SERVICE state root, so
        cursors, sessions and the log share one directory. Settings values
        are only read, never logged."""
        if self.channels is not None:
            return self.channels
        cfg = dict(self._settings_doc())
        cfg["state_dir"] = str(self.state)
        return channels_mod.load_channels(self.repo, cfg)

    @staticmethod
    def _channel_allow(route_cfg: object) -> frozenset[str]:
        """`channels.<route>.allow` -> accepted senders. Fail-closed: a
        missing block, a non-list, or non-string entries all yield the empty
        set, which denies every inbound message (same rule as ALLOW_ENV)."""
        if not isinstance(route_cfg, dict):
            return frozenset()
        raw = route_cfg.get("allow")
        if not isinstance(raw, list):
            return frozenset()
        return frozenset(v for v in raw if isinstance(v, str))

    def _channel_send(self, chan, route: str, target: str, text: str) -> bool:
        """One outbound channel reply — the dry-run contract mirrors _send:
        evaluated, previewed and logged, never transmitted. Returns True on
        an accepted delivery (or a dry-run), False on an honest failure."""
        who = f"route={route} chat={redact_chat(target)}"
        if self.dry_run:
            preview = _scrub_paths(text)[:120]
            self.log.write("DRYRUN_SEND", who, f"chars={len(text)}")
            print(f"[dry-run] would send {who} chars={len(text)} "
                  f"preview={preview!r}")
            return True                       # dry-run counts as delivered
        try:
            ok = bool(chan.send(target, text))
        except Exception as e:  # noqa: BLE001 — adapters promise never to raise
            self.log.write("CHANNEL_SEND_FAIL", who, f"err={type(e).__name__}")
            return False
        if ok:
            self.log.write("CHANNEL_SEND_OK", who, f"chars={len(text)}")
        else:
            self.log.write("CHANNEL_SEND_FAIL", who)
        return ok

    def _drain_channel_files(self, chan, route: str, target: str) -> None:
        """The channel twin of _drain_files (file car): staged files leave
        over the SAME route that just answered — native file delivery when
        the adapter advertises send_files, else the base class's honest
        text fallback. Failure only logs; the delivered text is untouched."""
        try:
            from . import filebox
        except Exception:  # noqa: BLE001 — module absent = no-op
            return
        try:
            items = filebox.drain_outbox()
        except Exception as e:  # noqa: BLE001 — drain must never bubble up
            self.log.write("FILE_DRAIN_FAIL", f"route={route}",
                           f"err={type(e).__name__}")
            return
        if not items:
            return
        who = f"route={route} chat={redact_chat(target)}"
        for item in items:
            try:
                path, name = Path(item[0]), str(item[1])
            except Exception:  # noqa: BLE001 — malformed entry: skip, keep going
                continue
            if self.dry_run:
                self.log.write("DRYRUN_SEND_FILE", who, f"name={name}")
                continue
            try:
                ok = bool(chan.send_file(target, path, name=name))
            except Exception as e:  # noqa: BLE001 — adapters promise never to raise
                self.log.write("FILE_DRAIN_FAIL", who, f"name={name}",
                               f"err={type(e).__name__}")
                continue
            if ok:
                self.log.write("SEND_FILE_OK", who, f"name={name}")
            else:
                self.log.write("FILE_DRAIN_FAIL", who, f"name={name}")

    def _handle_channel_inbound(self, route: str, chan, inbound,
                                allow: frozenset[str]) -> None:
        """One inbound message -> allowlist gate -> the SAME command/pipeline
        path as Telegram -> reply through the SAME route. The conversation
        key is Inbound.key (str, `route:sender`): session jsonl, /model
        override and cron origins all live under that string."""
        sender = str(getattr(inbound, "sender", "") or "")
        key = str(getattr(inbound, "key", None) or f"{route}:{sender}")
        # Car AD-1: a bridge is keyed by the REPLY TARGET — the address a
        # mirror must be sent to (and the conversation a person sees). When
        # this message belongs to a bridged one, the whole turn runs under
        # that member key, so _session_path maps it to the shared transcript
        # and the mirror knows which member the origin was.
        if self._bridge_cfg()["bridges"]:
            member = bridges_mod.inbound_member(
                route, sender, getattr(inbound, "target", ""))
            if member is not None and self._bridge_stem(member) is not None:
                key = member
        if sender not in allow:
            nowt = self._now()
            last = self._deny_stamp.get(key)
            if last is None or nowt - last >= DENY_WARN_THROTTLE:
                self._deny_stamp[key] = nowt
                self.log.write("CHANNEL_DENY", f"route={route}",
                               f"sender={redact_chat(sender)}",
                               "reason=not-in-allowlist")
            return                                   # no reply, ever
        text = str(getattr(inbound, "text", "") or "").strip()
        if not text:
            return
        target = str(getattr(inbound, "target", "") or "")
        self.log.write("CHANNEL_IN", f"route={route}",
                       f"sender={redact_chat(sender)}", f"chars={len(text)}")
        try:
            if text.startswith("/"):
                reply = self._command(key, text)
            else:
                reply = self._pipeline(key, text)
        except Exception as e:  # noqa: BLE001 — one bad message, one line
            self.log.write("CHANNEL_ERR", f"route={route}",
                           f"chat={redact_chat(key)}", f"err={type(e).__name__}")
            reply = self._t("err.internal")
        if reply:
            self._channel_send(chan, route, target, reply)
            if not text.startswith("/"):
                # Car AD-1: the origin member was answered on its own route
                # first; the other members of the same bridge get the text
                # copy now (a command is never mirrored).
                self._mirror_turn(key, route, text, reply)
        # File car: whatever send_file staged during this turn leaves on
        # the SAME route (even when the reply itself was empty).
        self._drain_channel_files(chan, route, target)

    # ------------------------------------------------- acquisition pipeline ---
    def _pipeline_brain(self, settings: dict | None = None):
        """The drafting brain for the pipeline leg, or None (the template).
        Built ONLY when `pipeline.drafting` is "model" — the shipped default
        constructs nothing, so the leg cannot call a model by accident."""
        try:
            from mycore import pipeline_brain
        except Exception:  # noqa: BLE001 — module absent = the template
            return None
        try:
            return pipeline_brain.make_brain(settings)
        except Exception:  # noqa: BLE001 — never break the loop
            return None

    def _maybe_pipeline(self) -> None:
        """Acquisition-pipeline leg (pipeline car): at most once per
        `pipeline.interval_min` while the block is enabled. It sources,
        qualifies and drafts ONLY — ``pipeline.auto_tick`` takes no channel
        parameter, so this leg cannot send by construction; a send needs the
        owner's per-message click in the console. Fail-soft: any failure is one
        PIPELINE_ERR line and the loop continues (the other legs' contract)."""
        try:
            doc_settings = self._settings_doc()
        except Exception as e:        # noqa: BLE001 — never break the loop
            self.log.write("PIPELINE_ERR", "phase=settings",
                           f"err={type(e).__name__}")
            return
        block = pipeline_mod.normalize(doc_settings)
        if not block["enabled"]:
            return
        nowt = self._now()
        if nowt - self._pipe_check < block["interval_min"] * 60:
            return
        self._pipe_check = nowt
        try:
            # ONE read-modify-write under the shared mutation lock: the console
            # (another process) may be sending right now, and a stale save here
            # could overwrite a `sent` status — which would breach the daily cap
            # on the next send (auditor P2-1, cross-process layer).
            with pipeline_mod.mutation_lock():
                doc = pipeline_mod.load()
                report = pipeline_mod.auto_tick(
                    doc, doc_settings, now=nowt,
                    brain=self._pipeline_brain(doc_settings))
                pipeline_mod.save(doc)
        except Exception as e:        # noqa: BLE001 — one line, loop survives
            self.log.write("PIPELINE_ERR", f"err={type(e).__name__}")
            return
        if report.get("sourced") or report.get("qualified") \
                or report.get("drafted"):
            self.log.write("PIPELINE_TICK", f"sourced={report.get('sourced')}",
                           f"qualified={report.get('qualified')}",
                           f"drafted={report.get('drafted')}")

    def _observe_pipeline_reply(self, route: str, inbound) -> None:
        """Pipeline car: an inbound message from a KNOWN lead is classified for
        the owner's review BEFORE the channel allowlist gate — recording a
        triage row is a local state write, never a reply, so it does not touch
        the fail-closed allowlist contract that governs model answers. Unknown
        senders are not tracked at all. Never sends, never answers."""
        if route != "email":
            return
        try:
            doc_settings = self._settings_doc()
            if not pipeline_mod.normalize(doc_settings)["enabled"]:
                return
            text = str(getattr(inbound, "text", "") or "")
            subject = text.splitlines()[0] if text else ""
            with pipeline_mod.mutation_lock():   # same RMW discipline as the tick
                doc = pipeline_mod.load()
                row = pipeline_mod.observe_inbound(
                    doc, getattr(inbound, "sender", ""), subject, text,
                    now=self._now())
                if row is not None:
                    pipeline_mod.save(doc)
            if row is not None:
                self.log.write("PIPELINE_REPLY", f"cls={row['cls']}",
                               f"lead={row['lead_id']}")
        except Exception as e:        # noqa: BLE001 — one line, loop survives
            self.log.write("PIPELINE_ERR", "phase=reply",
                           f"err={type(e).__name__}")

    def _maybe_poll_channels(self) -> None:
        """Channel inbound leg: throttled to CHANNEL_POLL_SEC; poll every
        route once, gate each message on its allowlist (fail-closed), answer
        in place. Every failure mode maps to one CHANNEL_* line and a skip —
        a broken route, a bad settings file or a crashing turn never kills
        the main loop (the reflect/cron legs' philosophy)."""
        nowt = self._now()
        if nowt - self._chan_check < CHANNEL_POLL_SEC:
            return
        self._chan_check = nowt
        try:
            route_map = self._channel_map()
            cfg_doc = self._settings_doc().get("channels")
        except Exception as e:  # noqa: BLE001 — a config error costs one line
            self.log.write("CHANNEL_ERR", "phase=load", f"err={type(e).__name__}")
            return
        block = cfg_doc if isinstance(cfg_doc, dict) else {}
        for route, chan in route_map.items():
            try:
                items = chan.poll()
            except Exception as e:  # noqa: BLE001 — one bad route, one line
                self.log.write("CHANNEL_ERR", f"route={route}", "phase=poll",
                               f"err={type(e).__name__}")
                continue
            if not isinstance(items, list):
                continue
            allow = self._channel_allow(block.get(route))
            for inbound in items:
                self._observe_pipeline_reply(route, inbound)
                try:
                    self._handle_channel_inbound(route, chan, inbound, allow)
                except Exception as e:  # noqa: BLE001 — one bad message, one line
                    self.log.write("CHANNEL_ERR", f"route={route}",
                                   f"err={type(e).__name__}")

    # ------------------------------------------------------------ turn ------
    # ------------------------------------- queueing steering (TG producer) --
    def _steer_target(self, upd: dict, session_key: int | str) -> str | None:
        """The queue key for `upd` when it MAY be steered into the session
        `session_key` that is running, else None (the update rides the
        journal and the normal pipeline after this turn). Fail-closed at
        every gate: only a plain NON-command text from the ALLOWLIST for
        the SAME session/topic qualifies — commands, media, other
        topics/chats and unauthorized senders keep their exact existing
        semantics, merely deferred to the end of the turn."""
        msg = upd.get("message")
        if not isinstance(msg, dict):
            return None
        text = msg.get("text")
        if not isinstance(text, str) or not text.strip():
            return None
        if text.strip().startswith("/"):
            return None
        frm = msg.get("from")
        if not isinstance(frm, dict) or frm.get("id") not in self.allowlist:
            return None
        chat = msg.get("chat")
        if not isinstance(chat, dict):
            return None
        cid = chat.get("id")
        if not isinstance(cid, int) or isinstance(cid, bool):
            return None
        tid = msg.get("message_thread_id")
        if not isinstance(tid, int) or isinstance(tid, bool):
            tid = None
        if (f"{cid}:{tid}" if tid is not None else cid) != session_key:
            return None
        return tg_turn_key(self._session_path(session_key))

    def _journal_holds(self, uid: int) -> bool:
        """True when the inbound journal already owns `uid` (a redelivery
        after a restart must not be handled twice). A damaged journal is
        one honest line and False: refusing here would strand the update
        forever, and the drain that owns those entries cannot run either."""
        try:
            return self._inbound.contains(uid)
        except SteerError as e:
            self.log.write("INBOUND_ERR", "phase=contains", f"code={e.code}")
            return False

    def _steer_one(self, upd: dict, uid: int, session_key: int | str) -> None:
        """Record ONE fetched update durably (called with the offset lock
        held): same-session plain text goes to the queue, everything else —
        another session/topic, a command, media, a refused admission —
        keeps its full update in the inbound journal. The shared offset
        advances past `uid` only after that record is on disk; a storage
        failure propagates (SteerError) and leaves the offset untouched,
        so Telegram redelivers instead of confirming an unrecorded update.
        """
        if self._offset is not None and uid < self._offset:
            return                             # the main loop claimed it
        if self._inbound.contains(uid):
            self._offset = max(self._offset or 0, uid + 1)
            return                             # already recorded (redelivery)
        msg = upd.get("message")
        cid = (msg.get("chat", {}).get("id")
               if isinstance(msg, dict) and isinstance(msg.get("chat"), dict)
               else None)
        chat = (redact_chat(cid) if isinstance(cid, int)
                and not isinstance(cid, bool) else "unknown")
        kind = _inbound_kind(msg) if isinstance(msg, dict) else "other"
        key = self._steer_target(upd, session_key)
        if key is not None:
            admitted = False
            try:
                self._steer_q.enqueue(key, msg["text"].strip(), uid=uid)
                admitted = True
            except SteerError as e:
                # Admission refused (suppressed / full / over-long / ledger
                # unavailable) or the queue unreadable: fall back to the
                # journal — the update is still durably owned and rides the
                # normal pipeline after this turn, exactly as it would
                # have without the producer.
                self.log.write("STEER_IN", f"chat={chat}", f"kind={kind}",
                               "dest=wait", f"code={e.code}")
            if admitted:
                # A journal failure here propagates (offset untouched): the
                # queued uid idempotency makes the redelivery a dup, never
                # a second item — and the wait-record below must never run
                # for text the queue already owns.
                self._inbound.record(uid, "steer")
                self._offset = max(self._offset or 0, uid + 1)
                self.log.write("STEER_IN", f"chat={chat}", f"kind={kind}",
                               "dest=steer", f"key={key}")
                return
        else:
            self.log.write("STEER_IN", f"chat={chat}", f"kind={kind}",
                           "dest=wait")
        self._inbound.record(uid, "wait", update=upd)   # raises on failure
        self._offset = max(self._offset or 0, uid + 1)

    def _steer_tick(self, session_key: int | str | None) -> None:
        """One producer probe (module docstring: queueing steering, TG
        leg). Runs on the typing-heartbeat thread while the main loop is
        blocked in this turn: a NON-blocking getUpdates from the shared
        offset, then — under the offset lock, so the main loop's claim can
        never race it — steer the same session's plain text, journal the
        rest, and advance the offset only past durably recorded updates.
        Never starts a turn, never raises into the beat: any failure is
        one honest log line and the batch stops with the offset where it
        is (the main loop keeps those updates for after the turn).
        """
        if not self._steer_on or session_key is None:
            return
        with self._offset_lock:
            if not self._turn_live:
                return                 # not yet live, or the turn ended
            # NEVER ack the update the main loop is handling right now: it
            # has no durable record yet, so a crash mid-turn must still
            # redeliver it (the pre-producer contract). Everything below
            # the in-flight uid is finished or journal-owned and safe to
            # confirm; with no turn in flight the shared offset is exactly
            # the pre-producer "next fetch" value.
            snap = (self._in_flight if self._in_flight is not None
                    else self._offset)
        try:
            updates = self.tg.get_updates(offset=snap, timeout=0)
        except Exception as e:  # noqa: BLE001 — a probe must never break a beat
            self._steer_poll_err += 1
            detail = str(e)[:120] if isinstance(e, TgError) else type(e).__name__
            self.log.write("STEER_POLL_ERR", f"n={self._steer_poll_err}",
                           f"err={detail}")
            return
        if self._steer_poll_err:
            # recovery is observable here too (the POLL_RECOVER convention).
            self.log.write("STEER_POLL_RECOVER", f"n={self._steer_poll_err}")
            self._steer_poll_err = 0
        for upd in updates:
            if not isinstance(upd, dict):
                continue
            uid = upd.get("update_id")
            if not isinstance(uid, int) or isinstance(uid, bool):
                continue               # not ackable: the main loop owns it
            try:
                with self._offset_lock:
                    if not self._turn_live:
                        break          # turn ended mid-probe: stop claiming
                    self._steer_one(upd, uid, session_key)
            except SteerError as e:
                self.log.write("STEER_TICK_ERR", f"code={e.code}")
                break
            except Exception as e:  # noqa: BLE001 — belt: one line, stop
                self.log.write("STEER_TICK_ERR", f"err={type(e).__name__}")
                break

    def _drain_inbound(self) -> list[dict]:
        """The journal's pending entries, oldest first (run loop only).
        A missing journal costs one stat; a damaged one is one honest line
        and NO drain — the entries stay put instead of being guessed at."""
        try:
            if not self._inbound.path.exists():
                return []
            items = self._inbound.pending()
        except SteerError as e:
            self.log.write("INBOUND_ERR", "phase=drain", f"code={e.code}")
            return []
        if items:
            self.log.write("INBOUND_DRAIN", f"n={len(items)}")
        return items

    def _typing_heartbeat(self, chat_id: int | str,
                          session_key: int | str | None = None):
        """Start a best-effort `typing` indicator for one pipeline turn and
        return the stop callable (always `finally`-stopped by _pipeline).

        Contract: dry-run sends nothing; a transient failure (no token,
        offline, rate limit) no longer kills the beat on the first miss —
        failures are counted and retried every TYPING_INTERVAL_SEC, and
        only TYPING_FAIL_MAX consecutive failures stop the loop, with one
        `TYPING_FAIL chat=… n=…` line so a dead beat is diagnosable
        (owner 2026-11-13: the old silent-by-design stop hid a whole-turn
        typing outage behind one dropped request). A lost heartbeat must
        never cost a reply: the beat only ever logs and returns. The first
        beat fires on the daemon thread right away (the model call
        overlaps it), then repeats every TYPING_INTERVAL_SEC until the
        stop callable runs.

        The beat thread is ALSO the TG steering producer's host (module
        docstring): after each interval it runs one non-blocking
        getUpdates probe — from the SECOND beat on, so a short turn pays
        nothing and the turn-start queue take has already happened. The
        probe fails soft (one log line, the beat goes on); a slow probe
        only stretches the next typing beat, never the turn.
        """
        if self.dry_run or not isinstance(chat_id, int):
            # Channel turns carry str session keys: typing is a Telegram-only
            # action (numeric chat id) and never a channel reply path.
            return lambda: None
        stop = threading.Event()

        def beat() -> None:
            fails = 0
            while True:
                try:
                    self.tg.send_chat_action(chat_id, "typing")
                    fails = 0
                except Exception:  # noqa: BLE001 — transient, retry until the cap
                    fails += 1
                    if fails >= TYPING_FAIL_MAX:
                        self.log.write("TYPING_FAIL", f"chat={redact_chat(chat_id)}",
                                       f"n={fails}")
                        return
                if stop.wait(TYPING_INTERVAL_SEC):
                    return
                if session_key is not None:
                    self._steer_tick(session_key)   # the producer probe

        threading.Thread(target=beat, name="typing-heartbeat",
                         daemon=True).start()
        return stop.set

    def _fire_hooks(self, event: str, chat_id: int | str | None = None,
                    tool: str | None = None, *, mission: str | None = None,
                    mission_state: str | None = None,
                    mission_progress: str | None = None) -> None:
        """Event hook (car 4a): fire the settings `hooks` block for `event`
        on a background thread — never blocks, never raises, never echoes
        output (mycore.hooks contract). `chat_id` is redacted here (service
        log discipline) before it reaches the hook environment. The three
        `mission*` kwargs feed only the mission_tick event (car 3): id/state/
        progress, already sanitized by the caller."""
        try:
            hooks_mod.fire(event, repo=self.repo,
                           chat=redact_chat(chat_id) if chat_id is not None else None,
                           tool=tool, mission=mission,
                           mission_state=mission_state,
                           mission_progress=mission_progress,
                           log=self.log.write)
        except Exception:  # noqa: BLE001 — a hook problem never breaks a turn
            pass

    def _fleet_report(self, fleets: list, chat_id: int | str | None = None,
                      mission: str | None = None) -> None:
        """One `FLEET` service-log line (the console Live Stream renders it)
        plus the `fleet` hook event — fired once per turn that dispatched
        sub-agent clones, exactly where the split receipt is delivered.
        Never raises: reporting must never break a reply."""
        try:
            clones = sum(len(f.get("clones") or []) for f in fleets)
            facts = [f"fleets={len(fleets)}", f"clones={clones}"]
            if mission:
                facts.append(f"mission={mission}")
            self.log.write("FLEET", *facts)
            self._fire_hooks("fleet", chat_id, mission=mission)
        except Exception:  # noqa: BLE001 — a report problem never breaks a turn
            pass

    def _pipeline(self, chat_id: int | str, text: str,
                  session_key: int | str | None = None, *,
                  thread_id: int | None = None, stream: bool = False) -> str:
        """Session load -> body stack -> run_turn -> persisted delta -> reply.

        Returns the final reply text (honest short lines on failure); the
        caller performs the single send. Commands never enter here, so the
        typing heartbeat covers exactly the long part (model + tools), and
        the scheduler origin is pinned for the whole turn (a `cron` tool
        call inside it records this chat as the job's delivery target).

        `session_key` (car 4a-M3) overrides ONLY which session file the turn
        reads/persists — the forum-topic key "{cid}:{tid}". Chat identity
        (typing beat, cron origin, hooks, log lines, /model override) stays
        `chat_id`; None = chat-level session (unchanged behavior). Cross-topic
        context transfer is v1 out of scope: topics are isolated on purpose.
        """
        # Car 7 (D11): the gate runs BEFORE the typing beat — a held turn
        # answers one honest line and never reaches the model.
        allowed, code, ctx = self._gate()
        if not allowed:
            self.log.write("TURN_HELD", f"chat={redact_chat(chat_id)}",
                           f"reason={code}")
            if code == "paused":
                return self._t("err.paused")
            return self._t("err.budgetUsd" if code == "budget_usd"
                           else "err.budgetTokens",
                           used=(f"{float(ctx.get('used') or 0):.2f}"
                                 if code == "budget_usd"
                                 else f"{int(ctx.get('used') or 0):,}"),
                           limit=(f"{float(ctx.get('limit') or 0):.2f}"
                                  if code == "budget_usd"
                                  else f"{int(ctx.get('limit') or 0):,}"))
        stop_base = leash.stop_baseline()   # car 7: STOP kills THIS turn
        # Car B-3: the per-chat cap — same entry point as the pause/budget
        # gate, one honest message, never silence. Checked BEFORE the typing
        # beat so a held turn costs no network call at all.
        okc, ccode, cctx = self._chat_gate(f"tg:{chat_id}")
        if not okc:
            self.log.write("TURN_HELD", f"chat={redact_chat(chat_id)}",
                           f"reason={ccode}")
            return self._t("err.budgetChat",
                           used=(f"{float(cctx.get('used') or 0):.2f}"
                                 if cctx.get("unit") == "usd"
                                 else f"{int(cctx.get('used') or 0):,}"),
                           limit=(f"{float(cctx.get('limit') or 0):.2f}"
                                  if cctx.get("unit") == "usd"
                                  else f"{int(cctx.get('limit') or 0):,}"),
                           unit="USD" if cctx.get("unit") == "usd"
                           else "tokens")
        # Queueing steering (batch 4-2): the producer probe rides the
        # typing heartbeat for THIS session, and `_turn_live` (set by the
        # run's own start take, cleared in the finally under the same lock)
        # keeps the probe off the turn-start window AND off the moment after
        # the turn ended — either way such an update stays with the main
        # loop and runs normally.
        steer_key = session_key if session_key is not None else chat_id
        stop_beat = self._typing_heartbeat(chat_id, session_key=steer_key)
        scheduler.set_origin(chat_id)   # cron tool remembers where it was asked
        self._fire_hooks("turn_start", chat_id)
        try:
            return self._pipeline_body(chat_id, text, session_key=session_key,
                                       stop_base=stop_base,
                                       thread_id=thread_id, stream=stream)
        finally:
            stop_beat()
            with self._offset_lock:
                self._turn_live = False
            scheduler.clear_origin()
            self._fire_hooks("turn_end", chat_id)

    def _pipeline_body(self, chat_id: int, text: str,
                       session_key: int | str | None = None,
                       stop_base: int = 0, *,
                       thread_id: int | None = None,
                       stream: bool = False) -> str:
        # Every pipeline turn starts preview-clean: a command turn, a gate
        # hold or an exception between turns can never leak a stale preview
        # into a later delivery.
        self._tw = None
        fleet_mod.begin_turn()
        cfg = self._model_for_chat(chat_id)
        path = self._session_path(session_key if session_key is not None
                                  else chat_id)
        sess = Session(path)
        history = sess.load()
        if not history and not sess.meta():        # fresh (or garbage-only) file
            sess = Session.create(path, meta={"model": cfg.model})
            history = []
        history = [m for m in history if m.get("role") != "system"]
        # A FORGOTTEN message never reaches the model (D31): the model's own
        # context is a READ path like any other, and the suppression applies
        # the moment the tombstone exists (no restart, no tick).
        history = visible_session_messages(history, directory=self.sessions)

        # Car A-5 (token economy): a STATE question — which tools exist, is a
        # credential present, what version/model is running, what today cost —
        # is answered from local directories: no model call, no tokens. The
        # leash gate already ran in _pipeline, and the exchange is written to
        # the SAME session file as an ordinary pair of rows, so the transcript
        # stays honest; the ZERO_TOKEN line says why this turn was free.
        te_settings = self._settings_doc()
        te_block = tokenecon.settings_block(te_settings)
        zero = tokenecon.try_answer(
            text, registry=self.registry,
            version=tokenecon.version_string(), model=cfg.model,
            t=self._t, block=te_block)
        if zero is not None:
            self.log.write("ZERO_TOKEN", f"chat={redact_chat(chat_id)}",
                           f"kind={zero['kind']}", "calls_saved=1",
                           f"chars={len(text or '')}")
            try:
                sess.append_many([{"role": "user", "content": text},
                                  {"role": "assistant",
                                   "content": zero["text"]}])
            except OSError as e:  # noqa: BLE001 — an answer still leaves
                self.log.write("SESSION_APPEND_ERR",
                               f"chat={redact_chat(chat_id)}",
                               f"err={type(e).__name__}")
            return zero["text"]

        # Car 4 (D6) call site 4 — the model router (TG interactive leg).
        # A stored /model override is the operator's explicit choice and
        # wins; every other non-success outcome leaves cfg untouched, so a
        # turn never fails (or even notices) because of a decision request.
        # Hotfix 0.5.76: runs BEFORE the stack build so the injected
        # [runtime facts] slot names the ROUTED model, not the pre-router
        # one (router only rewrites cfg — messages/history untouched).
        if not self._read_override(chat_id):
            decision.apply_router(cfg, {"source": "telegram",
                                        "chars": len(text or "")})

        # Car A-5 (token economy): two-stage tool schemas plus the capability
        # snapshot. Both are TURN-scoped — `lazy_state` is handed back in the
        # finally that closes this turn, and a turn that armed nothing behaves
        # byte-for-byte as before (design §4/§5).
        te_cfg = tokenecon.safe_config(te_block)[0]
        lazy_state = tokenecon.arm_lazy(self.registry, te_block)
        if lazy_state.get("armed"):
            self.log.write("TOOL_LAZY", f"chat={redact_chat(chat_id)}",
                           f"core={lazy_state.get('core', 0)}",
                           f"total={lazy_state.get('total', 0)}")
        digest_text = None
        if te_cfg["digest"]:
            digest_text = tokenecon.digest(
                registry=self.registry, roster=bool(lazy_state.get("armed")),
                version=tokenecon.version_string(), model=cfg.model)
        stack = build_system_stack(
            context_dirs=resolve_context_dirs(),
            user_rules=resolve_user_rules(),
            capability_path=resolve_capability_path(),
            cast_style=resolve_cast_style(),
            peer_rule=resolve_peer_rule(),
            runtime_facts=cli.resolve_runtime_facts(cfg.model),
            capability_digest=digest_text)
        messages = stack + history
        pre_ids = {id(m) for m in messages}

        # Queueing steering (batch 4-2, the Telegram leg's consumer): what
        # the producer queued while a PREVIOUS run of this session worked
        # lands before the owner's own row (chronological), after a
        # `recover` that closes that run's crash window (rows in the
        # transcript -> committed, missing -> back to pending). Fail-closed:
        # an unreadable queue or ledger logs one reason word and injects
        # NOTHING — the items stay queued. An empty queue costs two fast
        # path reads: no file, no ledger, no settings (short-turn rule).
        key = tg_turn_key(path)
        taken: list[dict] = []
        try:
            self._steer_q.recover(
                key, [m.get("content") for m in history
                      if m.get("role") == "user"
                      and isinstance(m.get("content", ""), str)])
            decided = self._steer_q.take(key)
        except SteerError as e:
            self.log.write("STEER", "phase=start", f"code={e.code}")
            decided = []
        live = [i for i in decided if not i.get("dropped")]
        for item in live:
            messages.append({"role": "user", "content": item["text"]})
            taken.append(item)
        if decided:
            self.log.write("STEER", "phase=start", f"merged={len(live)}",
                           f"dropped={len(decided) - len(live)}")
        # The run is live from HERE on: the start batch is taken, so whatever
        # the producer probe claims from now on can only merge mid-run.
        with self._offset_lock:
            self._turn_live = True

        messages.append({"role": "user", "content": text})

        def steer_take() -> list[str]:
            """The run's merge point (loop.run_turn's `steer`): one cheap
            queue read first — an empty queue costs one read and touches
            neither ledger nor settings (batch 4-2's zero-overhead rule) —
            then the leash gate (a held run takes no instruction, exactly
            as it holds a NEW turn), then take. A refusal or an unreadable
            queue injects NOTHING and leaves the items queued: fail-closed
            is the queue's contract, never the loop's."""
            if not self._steer_q.remaining(key):
                return []
            if not self._gate()[0]:
                return []
            try:
                items = self._steer_q.take(key)
            except SteerError as e:
                self.log.write("STEER", "phase=merge", f"code={e.code}")
                return []
            if not items:
                return []
            kept = [i for i in items if not i.get("dropped")]
            taken.extend(kept)
            self.log.write("STEER", "phase=merge", f"merged={len(kept)}",
                           f"dropped={len(items) - len(kept)}")
            return [i["text"] for i in kept]

        chat_fn = self.chat or ChatClient(cfg, chat_key=f"tg:{chat_id}").chat
        self.log.write("TURN_START", f"chat={redact_chat(chat_id)}",
                       f"model={cfg.model}", f"history={len(history)}")

        # backlog (owner 2026-11-02): TG typewriter preview — only for the
        # TG legs (stream=True), never in dry-run (the ordinary DRYRUN_SEND
        # covers delivery) and never for channel routes (no edit concept).
        tw: _Typewriter | None = None
        if stream and not self.dry_run:
            tw = _Typewriter(
                send=lambda t: self.tg.send_message(chat_id, t,
                                                    thread_id=thread_id),
                edit=lambda mid, t: self.tg.edit_message(chat_id, mid, t),
                log=self.log, chat=redact_chat(chat_id))
            self._tw = tw

        def on_event(kind: str, data: dict) -> None:
            # Names only — tool ARGUMENTS may carry machine paths, never logged.
            if kind == "tool_call":
                self.log.write("TOOL", f"chat={redact_chat(chat_id)}",
                               f"name={data.get('name', '?')}")
                # Car N-B: recording point THREE — the tool the agent really
                # called (a name only; its arguments may carry paths).
                self._usage(f"tool:{data.get('name') or ''}")
                self._fire_hooks("tool_call", chat_id,
                                 tool=str(data.get("name", ""))[:64])
            elif kind == "compact":
                self.log.write("COMPACT", f"folded={data.get('folded', 0)}")
                self._fire_hooks("compact", chat_id)
            elif kind == "compact_preflight":
                ts = data.get("task_state") or {}
                self.log.write("COMPACT_PREP",
                               f"chat={redact_chat(chat_id)}",
                               f"artifacts={ts.get('artifacts', 0)}",
                               f"open={ts.get('open_items', 0)}")

        def on_failover(facts: dict) -> None:
            """Car B-5 (D-04): a dead primary is one honest log line, never
            silence. Hosts + an error class only (a URL's path/query and every
            key stay out of the log)."""
            self.log.write("MODEL_FAILOVER",
                           f"chat={redact_chat(chat_id)}",
                           f"to={str(facts.get('to') or '?')[:64]}",
                           f"attempt={facts.get('attempt', '?')}",
                           f"reason={str(facts.get('reason') or 'error')[:40]}")

        def _on_rate_limit(info: dict) -> bool:
            """P2-1: persist ONE pending continuation for this chat; the beat
            tick (or the cancel shared command) resumes or drops it."""
            try:
                from . import ratelimit as _rl
                _rl.schedule(f"tg-{chat_id}|{session_key or chat_id}",
                             float(info.get("wait_sec") or 30.0),
                             "", self._now())
                self._rate_resume[chat_id] = {
                    "text": text, "session_key": session_key,
                    "thread_id": thread_id, "stream": stream,
                    "due": self._now() + float(info.get("wait_sec") or 30.0)}
                self.log.write("RATE_LIMIT", f"chat={redact_chat(chat_id)}",
                               f"wait={int(info.get('wait_sec') or 0)}s",
                               f"source={info.get('source', 'default')}")
                return True
            except Exception:  # noqa: BLE001 — a hook failure never breaks a turn
                return False

        try:
            # Car 7 (D11): STOP baseline captured by _pipeline — a console
            # STOP aborts this TG turn at its next checkpoint (iteration top
            # / pre-dispatch; this leg does not stream, so no delta check).
            # 2026-12-07 (owner report): a long job used to end at the first
            # segment's tool budget with a "budget exhausted" apology. Interactive
            # turns now continue for up to SEGMENTS_PER_TURN segments on the
            # same message list; STOP and the turn wall clock still bound it.
            res = run_turn_bounded(messages, chat_fn, self.registry,
                                   on_event=on_event,
                                   budget_chars=self._budget(),
                                   on_delta=tw.push if tw else None,
                                   on_failover=on_failover,
                                   should_stop=lambda: leash.stop_requested(
                                       stop_base),
                                   steer=steer_take,
                                   state_key=f"tg-{chat_id}",
                                   rate_limit_wait=_on_rate_limit)
        except Exception as e:  # noqa: BLE001 — run_turn never raises; belt anyway
            self.log.write("TURN_CRASH", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            self._fire_hooks("error", chat_id)
            return self._t("err.internal")
        finally:
            # Car A-5: the lazy schema window closes with the turn, success
            # or not — the shared registry must never leak a narrowed view
            # into the next turn.
            tokenecon.disarm_lazy(self.registry, lazy_state)

        # Persist only this turn's new messages (identity-based: compaction
        # rewrites list slots, so an index slice would misalign). System lines
        # and compaction markers are excluded — session.py drops them on load.
        delta = [m for m in messages
                 if id(m) not in pre_ids and m.get("role") != "system"]
        try:
            sess.append_many(delta)
        except OSError as e:
            self.log.write("SESSION_APPEND_ERR", f"chat={redact_chat(chat_id)}",
                           f"err={type(e).__name__}")
            # The queue's commit point (batch 4-2): rows NOT on disk ->
            # release, so the merged items ride the next turn instead of
            # vanishing with this one (a crash between append and commit is
            # closed by the next turn's `recover` either way).
            if taken:
                self._steer_q.release(taken)
        else:
            if taken:
                # rows on disk -> the merged items leave the queue for good
                self._steer_q.commit(taken)

        self.log.write("TURN_END", f"chat={redact_chat(chat_id)}",
                       f"stop={res.stop}", f"iters={res.iterations}",
                       f"tools={res.tool_calls}")
        # D2: one tiny scenario row for the daily ledger report — never
        # raises, never inspects content, only counts dispatches.
        try:
            ledger_mod.note_turn(res.tool_log)
        except Exception:  # noqa: BLE001 — reporting never breaks a turn
            pass
        if res.stop == "final":
            text = res.text.strip() or self._t("err.no_output")
        elif res.stop == "rate_limited":
            # P2-1: partial reply preserved + one honest line; the automatic
            # continuation will fire from the beat tick after the window.
            text = res.text.strip() or self._t(
                "err.rate_limited_auto", n=int(self._rate_resume.get(
                    chat_id, {}).get("due", self._now()) - self._now()))
        elif res.stop == "max_iters":
            text = self._t("err.max_iters", n=res.iterations)
            # 2026-12-07: a long job that ran out of segments offers ONE tap
            # instead of asking the owner to type the word again. Telegram
            # only (a non-TG channel has no button surface and keeps the
            # plain text); the button is a REQUEST — handle_callback_query
            # gates it through the same allowlist as a typed message.
            if isinstance(chat_id, int) and not isinstance(chat_id, bool):
                self._kb = {"inline_keyboard": [[{
                    "text": self._t("cont.btn"),
                    "callback_data": MENU_CB_PREFIX + ":go"}]]}
        elif res.stop == "aborted":           # car 7: operator STOP, honest line
            text = self._t("err.stopped")
        else:
            self.log.write("MODEL_ERR", f"chat={redact_chat(chat_id)}",
                           f"detail={res.text[:160]}")
            # Car U-1: the phone gets the same cause-specific advice the
            # console does (auth / notfound / rate / request / server /
            # timeout / network / protocol / no endpoint), never one blob.
            from . import failurecopy as _failurecopy
            from .model import effective_timeout as _effective_timeout
            _kind, text = _failurecopy.render(
                self._t, res.text, timeout_sec=_effective_timeout(cfg))
        # P2-5: a reminder / due / price-alert request becomes a suggestion
        # card; nothing is scheduled until the owner approves it. Skipped
        # when this turn already created a cron job (the model did the work).
        if res.stop == "final":
            try:
                from . import jobsuggest as _jobsuggest
                used_cron = any(isinstance(e, dict) and e.get("name") == "cron"
                                for e in (res.tool_log or []))
                if not used_cron:
                    card = _jobsuggest.propose(
                        text, chat_key=f"tg:{chat_id}", origin=chat_id,
                        now=self._now())
                    if card is not None:
                        self.log.write("JOB_SUGGEST", f"id={card['id']}",
                                       f"chat={redact_chat(chat_id)}",
                                       f"spec={card.get('spec', '')}")
            except Exception:  # noqa: BLE001 — suggestions never break a reply
                pass
        origin = "channel" if isinstance(chat_id, str) and ":" in chat_id else "chat"
        return fleet_mod.attach_receipt(
            text, origin, self._t,
            on_fleets=lambda fs: self._fleet_report(fs, chat_id=chat_id),
            parent_usage={"in_tok": res.in_tok, "out_tok": res.out_tok,
                          "usage_complete": res.usage_complete})


# ------------------------------------------------------------------ CLI -----

def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(
        prog="mycore.service",
        description="mycore production Telegram chat service (P5-1)")
    ap.add_argument("--once", action="store_true",
                    help="handle at most one pending update, then exit")
    ap.add_argument("--dry-run", action="store_true",
                    help="run the full loop but skip outbound sends "
                         "(offsets still advance — see module docstring)")
    ap.add_argument("--channel-only-check", action="store_true",
                    help="exit 0 when this install qualifies for "
                         "channel-only startup (no TG token + >=1 enabled "
                         "non-TG channel), else 1 — the readiness seam "
                         "deploy/run_service.sh --check shares with Gate 1")
    args = ap.parse_args(argv)

    if args.channel_only_check:
        return 0 if channel_only_mode() else 1

    # Gate 1: fail-closed allowlist — checked before pidfile, token, anything.
    allow = parse_allowlist(os.environ.get(ALLOW_ENV))
    channel_only = False
    if not allow:
        if channel_only_mode():
            # channel-only install (user report #4): the TG leg never polls,
            # so an empty allowlist can never answer an unauthenticated chat.
            # One warn line names the mode — never a silent fall-through.
            channel_only = True
        else:
            print(f"mycore.service: {ALLOW_ENV} is unset or empty — refusing to "
                  "start (fail-closed: an unauthenticated chat must never be "
                  "answered)", file=sys.stderr)
            return 3

    state = state_dir()
    try:
        state.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        print(f"mycore.service: state dir unavailable ({type(e).__name__})",
              file=sys.stderr)
        return 1

    # v0.5.55: self-metered usage log (chat attempts only; never a key).
    # Default path = <state>/model_usage/ — the SAME directory the console
    # meter activates, so both processes append into one daily-file set.
    from . import meter as meter_mod
    meter_mod.activate()
    # D2: the anonymous daily usage ledger (inert until activated; the
    # settings gate inside makes a no-block settings document send nothing).
    from . import ledger as ledger_mod
    from . import fleet as fleet_mod
    ledger_mod.activate(state)
    fleet_mod.activate(state / "fleet")

    # Gate 2: single instance (one getUpdates consumer per token).
    pidfile = state / PIDFILE_NAME
    try:
        acquired, holder = acquire_pidfile(pidfile)
    except OSError as e:
        print(f"mycore.service: pidfile unavailable ({type(e).__name__})",
              file=sys.stderr)
        return 1
    if not acquired:
        who = f"pid {holder}" if holder else "an unknown owner"
        print(f"mycore.service: pidfile already held by {who} — refusing to "
              "start (single instance only)", file=sys.stderr)
        return 2

    # G3 (durable subagents): honest restart behaviour. Every run that was
    # still in flight when the previous process ended is resolved to a
    # truthful `interrupted` record — never left claiming to be running,
    # never reported as completed, never silently dropped — and the service
    # log surfaces what was cut off so the owner can re-delegate it
    # deliberately (`mycore.fleet.interrupted_runs`). AFTER the pidfile
    # gate on purpose (car A-2 keeps it safe anyway: a row whose recorded
    # pid is still alive is skipped, so the console's own live runs are
    # never mis-resolved when both processes reconcile). Reconciliation never
    # blocks startup (fail-soft, one honest log line).
    try:
        cut_off = fleet_mod.resolve_interrupted()
    except Exception as e:  # noqa: BLE001 — startup must not die on a ledger
        cut_off = []
        ServiceLog(state / LOG_NAME).write("FLEET_INTERRUPT_ERR",
                                          f"err={type(e).__name__}")
    if cut_off:
        ServiceLog(state / LOG_NAME).write(
            "FLEET_INTERRUPTED", f"n={len(cut_off)}",
            "runs=" + ",".join(
                f"{r.get('fleet')}.{r.get('clone')}:{r.get('task_digest')}"
                for r in cut_off[:8]))

    svc: ChatService | None = None
    try:
        # Gate 3: dedicated second-bot token (TgError message is secret-free).
        svc = ChatService(state, allow, dry_run=args.dry_run,
                          channel_only=channel_only)
        svc.install_signal_handlers()
        svc.log.write("START", f"pid={os.getpid()}",
                      f"dry_run={int(bool(args.dry_run))}",
                      f"once={int(bool(args.once))}",
                      f"allow={len(allow)}",
                      f"mode={'channel-only' if channel_only else 'tg'}")
        svc.run(once=args.once)
        svc.log.write("EXIT", "rc=0")
        return 0
    except TgError as e:
        print(f"mycore.service: {e}", file=sys.stderr)
        gate = "startup" if svc is None else "poll"
        ServiceLog(state / LOG_NAME).write("ABORT", f"gate={gate}",
                                           f"err={str(e)[:160]}")
        return 4 if svc is None else 1
    finally:
        release_pidfile(pidfile)


if __name__ == "__main__":
    sys.exit(main())
