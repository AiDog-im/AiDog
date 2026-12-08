"""mycore.tg — Telegram adapter (P4-1c, design §14.3).

Surface (stdlib urllib, injectable transport for offline tests):

    TgClient(...).get_me()              # read-only identity probe
    TgClient(...).send_message(chat, text)
    TgClient(...).edit_message(chat, message_id, text)   # typewriter / menu pages
    TgClient(...).answer_callback_query(id)             # inline-button ack
    TgClient(...).send_chat_action(chat)  # typing heartbeat (stateless)
    TgClient(...).set_my_commands([...])   # publish the command menu (once/start)
    TgClient(...).delete_my_commands()     # clear the menu (botmenu.enabled=false)
    TgClient(...).get_file(file_id)      # getFile -> {file_path, file_size, ...}
    TgClient(...).download_file(path)    # binary file download (bytes seam)
    TgClient(...).send_photo(chat, ...)  # multipart/form-data photo upload
    TgClient(...).run_poll_loop(handler)  # getUpdates long-poll loop

CONFLICT GUARD (owner system: one bot token = one getUpdates consumer):
  sendMessage/getMe are stateless — safe alongside any running gateway.
  The POLL LOOP refuses to use the live gateway's bot token: it requires a
  dedicated `MYCORE_TG_TOKEN` (the second bot). Starting it against the live
  bot would silently steal updates from the transition stack's polling
  session (known operational hazard). This is a hard refusal, not a warning.

Credential rule (README contract 2): the token is resolved at call time and
never appears in logs, reprs, exception messages, or argv. Telegram URLs embed
the token by design — exception handling therefore reports ONLY the method and
the exception type, never the URL (from None breaks the chain too).
English comments per repo i18n policy.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Callable

# AIDOG_TG_API_URL: the SAME-named override the console probe already
# honors (web/server.py) — a deployer behind a relay points both halves at
# one URL, so the bot and its health probe can never disagree about the
# endpoint (defect found 2026-12-05: probe overridable, bot hardcoded).
DEFAULT_API = os.environ.get("AIDOG_TG_API_URL") or "https://api.telegram.org"
# Non-empty User-Agent: some edges (Cloudflare browser-integrity checks on
# relay zones) refuse a request with NO UA header — Telegram itself ignores
# it, so one stable product UA satisfies every hop.
TG_UA = "aidog-tg"
LIVE_BOT_ENV = "TELEGRAM_BOT_TOKEN"      # transition gateway's own bot (send-only safe)
POLL_BOT_ENV = "MYCORE_TG_TOKEN"         # dedicated second bot for polling
MAX_FILE_BYTES = 5_000_000               # TG download/upload cap (car 4c voice)

# 0.5.122 inline keyboards (the novice menu). Telegram's own limits, enforced
# here so a bad keyboard dies at this seam as a TgError instead of an API 400:
# callback_data 1..64 BYTES, button text 1..64 chars, and only the two button
# kinds this product emits ("url" buttons are not part of the surface — no
# code path may hand an arbitrary operator string to Telegram as a link).
MAX_CALLBACK_DATA = 64
MAX_BUTTON_TEXT = 64
BUTTON_KEYS = frozenset({"text", "callback_data"})


class TgError(RuntimeError):
    """Honest transport/protocol failure. Carries method + exception type only."""


# transport: (url, payload_bytes_or_None, timeout) -> response text
#   payload None = GET, bytes = POST (form-encoded or JSON depending on caller)
Transport = Callable[[str, bytes | None, float], str]


def _urllib_transport(url: str, payload: bytes | None, timeout: float) -> str:
    req = urllib.request.Request(url, data=payload, method="POST" if payload else "GET")
    if payload is not None:
        req.add_header("Content-Type", "application/x-www-form-urlencoded")
    req.add_header("User-Agent", TG_UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        # Only status/reason: e.url would embed the token — never touch it.
        raise TgError(f"HTTP {e.code} {e.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise TgError(f"transport failure: {type(e).__name__}") from None


# BINARY transport: (url, timeout) -> raw bytes. The text seam above decodes
# utf-8 and therefore cannot carry audio/photo payloads (car 4c).
BinTransport = Callable[[str, float], bytes]


def _urllib_bin_transport(url: str, timeout: float) -> bytes:
    """Default binary GET. Reads at most MAX_FILE_BYTES + 1 so an oversized
    response can never balloon memory — download_file turns the +1 into an
    honest 'file too large' TgError."""
    req = urllib.request.Request(url, method="GET")
    req.add_header("User-Agent", TG_UA)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read(MAX_FILE_BYTES + 1)
    except urllib.error.HTTPError as e:
        # Only status/reason: the URL embeds the token — never touch it.
        raise TgError(f"HTTP {e.code} {e.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise TgError(f"transport failure: {type(e).__name__}") from None


def _check_lang_code(code: object) -> str:
    """Telegram `language_code` (IETF-ish tag: en, zh, pt-BR …). Validated here
    so a pack named oddly can never reach the API as a malformed tag."""
    if not isinstance(code, str) or not re.match(
            r"^[a-z]{2}([-_][A-Za-z0-9]{2,8})?$", code):
        raise TgError("bad language code")
    return code


def validate_markup(markup: object) -> str:
    """An inline keyboard -> its JSON string, validated at this seam.

    Only `inline_keyboard` with `{text, callback_data}` buttons is accepted:
    this product never sends URL buttons, so an operator/agent string can
    never become a tappable link through the menu code. Raising here (not
    letting Telegram reject it) keeps a malformed keyboard out of the log
    entirely — the caller logs the failure as one type word.
    """
    if not isinstance(markup, dict) or set(markup) != {"inline_keyboard"}:
        raise TgError("bad reply markup")
    rows = markup.get("inline_keyboard")
    # Telegram's own ceiling is ~100 buttons per keyboard; this product caps a
    # page at 10 choice rows + 1 navigation row, so 12 is the honest bound and
    # a builder bug (a wall of buttons) still dies here.
    if not isinstance(rows, list) or not rows or len(rows) > 12:
        raise TgError("bad reply markup rows")
    clean: list[list[dict]] = []
    for row in rows:
        if not isinstance(row, list) or not row or len(row) > 8:
            raise TgError("bad reply markup row")
        out: list[dict] = []
        for btn in row:
            if not isinstance(btn, dict) or set(btn) - BUTTON_KEYS:
                raise TgError("bad reply markup button")
            text = btn.get("text")
            data = btn.get("callback_data")
            if not isinstance(text, str) or not text.strip() \
                    or len(text) > MAX_BUTTON_TEXT:
                raise TgError("bad button text")
            if not isinstance(data, str) or not data \
                    or len(data.encode("utf-8")) > MAX_CALLBACK_DATA:
                raise TgError("bad callback data")
            out.append({"text": text.strip(), "callback_data": data})
        clean.append(out)
    return json.dumps({"inline_keyboard": clean}, ensure_ascii=False)


# MULTIPART transport: (url, body_bytes, content_type_with_boundary,
# timeout) -> response text. Needed because _call's transport only speaks
# application/x-www-form-urlencoded and cannot upload a file (car 4c).
MPTransport = Callable[[str, bytes, str, float], str]


def _urllib_mp_transport(url: str, payload: bytes, content_type: str,
                         timeout: float) -> str:
    req = urllib.request.Request(url, data=payload, method="POST")
    req.add_header("User-Agent", TG_UA)
    req.add_header("Content-Type", content_type)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise TgError(f"HTTP {e.code} {e.reason}") from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise TgError(f"transport failure: {type(e).__name__}") from None


def _multipart_body(boundary: str, fields: list[tuple[str, str]],
                    file_field: str, filename: str, blob: bytes) -> bytes:
    """RFC 7578 form body: plain fields first, then the file part. Names are
    code-controlled literals (never user input), so no quoting is needed."""
    out = bytearray()
    for name, value in fields:
        out += f"--{boundary}\r\n".encode("ascii")
        out += f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("ascii")
        out += value.encode("utf-8")
        out += b"\r\n"
    out += f"--{boundary}\r\n".encode("ascii")
    # utf-8 (byte-identical for ASCII names): a CJK filename must survive the
    # header; callers sanitize CR/LF/quotes before this point.
    out += (f'Content-Disposition: form-data; name="{file_field}"; '
            f'filename="{filename}"\r\n').encode("utf-8")
    out += b"Content-Type: application/octet-stream\r\n\r\n"
    out += blob
    out += b"\r\n"
    out += f"--{boundary}--\r\n".encode("ascii")
    return bytes(out)


def _safe_filename(raw: str) -> str:
    """A header-safe file name for the multipart part: basename only (no
    path separators), printable characters only, quotes/CR/LF stripped
    (header injection), 100 chars max, `file.bin` when nothing survives."""
    name = str(raw or "").replace("\\", "/").split("/")[-1]
    name = "".join(ch for ch in name
                   if ch.isprintable() and ch not in "\"'\r\n")
    name = name.strip().lstrip(".")[:100].strip()
    return name or "file.bin"


class TgClient:
    def __init__(self, token: str | None = None, token_env: str = LIVE_BOT_ENV,
                 api_base: str = DEFAULT_API,
                 transport: Transport | None = None, timeout: float = 60.0,
                 *, bin_transport: BinTransport | None = None,
                 mp_transport: MPTransport | None = None) -> None:
        # Transport read timeout must EXCEED the long-poll window (getUpdates
        # caps at 50s; service polls at 30s) — equal values deadlock every poll
        # (server holds, client gives up: observed POLL_ERR TimeoutError storm,
        # 2026-01-19). 60s leaves margin over the cap.
        self._token = token if token is not None else os.environ.get(token_env, "")
        self._token_env = token_env
        self.api_base = api_base.rstrip("/")
        self.transport = transport or _urllib_transport
        self.bin_transport = bin_transport or _urllib_bin_transport
        self.mp_transport = mp_transport or _urllib_mp_transport
        self.timeout = timeout

    # ------------------------------------------------------------- guards ---
    @property
    def has_token(self) -> bool:
        return bool(self._token)

    @staticmethod
    def polling_token() -> str:
        """Token for the poll loop. HARD REFUSES two cases:
        1. MYCORE_TG_TOKEN unset (obviously no dedicated bot);
        2. its value EQUALS the live gateway's TELEGRAM_BOT_TOKEN — same token
           anywhere = one getUpdates consumer; two pollers on one token steal
           each other's updates (transition-stack hazard; owner's `2.txt` was
           verified identical to the live token on 2026-10-18)."""
        tok = os.environ.get(POLL_BOT_ENV, "")
        if not tok:
            raise TgError(
                f"poll loop requires a dedicated second bot: set {POLL_BOT_ENV} "
                f"(refusing {LIVE_BOT_ENV} — it belongs to the live gateway)")
        live = os.environ.get(LIVE_BOT_ENV, "")
        if live and tok == live:
            raise TgError(
                f"{POLL_BOT_ENV} equals {LIVE_BOT_ENV} — this is the LIVE gateway's "
                "token, not a second bot; polling it would steal the gateway's "
                "updates (get a separate bot via BotFather)")
        return tok

    def _url(self, method: str) -> str:
        return f"{self.api_base}/bot{self._token}/{method}"

    def _require(self) -> None:
        if not self._token:
            raise TgError(f"no token: set {self._token_env}")

    def __repr__(self) -> str:      # defensive: token never surfaces
        return (f"TgClient(api={self.api_base}, "
                f"token[{'set' if self._token else 'unset'}], "
                f"poll_env={POLL_BOT_ENV})")

    # ------------------------------------------------------------ calls -----
    def _call(self, method: str, payload: dict | None = None) -> dict:
        self._require()
        data = None
        if payload is not None:
            import urllib.parse
            data = urllib.parse.urlencode(payload).encode("utf-8")
        try:
            # Method name only in error paths: _url() embeds the token.
            text = self.transport(self._url(method), data, self.timeout)
        except TgError:
            raise                       # already sanitized (no URL inside)
        except Exception as e:          # noqa: BLE001 — sanitize unknowns too
            raise TgError(f"{method} failed: {type(e).__name__}") from None
        return self._parse(method, text)

    @staticmethod
    def _parse(method: str, text: str) -> dict:
        """Response JSON -> result envelope check, shared by urlencoded,
        multipart and any future seam. Error text carries the METHOD only —
        a response body could theoretically echo the URL, never trust it."""
        try:
            doc = json.loads(text)
        except ValueError:
            raise TgError(f"{method}: response is not JSON") from None
        if not isinstance(doc, dict) or doc.get("ok") is not True:
            desc = doc.get("description") if isinstance(doc, dict) else None
            # Telegram error descriptions are safe text (no token), truncate hard.
            raise TgError(f"{method}: api error: {str(desc or 'unknown')[:120]}")
        return doc

    def get_me(self) -> dict:
        """Read-only identity probe (safe alongside a live poller)."""
        return self._call("getMe")

    def send_message(self, chat_id: str | int, text: str,
                     thread_id: int | None = None,
                     reply_markup: dict | None = None) -> dict:
        """Stateless send — safe alongside a live poller. Text capped at 4096
        (Telegram's limit) with an honest truncation marker.
        `thread_id` (forum topic) rides as `message_thread_id` when given —
        None omits the field entirely, so non-topic chats are byte-identical
        to the pre-topic payload.
        `reply_markup` (0.5.122) is the inline keyboard this product builds;
        None omits the field (byte-identical to the pre-menu payload)."""
        if not chat_id:
            raise TgError("chat_id is required")
        if not isinstance(text, str) or not text.strip():
            raise TgError("text is required")
        if len(text) > 4096:
            text = text[:4090] + " …[truncated]"
        payload: dict = {"chat_id": chat_id, "text": text}
        if thread_id is not None:
            payload["message_thread_id"] = thread_id
        if reply_markup is not None:
            payload["reply_markup"] = validate_markup(reply_markup)
        return self._call("sendMessage", payload)

    def edit_message(self, chat_id: str | int, message_id: int,
                     text: str, reply_markup: dict | None = None,
                     remove_markup: bool = False) -> dict:
        """Stateless edit of a message THIS bot sent — the typewriter
        preview's update path (backlog, owner 2026-11-02). Same 4096 cap
        and honest truncation as send_message; no message_thread_id (the
        message id already names the message). Safe alongside a live
        poller, same contract as every other stateless call here.
        `reply_markup` (0.5.122): an inline keyboard to attach to the edited
        message; None leaves the existing markup alone (the typewriter path
        must never wipe a menu it did not build).
        `remove_markup` (car P-B): detach the keyboard from the edited
        message (`inline_keyboard: []`). Needed because `reply_markup=None`
        deliberately preserves the old markup, so a one-shot PROACTIVE
        keyboard has no other way off the screen after it was pressed."""
        if not chat_id:
            raise TgError("chat_id is required")
        if not isinstance(message_id, int) or isinstance(message_id, bool):
            raise TgError("message_id is required")
        if not isinstance(text, str) or not text.strip():
            raise TgError("text is required")
        if len(text) > 4096:
            text = text[:4090] + " …[truncated]"
        payload: dict = {"chat_id": chat_id, "message_id": message_id,
                         "text": text}
        if remove_markup:
            payload["reply_markup"] = json.dumps(
                {"inline_keyboard": []}, separators=(",", ":"))
        elif reply_markup is not None:
            payload["reply_markup"] = validate_markup(reply_markup)
        return self._call("editMessageText", payload)

    def answer_callback_query(self, callback_query_id: str,
                              text: str | None = None,
                              show_alert: bool = False) -> dict:
        """Ack an inline-button press (answerCallbackQuery). Without it the
        client keeps the spinner running; the ack carries NO data of its own
        beyond what the caller passes (a short confirmation at most)."""
        if not isinstance(callback_query_id, str) or not callback_query_id:
            raise TgError("callback_query_id is required")
        payload: dict = {"callback_query_id": callback_query_id,
                         "show_alert": "true" if show_alert else "false"}
        if isinstance(text, str) and text.strip():
            payload["text"] = text.strip()[:200]
        return self._call("answerCallbackQuery", payload)

    def send_chat_action(self, chat_id: str | int, action: str = "typing") -> dict:
        """Stateless 'typing…' indicator (safe alongside a live poller).

        Best-effort by contract: the caller treats any failure as silent
        stop — a lost heartbeat must never break or delay a reply.
        """
        if not chat_id:
            raise TgError("chat_id is required")
        if not isinstance(action, str) or not action.strip():
            raise TgError("action is required")
        return self._call("sendChatAction", {"chat_id": chat_id,
                                              "action": action.strip()})

    # ------------------------------------------- command menu (discover) ---
    def set_my_commands(self, commands: list,
                        language_code: str | None = None) -> dict:
        """Publish the bot's command menu (setMyCommands) — the discoverability
        car's one-shot sync before the poll loop starts.

        `commands` is a list of {"command": <name>, "description": <text>}
        dicts; every entry is re-validated here so a bad shape dies at the
        client seam with a TgError, never as a Telegram API error. Stateless
        like every other call on this seam — safe alongside a live poller.

        `language_code` (0.5.122): Telegram's per-language menu. Omitted for
        the default pack (it becomes the fallback for every locale we have no
        pack for); every other discovered pack publishes its own translation
        under its own code, so adding a language pack needs no code change.
        """
        if not isinstance(commands, list) or not commands:
            raise TgError("commands must be a non-empty list")
        clean: list[dict] = []
        for item in commands:
            if not isinstance(item, dict):
                raise TgError("command entries must be objects")
            name = item.get("command")
            desc = item.get("description")
            if not isinstance(name, str) or not name or len(name) > 32 \
                    or not re.match(r"^[a-z][a-z0-9_]*$", name):
                raise TgError("bad command name")
            if not isinstance(desc, str) or not desc.strip():
                raise TgError("command description is required")
            clean.append({"command": name, "description": desc.strip()[:256]})
        payload: dict = {"commands": json.dumps(clean, ensure_ascii=False)}
        if language_code is not None:
            payload["language_code"] = _check_lang_code(language_code)
        return self._call("setMyCommands", payload)

    def delete_my_commands(self, language_code: str | None = None) -> dict:
        """Clear the published command menu (botmenu.enabled=false → the
        Telegram side must never keep advertising a menu we turned off).
        `language_code` clears ONE per-language menu; None clears the default
        one (the caller clears every published scope)."""
        if language_code is None:
            return self._call("deleteMyCommands")
        return self._call("deleteMyCommands",
                          {"language_code": _check_lang_code(language_code)})

    # -------------------------------------------------- media (car 4c) ---
    def get_file(self, file_id: str) -> dict:
        """getFile -> the `result` dict ({file_id, file_unique_id, file_path,
        file_size, ...}). file_path is required for download_file()."""
        if not isinstance(file_id, str) or not file_id:
            raise TgError("file_id is required")
        doc = self._call("getFile", {"file_id": file_id})
        result = doc.get("result")
        if not isinstance(result, dict):
            raise TgError("getFile: result is not an object")
        return result

    def download_file(self, file_path: str) -> bytes:
        """Binary GET of {api}/file/bot{token}/{file_path} through the bytes
        seam (the text seam decodes utf-8 and cannot carry audio). Bounded at
        MAX_FILE_BYTES. Error paths report method + exception type only —
        the URL embeds the token and must never surface."""
        self._require()
        if not isinstance(file_path, str) or not file_path:
            raise TgError("file_path is required")
        if ".." in file_path:
            raise TgError("download_file: bad file_path")
        try:
            data = self.bin_transport(
                f"{self.api_base}/file/bot{self._token}/{file_path}",
                self.timeout)
        except TgError:
            raise                       # already sanitized (no URL inside)
        except Exception as e:          # noqa: BLE001 — sanitize unknowns too
            raise TgError(f"download_file failed: {type(e).__name__}") from None
        if not isinstance(data, (bytes, bytearray)):
            raise TgError("download_file: response is not bytes")
        if len(data) > MAX_FILE_BYTES:
            raise TgError("file too large")
        return bytes(data)

    def send_photo(self, chat_id: str | int, photo: bytes | Path,
                   caption: str = "", thread_id: int | None = None) -> dict:
        """multipart/form-data sendPhoto (a file upload — the urlencoded _call
        seam cannot carry bytes). caption hard-cut at 1000 chars (Telegram's
        own cap is 1024; service passes prompt[:1000]). thread_id rides as
        message_thread_id when given — None omits the field entirely."""
        self._require()
        if not chat_id:
            raise TgError("chat_id is required")
        if isinstance(photo, (str, Path)):
            try:
                photo = Path(photo).read_bytes()
            except OSError as e:
                raise TgError(f"photo read failed: {type(e).__name__}") from None
        if not isinstance(photo, (bytes, bytearray)) or not photo:
            raise TgError("photo must be non-empty bytes or a Path")
        photo = bytes(photo)
        if len(photo) > MAX_FILE_BYTES:
            raise TgError("file too large")
        if not isinstance(caption, str):
            caption = ""
        caption = caption[:1000]
        fields: list[tuple[str, str]] = [("chat_id", str(chat_id))]
        if thread_id is not None:
            fields.append(("message_thread_id", str(thread_id)))
        if caption:
            fields.append(("caption", caption))
        boundary = "mycore" + uuid.uuid4().hex
        body = _multipart_body(boundary, fields, "photo", "photo.jpg", photo)
        content_type = f"multipart/form-data; boundary={boundary}"
        try:
            # Method name only in error paths: _url() embeds the token.
            text = self.mp_transport(self._url("sendPhoto"), body,
                                     content_type, self.timeout)
        except TgError:
            raise                       # already sanitized (no URL inside)
        except Exception as e:          # noqa: BLE001 — sanitize unknowns too
            raise TgError(f"sendPhoto failed: {type(e).__name__}") from None
        return self._parse("sendPhoto", text)

    def send_document(self, chat_id: str | int, document: bytes | Path,
                      filename: str = "", caption: str = "",
                      thread_id: int | None = None) -> dict:
        """multipart/form-data sendDocument (file transfer car, 0.5.90) —
        the sendPhoto template with a caller-named file part. `filename` is
        sanitized to a printable basename (path separators, quotes, CR/LF
        and control characters can never reach the multipart header); an
        empty result falls back to `file.bin`. caption follows sendPhoto's
        1000-char hard cut. Error paths carry the method name only — _url()
        embeds the token and must never surface."""
        self._require()
        if not chat_id:
            raise TgError("chat_id is required")
        if isinstance(document, (str, Path)):
            try:
                document = Path(document).read_bytes()
            except OSError as e:
                raise TgError(f"document read failed: {type(e).__name__}") from None
        if not isinstance(document, (bytes, bytearray)) or not document:
            raise TgError("document must be non-empty bytes or a Path")
        document = bytes(document)
        if len(document) > MAX_FILE_BYTES:
            raise TgError("file too large")
        if not isinstance(caption, str):
            caption = ""
        caption = caption[:1000]
        name = _safe_filename(filename)
        fields: list[tuple[str, str]] = [("chat_id", str(chat_id))]
        if thread_id is not None:
            fields.append(("message_thread_id", str(thread_id)))
        if caption:
            fields.append(("caption", caption))
        boundary = "mycore" + uuid.uuid4().hex
        body = _multipart_body(boundary, fields, "document", name, document)
        content_type = f"multipart/form-data; boundary={boundary}"
        try:
            # Method name only in error paths: _url() embeds the token.
            text = self.mp_transport(self._url("sendDocument"), body,
                                     content_type, self.timeout)
        except TgError:
            raise                       # already sanitized (no URL inside)
        except Exception as e:          # noqa: BLE001 — sanitize unknowns too
            raise TgError(f"sendDocument failed: {type(e).__name__}") from None
        return self._parse("sendDocument", text)

    def send_voice(self, chat_id: str | int, audio: bytes | Path,
                   duration: int | None = None,
                   thread_id: int | None = None) -> dict:
        """multipart/form-data sendVoice (car M-B) — the send_document
        template with the voice part.

        `audio` is the mp3 the synthesiser produced. `duration` is the clip
        length in whole seconds; None OMITS the field entirely (an unknown
        length is not guessed) and a non-positive value is treated the same
        way. Error paths carry the method name only — _url() embeds the
        token and must never surface."""
        self._require()
        if not chat_id:
            raise TgError("chat_id is required")
        if isinstance(audio, (str, Path)):
            try:
                audio = Path(audio).read_bytes()
            except OSError as e:
                raise TgError(f"voice read failed: {type(e).__name__}") from None
        if not isinstance(audio, (bytes, bytearray)) or not audio:
            raise TgError("voice must be non-empty bytes or a Path")
        audio = bytes(audio)
        if len(audio) > MAX_FILE_BYTES:
            raise TgError("file too large")
        fields: list[tuple[str, str]] = [("chat_id", str(chat_id))]
        if thread_id is not None:
            fields.append(("message_thread_id", str(thread_id)))
        if isinstance(duration, int) and not isinstance(duration, bool) \
                and duration > 0:
            fields.append(("duration", str(duration)))
        boundary = "mycore" + uuid.uuid4().hex
        body = _multipart_body(boundary, fields, "voice", "voice.mp3", audio)
        content_type = f"multipart/form-data; boundary={boundary}"
        try:
            # Method name only in error paths: _url() embeds the token.
            text = self.mp_transport(self._url("sendVoice"), body,
                                     content_type, self.timeout)
        except TgError:
            raise                       # already sanitized (no URL inside)
        except Exception as e:          # noqa: BLE001 — sanitize unknowns too
            raise TgError(f"sendVoice failed: {type(e).__name__}") from None
        return self._parse("sendVoice", text)

    def get_updates(self, offset: int | None = None, timeout: int = 30) -> list[dict]:
        """Long-poll getUpdates. Caller must have obtained the token through
        polling_token() — this method itself uses whatever token this client
        was constructed with (the factory below enforces the guard)."""
        payload = {"timeout": str(max(0, min(timeout, 50)))}
        if offset is not None:
            payload["offset"] = str(offset)
        doc = self._call("getUpdates", payload)
        # Telegram's response field is `result` (a `updates` key never exists —
        # the wrong key parsed every real response as empty: E2E-caught 2026-01-19,
        # test fixtures had mirrored the same wrong key = tautological blind spot).
        updates = doc.get("result")
        return updates if isinstance(updates, list) else []

    def run_poll_loop(self, handler: Callable[[dict], None],
                      on_error: Callable[[TgError], None] | None = None,
                      max_errors: int = 20, sleep: Callable[[float], None] = time.sleep,
                      stop_after: int | None = None) -> int:
        """Long-poll loop with offset bookkeeping + backoff.

        HARD GUARD: constructs its own client from polling_token(), so the
        live gateway's token can never enter here. Returns processed count
        (mainly for tests); stop_after bounds the loop in tests/dry runs.
        """
        client = TgClient(token=self.polling_token(), token_env=POLL_BOT_ENV,
                          api_base=self.api_base, transport=self.transport,
                          timeout=self.timeout,
                          bin_transport=self.bin_transport,
                          mp_transport=self.mp_transport)
        offset: int | None = None
        processed = 0
        errors = 0
        while True:
            if stop_after is not None and processed >= stop_after:
                return processed
            try:
                for upd in client.get_updates(offset=offset, timeout=30):
                    if isinstance(upd, dict):
                        offset = upd.get("update_id", offset)
                        if offset is not None:
                            offset += 1
                        handler(upd)
                        processed += 1
                        if stop_after is not None and processed >= stop_after:
                            return processed
                errors = 0                      # successful poll resets backoff
            except TgError as e:
                errors += 1
                if on_error:
                    on_error(e)
                if errors >= max_errors:
                    raise
                sleep(min(30.0, 1.5 ** min(errors, 10)))   # bounded backoff
