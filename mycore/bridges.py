"""mycore.bridges — one conversation, several phones (car AD-1).

Design authority: docs/features/shared_threads.md.

The product already offers several ways to reach the dog (the Telegram bot and
nine channel adapters), and each of them keeps ITS OWN transcript, because the
conversation key is the sender (`route:sender`) and two surfaces never shared a
file. The owner's second phone therefore opened an empty conversation: what he
said on phone A was invisible from phone B.

A bridge is the owner's own answer to that: a NAMED set of members that share
ONE transcript and mirror each turn's text to each other. This module owns the
rules of that bridge and nothing else:

  * what a member is — `route:target`, the exact shape `channels.Inbound.key`
    already uses, so "who is in a bridge" and "who is on an allowlist" stay two
    different, independently fail-closed questions;
  * which bridges `channels.bridges` defines — a closed grammar where the first
    valid definition wins and everything refused is REPORTED with a kind, never
    silently guessed;
  * the shared transcript name (`bridge-<name>`) — never `route:target`: those
    keys carry a colon, which is illegal in a Windows file name, and a bridge
    name is user-chosen, so the grammar refuses one that could collide;
  * who else is on a bridge (`others`) — the mirror targets, origin excluded.

No IO, no network, no locale strings: the service owns the sending and the
sentences, the console owns the editing. English-only source (repo i18n).
"""
from __future__ import annotations

import re

from . import channels as chanmod

# A member's route is a CLOSED set: the bot surface plus the nine adapters.
# Anything else ("whatsapp2", "console") is refused, so a typo can never point
# a mirror at a surface that cannot receive it.
ROUTES = ("telegram",) + tuple(chanmod.CHANNELS)

MIRROR_MODES = ("turn", "off")
DEFAULT_MIRROR = "turn"

MAX_BRIDGES = 8                # one settings block, one screenful
MAX_MEMBERS = 6                # one conversation, a handful of devices
NAME_MAX = 24
MEMBER_MAX = 256
CLIP_CHARS = 1500              # one mirrored text, both halves included

# `bridge-<name>` must be a legal file stem on every OS this ships to: no
# colon, no slash, no space, no dot — ASCII letters, digits, `-`, `_` only,
# and it must not start with a separator.
SHARED_PREFIX = "bridge-"

# The closed vocabulary of a refusal. The console prints the kind word (plus
# the name/member it is about) rather than inventing a sentence, exactly the
# rule car AA-1 set for topology classes.
PROBLEM_KINDS = ("bad_bridge", "bad_name", "dup_name", "bad_members",
                 "bad_member", "dup_member", "one_bridge", "bad_mirror",
                 "unknown_key", "too_many")

BRIDGE_KEYS = ("name", "members", "mirror")

_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,%d}" % (NAME_MAX - 1))
_TG_ID_RE = re.compile(r"-?[0-9]{1,20}")


def _problem(kind: str, name: str = "", member: str = "") -> dict:
    """One refusal, in the shape both the console and the log read."""
    return {"kind": kind, "name": name, "member": member}


def _raw_list(raw: object) -> list:
    """The list of bridge definitions in `raw`, where raw may be the whole
    settings document, the `channels` block, the block itself, or the list
    (the three shapes the service, the console and a hand-edited file hand
    over). Anything else is an empty list — absence is not an error here."""
    if isinstance(raw, list):
        return raw
    if not isinstance(raw, dict):
        return []
    inner = raw.get("channels")
    if isinstance(inner, dict):
        return _raw_list(inner.get("bridges"))
    return _raw_list(raw.get("bridges"))


def parse_member(value: object) -> tuple[str, str] | None:
    """`route:target` -> (route, target); None when it cannot be a member.

    The route must be in the closed set. A Telegram target must be a chat id
    (that is what the bot's own sender path uses as its session key); every
    other route keeps its target VERBATIM — those ids are case-sensitive
    (`ou_...`, `U0...`), so nothing here is allowed to normalize them.
    """
    if not isinstance(value, str):
        return None
    s = value.strip()
    if not s or len(s) > MEMBER_MAX:
        return None
    if "\x00" in s or "\n" in s or "\r" in s:
        return None
    route, sep, target = s.partition(":")
    if not sep:
        return None
    target = target.strip()
    if route not in ROUTES or not target:
        return None
    if route == "telegram" and not _TG_ID_RE.fullmatch(target):
        return None
    return (route, target)


def member_key(value: object) -> str | None:
    """The bridge member id for a service session key, or None.

    The service keys its transcripts by `chat_id` (an int for Telegram) or by
    `route:sender` (a string for every channel), and a Telegram forum topic is
    `"<cid>:<tid>"` — a string whose head is NOT a route, so a topic can never
    be mistaken for a member (topics stay separate by design). The console's
    own session ids (`web`, `console`) never match either.
    """
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return f"telegram:{value}"
    if not isinstance(value, str):
        return None
    return value if parse_member(value) is not None else None


def inbound_member(route: str, sender: object, target: object) -> str | None:
    """The member id an inbound message belongs to: the REPLY TARGET first.

    A member is the address a mirror must be SENT to, which is also the
    conversation a person recognizes: a Telegram chat id, a Feishu chat id, an
    email address, a Slack/Discord channel. The sender is only the fallback for
    an adapter that reports no target — on Feishu the two differ (`ou_...` vs
    `oc_...`) and only the target can be sent to.
    """
    for cand in (target, sender):
        s = str(cand or "").strip()
        if not s:
            continue
        key = f"{route}:{s}"
        if parse_member(key) is not None:
            return key
    return None


def normalize(raw: object) -> dict:
    """The `channels.bridges` block -> {"bridges": [...], "problems": [...]}.

    Fail-closed and report-only: a definition that cannot be honoured is
    DROPPED (never guessed, never half-applied) and one problem row says why.
    First valid definition of a name wins; a member belongs to at most one
    bridge, so a mirror can never fan out through two hops.
    """
    out: list[dict] = []
    problems: list[dict] = []
    owner_of: dict[str, str] = {}
    seen_names: set[str] = set()
    items = _raw_list(raw)
    for idx, item in enumerate(items):
        if idx >= MAX_BRIDGES:
            problems.append(_problem("too_many"))
            break
        if not isinstance(item, dict):
            problems.append(_problem("bad_bridge"))
            continue
        name = item.get("name")
        shown = name.strip() if isinstance(name, str) else ""
        if not isinstance(name, str) or not _NAME_RE.fullmatch(shown):
            problems.append(_problem("bad_name", shown[:NAME_MAX]))
            continue
        name = name.strip()
        unknown = [k for k in item if k not in BRIDGE_KEYS]
        if unknown:
            # A typo'd key (`send`, `member`) would otherwise be dropped in
            # silence while the definition still saved — the closed-grammar
            # rule every other block in this product already follows.
            problems.append(_problem("unknown_key", name[:NAME_MAX]))
            continue
        if name.lower() in seen_names:
            problems.append(_problem("dup_name", name))
            continue
        mirror = item.get("mirror", DEFAULT_MIRROR)
        if mirror is None:
            mirror = DEFAULT_MIRROR
        if not isinstance(mirror, str) or mirror not in MIRROR_MODES:
            problems.append(_problem("bad_mirror", name))
            continue
        raw_members = item.get("members")
        if not isinstance(raw_members, list) or not raw_members \
                or len(raw_members) > MAX_MEMBERS:
            problems.append(_problem("bad_members", name))
            continue
        members: list[str] = []
        refused = None
        for member in raw_members:
            parsed = parse_member(member)
            if parsed is None:
                refused = _problem("bad_member", name,
                                   member.strip()[:MEMBER_MAX]
                                   if isinstance(member, str) else "")
                break
            key = f"{parsed[0]}:{parsed[1]}"
            if key in members:
                refused = _problem("dup_member", name, key)
                break
            members.append(key)
        if refused is not None:
            problems.append(refused)
            continue
        if len(members) < 2:            # a bridge of one mirrors nothing
            problems.append(_problem("bad_members", name))
            continue
        shared = [m for m in members if m in owner_of]
        if shared:
            problems.append(_problem("one_bridge", name, shared[0]))
            continue
        seen_names.add(name.lower())
        for m in members:
            owner_of[m] = name
        out.append({"name": name, "members": members, "mirror": mirror})
    return {"bridges": out, "problems": problems}


def bridge_of(bridges: list, key: object) -> dict | None:
    """The bridge whose members include `key` (a member id), else None."""
    if not isinstance(key, str) or not key:
        return None
    for bridge in bridges or []:
        if isinstance(bridge, dict) and key in (bridge.get("members") or ()):
            return bridge
    return None


def shared_key(bridge: dict) -> str:
    """The shared transcript stem of `bridge` (`bridge-<name>`).

    The prefix is what the session list, the archive rotation and the console
    all see, and it is the ONLY name a bridge ever writes: a member key can
    never become a file name (its colon is illegal on Windows).
    """
    return SHARED_PREFIX + str(bridge.get("name") or "")


def others(bridge: dict, key: object) -> tuple[str, ...]:
    """Every member of `bridge` except `key` — the mirror targets, in the
    order the block lists them (origin never mirrors onto itself)."""
    members = bridge.get("members") if isinstance(bridge, dict) else None
    if not isinstance(members, list):
        return ()
    return tuple(m for m in members if isinstance(m, str) and m != key)


def clip(text: object, limit: int = CLIP_CHARS) -> tuple[str, bool]:
    """Hard-cap one mirrored text at `limit` characters.

    Returns (text, truncated). The caller adds its own marker: the wording
    belongs to the locale pack, not to this module. The cap is HARD — a phone
    that only ever receives a truncated copy must not be able to make the one
    real delivery fail on length.
    """
    s = str(text or "")
    if limit <= 0 or len(s) <= limit:
        return s, False
    return s[:limit], True
