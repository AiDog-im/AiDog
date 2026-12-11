"""mycore.conversation — which way the dog answers: text, voice, or both.

Design authority: docs/design/conversation_mode_design.md (car A-4) and
docs/design/voice_cast_design.md (car V-A, the `cast` half of the same block).

The owner speaks or types, on the console, on Telegram or in the desktop app,
and wants to decide the REPLY modality for each combination — plus which
persona sounds.

    channel x input kind -> text | voice | both

Contracts (asserted by mycore/tests/run.py `conversation:` lane):

* ONE PURE DECISION. `reply_modality` is the only place the matrix is read;
  it does no I/O, takes the whole config and returns one word. Every delivery
  path calls it, so two paths cannot disagree.
* REPLY != PROACTIVE. A turn is a direct answer to the owner, so
  `sniff.quiet_hours` / `mission.quiet_hours` / `mycore.proactive.quiet_hours`
  never silence it. Only unprompted speech is gated (car A-3).
* NEVER TRUNCATE TO FIT VOICE. Above `max_voice_chars` the reply is text
  only; a long answer is not cut so it can be spoken.
* ONE SETTINGS BLOCK. `mycore.conversation` also carries the cast/tone
  (voicecast.py owns their grammar) so the console writes one document and
  there is one writer.
"""
from __future__ import annotations

from . import voicecast

CHANNELS = ("console", "tg", "desktop")
INPUT_KINDS = ("typed", "voice")
MODALITIES = ("text", "voice", "both")
VOICE_LANGS = ("auto", "en", "zh")

MIN_VOICE_CHARS = 1
MAX_VOICE_CHARS = 2000

DEFAULT_SETTINGS: dict = {
    # Reply modality per channel and per input kind. `voice` answers a voice
    # note with a voice note: the reason the owner asked for this car.
    "console": {"typed": "text", "voice": "voice"},
    "tg": {"typed": "text", "voice": "voice"},
    # AiDog Desktop (car HUB-3): the desktop window answers a spoken turn in
    # kind, and a typed turn stays text until the owner says otherwise.
    "desktop": {"typed": "text", "voice": "voice"},
    "max_voice_chars": 300,
    "voice_lang": "auto",
    # The cast half of the SAME block (voicecast owns its grammar), so the
    # console writes one document and there is one shipped default to show.
    "cast": voicecast.DEFAULT_CAST,
    "tone": voicecast.DEFAULT_TONE,
    "cast_style": True,
    "custom": dict(voicecast.DEFAULT_CUSTOM),
}


def _fresh() -> dict:
    """A deep copy of the defaults: the nested dicts are never shared, so a
    caller mutating one install's config cannot leak into another's."""
    return {"console": dict(DEFAULT_SETTINGS["console"]),
            "tg": dict(DEFAULT_SETTINGS["tg"]),
            "desktop": dict(DEFAULT_SETTINGS["desktop"]),
            "max_voice_chars": DEFAULT_SETTINGS["max_voice_chars"],
            "voice_lang": DEFAULT_SETTINGS["voice_lang"],
            "cast": DEFAULT_SETTINGS["cast"],
            "tone": DEFAULT_SETTINGS["tone"],
            "cast_style": DEFAULT_SETTINGS["cast_style"],
            "custom": dict(DEFAULT_SETTINGS["custom"])}
CAST_KEYS = ("cast", "tone", "cast_style", "custom")


class ConversationError(RuntimeError):
    """Chat-safe failure: a field name and the expected shape, never a value."""


def parse_config(block: object) -> dict:
    """Parse settings `mycore.conversation` (first error, shape only).

    An absent block yields the shipped defaults: Telegram stays text on a
    typed message and answers a voice note in kind, the console keeps the
    voice session's reply speech it already had, and the shipped persona
    sounds.
    """
    if block is None:
        return _fresh()
    if not isinstance(block, dict):
        raise ConversationError("mycore.conversation must be an object")
    unknown = [k for k in block
               if k not in CHANNELS and k not in CONVERSATION_SCALARS
               and k not in CAST_KEYS]
    if unknown:
        raise ConversationError(
            "mycore.conversation: unknown field "
            f"'{str(unknown[0])[:32]}'")
    out = _fresh()
    for channel in CHANNELS:
        if channel not in block:
            continue
        val = block[channel]
        if not isinstance(val, dict):
            raise ConversationError(
                f"mycore.conversation.{channel} must be an object")
        extra = [k for k in val if k not in INPUT_KINDS]
        if extra:
            raise ConversationError(
                f"mycore.conversation.{channel}: unknown field "
                f"'{str(extra[0])[:24]}'")
        for kind in INPUT_KINDS:
            if kind not in val:
                continue
            mod = val[kind]
            if mod not in MODALITIES:
                raise ConversationError(
                    f"mycore.conversation.{channel}.{kind} must be one of: "
                    + "|".join(MODALITIES))
            out[channel][kind] = mod
    if "max_voice_chars" in block:
        val = block["max_voice_chars"]
        if isinstance(val, bool) or not isinstance(val, int) \
                or not MIN_VOICE_CHARS <= val <= MAX_VOICE_CHARS:
            raise ConversationError(
                "mycore.conversation.max_voice_chars must be an integer in "
                f"{MIN_VOICE_CHARS}..{MAX_VOICE_CHARS}")
        out["max_voice_chars"] = val
    if "voice_lang" in block:
        val = block["voice_lang"]
        if val not in VOICE_LANGS:
            raise ConversationError(
                "mycore.conversation.voice_lang must be one of: "
                + "|".join(VOICE_LANGS))
        out["voice_lang"] = val
    out.update(voicecast.parse_cast(block))
    return out


CONVERSATION_SCALARS = ("max_voice_chars", "voice_lang")


def safe_config(block: object) -> tuple[dict, str]:
    """Runtime read: (config, error). Speech must keep working when a
    hand-edited block is wrong, so the defaults are the fallback."""
    try:
        return parse_config(block), ""
    except (ConversationError, voicecast.VoicecastError) as e:
        return _fresh(), str(e)[:160]


def reply_modality(cfg: dict, channel: str, kind: str, *,
                   chars: int = 0) -> str:
    """The one decision: "text" | "voice" | "both".

    An unknown channel or kind answers `text` — the modality that needs no
    engine, no credential and no latency, and the one that can never fail.
    A reply longer than `max_voice_chars` is text only (never truncated).
    """
    if channel not in CHANNELS or kind not in INPUT_KINDS:
        return "text"
    block = cfg.get(channel)
    mod = block.get(kind) if isinstance(block, dict) else None
    if mod not in MODALITIES:
        mod = DEFAULT_SETTINGS[channel][kind]
    if mod in ("voice", "both") and chars > int(
            cfg.get("max_voice_chars") or MAX_VOICE_CHARS):
        return "text"
    return mod


def voice_spec(cfg: dict, lang: str, *,
               available: set[str] | None = None) -> dict:
    """The engine arguments for this config (voicecast.resolve)."""
    return voicecast.resolve(str(cfg.get("cast") or voicecast.DEFAULT_CAST),
                             str(cfg.get("tone") or voicecast.DEFAULT_TONE),
                             lang,
                             custom=cfg.get("custom"),
                             available=available)


def reply_lang(cfg: dict, text_lang: str) -> str:
    """`voice_lang` auto follows the reply's own language; an explicit value
    wins (the owner may want one language spoken whatever he writes)."""
    want = str(cfg.get("voice_lang") or "auto")
    return text_lang if want == "auto" else want
