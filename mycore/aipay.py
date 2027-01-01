"""mycore.aipay -- bounded model-credit top-up and optional receiving (AI wallet).

The owner-facing contract lives in
`docs/design/aipay_tokenshubs_autopay_ssot.md` (internal design notes are
deny-listed; the public feature page ships later). The rules that shape every
line of this module:

  * non-custodial: this module never creates, funds, sweeps or restores a
    wallet; those are owner-only browser actions at AIPAY;
  * the signed AIPAY capability is the spending authority; local caps are the
    owner's narrower convenience bound and can never raise it;
  * no approval key, approval passphrase, recovery phrase, wallet PIN or
    package passphrase ever enters a log line, an API response, argv, or the
    state file;
  * a payment is called done only after TokensHubs reports the order paid and
    credited AND a fresh `/v1/balance` read is higher than before the order;
  * unknown outcomes hold the loop and ask the owner -- the loop never opens a
    second order or invents a new idempotency key to "retry" an unclear result;
  * the local runtime is an operator-installed external tool (official
    `aipay-agent`, Node >= 22.18). This module never downloads or npm-installs
    it; the console prints copyable commands instead.

English-only source (repo i18n policy); user-facing sentences live in the
locale packs under `aipay.*`.
"""
from __future__ import annotations

import argparse
import getpass
import hashlib
import hmac
import json
import os
import re
import secrets
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
from lib import profile_paths as pp  # noqa: E402  (per-profile seams)
from . import cli as model_cli  # noqa: E402
from . import envslots  # noqa: E402

# ---------------------------------------------------------------- constants ---
TOKENSHUBS_HOST = "api.tokenshubs.com"
TOKENSHUBS_BASE = "https://" + TOKENSHUBS_HOST
CREDITS_PER_USD = 1_000_000
CREDITS_PER_CENT = 10_000
TIERS_CENTS = (500, 1000, 5000, 10000)
DEFAULT_LOW_CENTS = 200
DEFAULT_TIER_CENTS = 1000
MAX_MONEY_CENTS = 100_000_000        # $1,000,000 safety ceiling
MAX_SHOP = 80
MAX_ADDRESS = 128
MAX_CHAIN = 32
MAX_QUOTE_TEXT = 120
CHAIN_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
ADDRESS_RE = re.compile(r"^[A-Za-z0-9:._-]{16,128}$")
SLOT_RE = re.compile(r"^[A-Z][A-Z0-9_]{2,47}$")
STATE_VERSION = 1
STATE_FILE = "aipay_state.json"
HISTORY_KEEP = 24
MAX_BODY = 262_144
HTTP_TIMEOUT = 10.0
RUNTIME_TIMEOUT = 25.0
PROVIDER_WAIT_SEC = 900
BALANCE_WAIT_SEC = 900
CREATE_WAIT_SEC = 1800
LOCK_STALE_SEC = 300
CHECK_INTERVAL_SEC = 300
GRANT_DAYS = 30
PASSPHRASE_SLOT = "AIPAY_SUBWALLET_PASSPHRASE"
RUNTIME_PASSPHRASE_ENV = "AIPAY_AGENT_SUBWALLET_PASSPHRASE"
CLOUD_KEY_SLOT = "AIPAY_API_KEY"
WEBHOOK_SECRET_SLOT = "AIPAY_WEBHOOK_SECRET"
AIPAY_API_BASE = "https://api.aipay.im"
WEBHOOK_BODY_MAX = 16384
WEBHOOK_MAX_AGE_SEC = 300
PACKAGE_MAX_CHARS = 65536
WEBHOOK_EVENTS = frozenset({"order.confirmed", "order.expired", "order.cancelled",
                           "payout.confirmed", "payout.failed", "webhook.test"})
TIER_SET = frozenset(TIERS_CENTS)

DEFAULT_SETTINGS: dict = {
    "enabled": False,
    "auto_topup": {
        "enabled": False,
        "low_balance_cents": DEFAULT_LOW_CENTS,
        "tier_cents": DEFAULT_TIER_CENTS,
        "daily_cap_cents": 0,
        "monthly_cap_cents": 0,
    },
    "receiving": {
        "enabled": False,
        "shop_name": "",
        "chain": "bsc",
        "recipient_address": "",
        "cloud_orders": False,
        "webhook_url": "",
    },
}
SETTINGS_KEYS = tuple(DEFAULT_SETTINGS)
AUTO_KEYS = tuple(DEFAULT_SETTINGS["auto_topup"])
RECEIVING_KEYS = tuple(DEFAULT_SETTINGS["receiving"])
BLOCK_KEYS = frozenset(SETTINGS_KEYS)

# Tools this integration may call. Deliberately excludes capability grant /
# import, approval tools, kill-switch and wallet/keystore creation: a page or
# an internal loop can never sign, approve, kill or mint an identity.
ALLOWED_TOOLS = frozenset({
    "aipay_subwallet_list",
    "aipay_policy_status",
    "aipay_quote",
    "aipay_pay",
    "aipay_tx_status",
    "aipay_merchant_profile_get",
    "aipay_merchant_profile_set",
    "aipay_orders_get",
})

ERR_CODE_RE = re.compile(r"aipay-agent:\s*([a-z][a-z0-9_]{0,47}):")
TH_CODE_RE = re.compile(r"^TH-[A-Z0-9-]{1,40}$")
SAFE_REASON_RE = re.compile(r"^[a-z0-9_]{1,48}$")


# --------------------------------------------------------------- settings ---
def _clean_https_url(raw: str) -> str:
    text = str(raw or "").strip()
    if not text or len(text) > 500:
        return ""
    try:
        parts = urllib.parse.urlsplit(text)
    except ValueError:
        return ""
    if (parts.scheme.lower() != "https" or not parts.netloc or not parts.hostname
            or parts.username or parts.password or parts.query or parts.fragment
            or any(ord(c) < 33 or ord(c) == 127 for c in text)):
        return ""
    return text


def _bad(msg: str) -> tuple[dict, str]:
    return json.loads(json.dumps(DEFAULT_SETTINGS)), msg


def settings_block(raw: object) -> tuple[dict, str]:
    """Validate the settings `aipay` block -> (clean block, refusal text).

    Unknown keys are refused by name. A block is accepted only as a whole
    object; partial callers get the missing pieces as defaults (the console
    always saves the whole block through the one settings route)."""
    clean = json.loads(json.dumps(DEFAULT_SETTINGS))
    if raw is None:
        return clean, ""
    if not isinstance(raw, dict):
        return clean, "aipay must be an object"
    unknown = sorted(set(raw) - set(SETTINGS_KEYS))
    if unknown:
        return clean, "unknown aipay key: " + ", ".join(unknown)
    for key in ("enabled",):
        if key in raw and not isinstance(raw[key], bool):
            return clean, f"aipay.{key} must be true|false"
        if key in raw:
            clean[key] = raw[key]

    auto_raw = raw.get("auto_topup", {})
    if not isinstance(auto_raw, dict):
        return clean, "aipay.auto_topup must be an object"
    unknown = sorted(set(auto_raw) - set(AUTO_KEYS))
    if unknown:
        return clean, "unknown aipay.auto_topup key: " + ", ".join(unknown)
    auto = clean["auto_topup"]
    if "enabled" in auto_raw:
        if not isinstance(auto_raw["enabled"], bool):
            return clean, "aipay.auto_topup.enabled must be true|false"
        auto["enabled"] = auto_raw["enabled"]
    for key, lo, hi in (
        ("low_balance_cents", 0, MAX_MONEY_CENTS),
        ("daily_cap_cents", 0, MAX_MONEY_CENTS),
        ("monthly_cap_cents", 0, MAX_MONEY_CENTS),
    ):
        if key in auto_raw:
            val = auto_raw[key]
            if isinstance(val, bool) or not isinstance(val, int):
                return clean, f"aipay.auto_topup.{key} must be a whole number of cents"
            if not lo <= val <= hi:
                return clean, f"aipay.auto_topup.{key} must be between {lo} and {hi}"
            auto[key] = val
    if "tier_cents" in auto_raw:
        val = auto_raw["tier_cents"]
        if isinstance(val, bool) or not isinstance(val, int) or val not in TIER_SET:
            return clean, ("aipay.auto_topup.tier_cents must be one of "
                           "500, 1000, 5000, 10000")
        auto["tier_cents"] = val
    if auto["enabled"]:
        if not clean["enabled"]:
            return clean, ("aipay.auto_topup.enabled requires aipay.enabled=true "
                           "(the wallet master switch)")
        if not auto["daily_cap_cents"] or not auto["monthly_cap_cents"]:
            return clean, ("auto top-up needs a daily and a monthly cap greater "
                           "than zero")
        if auto["monthly_cap_cents"] < auto["daily_cap_cents"]:
            return clean, "aipay.auto_topup.monthly_cap_cents must be at least the daily cap"
        if auto["daily_cap_cents"] < auto["tier_cents"]:
            return clean, "aipay.auto_topup.daily_cap_cents must cover one tier"

    recv_raw = raw.get("receiving", {})
    if not isinstance(recv_raw, dict):
        return clean, "aipay.receiving must be an object"
    unknown = sorted(set(recv_raw) - set(RECEIVING_KEYS))
    if unknown:
        return clean, "unknown aipay.receiving key: " + ", ".join(unknown)
    recv = clean["receiving"]
    if "enabled" in recv_raw:
        if not isinstance(recv_raw["enabled"], bool):
            return clean, "aipay.receiving.enabled must be true|false"
        recv["enabled"] = recv_raw["enabled"]
    if "cloud_orders" in recv_raw:
        if not isinstance(recv_raw["cloud_orders"], bool):
            return clean, "aipay.receiving.cloud_orders must be true|false"
        recv["cloud_orders"] = recv_raw["cloud_orders"]
    for key, cap in (("shop_name", MAX_SHOP), ("chain", MAX_CHAIN),
                     ("recipient_address", MAX_ADDRESS)):
        if key in recv_raw:
            val = recv_raw[key]
            if not isinstance(val, str):
                return clean, f"aipay.receiving.{key} must be a string"
            val = val.strip()
            if len(val) > cap or any(ord(c) < 32 or ord(c) == 127 for c in val):
                return clean, f"aipay.receiving.{key} is too long or contains a control character"
            recv[key] = val
    if "webhook_url" in recv_raw:
        val = recv_raw["webhook_url"]
        if not isinstance(val, str):
            return clean, "aipay.receiving.webhook_url must be a string"
        val = val.strip()
        if val:
            parsed = _clean_https_url(val)
            if not parsed:
                return clean, "aipay.receiving.webhook_url must be an https URL with a host, no login and no query"
            val = parsed
        recv["webhook_url"] = val
    if recv["chain"] and not CHAIN_RE.match(recv["chain"]):
        return clean, "aipay.receiving.chain must be a short lowercase chain key"
    if recv["recipient_address"] and not ADDRESS_RE.match(recv["recipient_address"]):
        return clean, "aipay.receiving.recipient_address must be one address without spaces"
    if recv["webhook_url"] and not recv["cloud_orders"]:
        return clean, "aipay.receiving.webhook_url requires aipay.receiving.cloud_orders=true"
    if recv["enabled"]:
        if not clean["enabled"]:
            return clean, ("aipay.receiving.enabled requires aipay.enabled=true "
                           "(the wallet master switch)")
        if not recv["shop_name"]:
            return clean, "aipay.receiving.shop_name is required to receive payments"
        if not recv["chain"]:
            return clean, "aipay.receiving.chain is required to receive payments"
        if not recv["recipient_address"]:
            return clean, ("aipay.receiving.recipient_address is required to "
                           "receive payments")
    return clean, ""


def _settings_doc(settings: object) -> dict:
    if isinstance(settings, dict) and "aipay" in settings:
        return settings
    if settings is None:
        try:
            doc = json.loads(pp.settings_path(REPO).read_text(encoding="utf-8"))
            return doc if isinstance(doc, dict) else {}
        except (OSError, ValueError):
            return {}
    return settings if isinstance(settings, dict) else {}


def _block_from(settings: object) -> tuple[dict, str]:
    if settings is None:
        return settings_block(_settings_doc(None).get("aipay"))
    if not isinstance(settings, dict):
        return settings_block(settings)
    if "aipay" in settings:
        return settings_block(settings.get("aipay"))
    if set(settings) <= BLOCK_KEYS:
        return settings_block(settings)
    return settings_block(None)


def live_settings() -> tuple[dict, str]:
    return _block_from(None)


# ----------------------------------------------------------------- paths ----
def state_dir(state_dir: str | Path | None = None) -> Path:
    return Path(state_dir) if state_dir is not None else pp.state_dir(REPO)


def state_path(state_dir: str | Path | None = None) -> Path:
    return Path(state_dir or pp.state_dir(REPO)) / STATE_FILE


def aipay_home() -> Path:
    raw = os.environ.get("AIDOG_AIPAY_HOME", "").strip()
    if raw:
        return Path(raw)
    return Path.home() / ".aidog" / "aipay"


def runtime_cli_path(home: Path | None = None) -> Path | None:
    raw = os.environ.get("AIDOG_AIPAY_CLI", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_file() else None
    home = home or aipay_home()
    for candidate in (
        home / "runtime" / "package" / "agent" / "cli.mjs",
        Path.home() / ".aipay" / "agent-dist" / "package" / "agent" / "cli.mjs",
    ):
        if candidate.is_file():
            return candidate
    return None


def _slot_secret(name: str) -> str:
    try:
        val = os.environ.get(name) or envslots.slot_value(name) or ""
    except Exception:  # noqa: BLE001
        return ""
    return val.strip()


# -------------------------------------------------------------- state I/O ---
def _new_state() -> dict:
    return {
        "version": STATE_VERSION,
        "attempt": None,
        "hold": "",
        "history": [],
        "caps": {"days": {}, "months": {}},
        "last_notice": {},
        "webhook": {},
    }


def _num(value: object) -> bool:
    return not isinstance(value, bool) and isinstance(value, (int, float))


def _safe_reason(value: object, fallback: str = "unknown") -> str:
    text = str(value or "").strip().lower()
    if SAFE_REASON_RE.match(text):
        return text
    return fallback


def load_state(state_dir: str | Path | None = None) -> tuple[dict, str]:
    path = state_path(state_dir)
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return _new_state(), ""
    except OSError:
        return _new_state(), "state_unreadable"
    try:
        doc = json.loads(raw)
    except ValueError:
        return _new_state(), "state_unreadable"
    if not isinstance(doc, dict) or doc.get("version") != STATE_VERSION:
        return _new_state(), "state_unreadable"
    attempt = doc.get("attempt")
    if attempt is not None and not isinstance(attempt, dict):
        return _new_state(), "state_unreadable"
    history = doc.get("history")
    if history is None:
        history = []
    if not isinstance(history, list):
        return _new_state(), "state_unreadable"
    caps = doc.get("caps")
    if not isinstance(caps, dict):
        caps = {"days": {}, "months": {}}
    if not isinstance(caps.get("days", {}), dict) or not isinstance(caps.get("months", {}), dict):
        return _new_state(), "state_unreadable"
    hold = doc.get("hold", "")
    if not isinstance(hold, str):
        return _new_state(), "state_unreadable"
    return {
        "version": STATE_VERSION,
        "attempt": attempt,
        "hold": hold[:48],
        "history": history[-HISTORY_KEEP:],
        "caps": {
            "days": {k: v for k, v in caps.get("days", {}).items()
                     if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0},
            "months": {k: v for k, v in caps.get("months", {}).items()
                       if isinstance(k, str) and isinstance(v, int) and not isinstance(v, bool) and v >= 0},
        },
        "last_notice": doc.get("last_notice") if isinstance(doc.get("last_notice"), dict) else {},
        "webhook": doc.get("webhook") if isinstance(doc.get("webhook"), dict) else {},
    }, ""


def _atomic_write(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".aipay-", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def save_state(state: dict, state_dir: str | Path | None = None) -> None:
    _prune_caps(state, time.time())
    data = (json.dumps(state, ensure_ascii=False, indent=2, sort_keys=True) + "\n").encode("utf-8")
    _atomic_write(state_path(state_dir), data)


def _utc_keys(ts: float) -> tuple[str, str]:
    g = time.gmtime(ts)
    return time.strftime("%Y-%m-%d", g), time.strftime("%Y-%m", g)


def _prune_caps(state: dict, now: float) -> None:
    day, month = _utc_keys(now)
    days = state.setdefault("caps", {}).setdefault("days", {})
    months = state["caps"].setdefault("months", {})
    for k in list(days):
        try:
            if (datetime.strptime(str(k), "%Y-%m-%d").date()
                    - datetime.strptime(day, "%Y-%m-%d").date()).days < -40:
                days.pop(k, None)
        except (ValueError, TypeError):
            days.pop(k, None)
    # Keep recent months (a fixture clock can differ from wall clock across
    # a month boundary); only drop entries older than ~24 months.
    now_y, now_m = map(int, month.split("-"))
    for k in list(months):
        try:
            ky, km = map(int, str(k).split("-"))
            age = (now_y - ky) * 12 + (now_m - km)
        except (TypeError, ValueError):
            months.pop(k, None)
            continue
        if age < -1 or age > 24:
            months.pop(k, None)


def _cap_spent(state: dict, now: float) -> tuple[int, int]:
    day, month = _utc_keys(now)
    days = state.get("caps", {}).get("days", {})
    months = state.get("caps", {}).get("months", {})
    today = days.get(day, 0)
    this_month = months.get(month, 0)
    return (int(today) if isinstance(today, int) else 0,
            int(this_month) if isinstance(this_month, int) else 0)


def _cap_reserve(state: dict, now: float, cents: int) -> None:
    day, month = _utc_keys(now)
    days = state.setdefault("caps", {}).setdefault("days", {})
    months = state["caps"].setdefault("months", {})
    days[day] = int(days.get(day, 0)) + cents
    months[month] = int(months.get(month, 0)) + cents


def _cap_release(state: dict, now: float, cents: int) -> None:
    day, month = _utc_keys(now)
    days = state.setdefault("caps", {}).setdefault("days", {})
    months = state["caps"].setdefault("months", {})
    days[day] = max(0, int(days.get(day, 0)) - cents)
    months[month] = max(0, int(months.get(month, 0)) - cents)


def _notice(state: dict, action: str, reason: str, now: float) -> bool:
    doc = {"action": action[:32], "reason": _safe_reason(reason), "at": int(now)}
    if state.get("last_notice") != doc:
        state["last_notice"] = doc
        return True
    return False


# ------------------------------------------------------------------ lock ----
def _lock_acquire(state_dir: str | Path, now: float) -> bool:
    root = Path(state_dir)
    root.mkdir(parents=True, exist_ok=True)
    lock = root / "aipay.lock"
    for _ in range(2):
        try:
            lock.mkdir(mode=0o700)
            try:
                (lock / "at").write_text(str(now), encoding="utf-8")
            except OSError:
                pass
            return True
        except FileExistsError:
            try:
                age = now - float((lock / "at").read_text(encoding="utf-8"))
            except (OSError, ValueError):
                try:
                    age = now - lock.stat().st_mtime
                except OSError:
                    age = 0.0
            if age <= LOCK_STALE_SEC:
                return False
            try:
                for child in lock.iterdir():
                    try:
                        child.unlink()
                    except OSError:
                        pass
                lock.rmdir()
            except OSError:
                return False
        except OSError:
            return False
    return False


def _lock_release(state_dir: str | Path) -> None:
    lock = Path(state_dir) / "aipay.lock"
    try:
        at = lock / "at"
        if at.exists():
            at.unlink()
        lock.rmdir()
    except OSError:
        pass


# ------------------------------------------------------------- account -------
def tokenshubs_account() -> dict:
    """Resolve the active model endpoint and its key slot. Never returns the
    key in any serialized status; `key` is for the HTTP request only."""
    try:
        cfg = model_cli.resolve_model_config()
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "reason": "config_unavailable",
                "error": type(e).__name__, "key_slot": "", "key": ""}
    base = str(getattr(cfg, "base_url", "") or "").strip()
    try:
        parts = urllib.parse.urlsplit(base)
    except ValueError:
        parts = None
    if (parts is None or parts.scheme != "https"
            or parts.hostname != TOKENSHUBS_HOST
            or parts.port not in (None, 443)
            or (parts.path.rstrip("/") or "") not in ("", "/v1")):
        return {"ok": False, "reason": "not_tokenshubs", "base_url": base,
                "key_slot": "", "key": ""}
    raw_slots = str(getattr(cfg, "api_key_env", "") or "MODEL_API_KEY")
    slots = [s.strip() for s in raw_slots.split(",") if s.strip()]
    if not slots:
        slots = ["MODEL_API_KEY"]
    found: list[tuple[str, str]] = []
    for slot in slots:
        if not SLOT_RE.match(slot):
            continue
        val = (os.environ.get(slot) or envslots.slot_value(slot) or "").strip()
        if val:
            found.append((slot, val))
    if not found:
        return {"ok": False, "reason": "key_missing", "key_slot": slots[0],
                "key": ""}
    if len(found) > 1:
        return {"ok": False, "reason": "key_ambiguous", "key_slot": "",
                "key": ""}
    slot, val = found[0]
    if any(ord(c) < 33 or ord(c) == 127 for c in val) or len(val) > 4096:
        return {"ok": False, "reason": "key_invalid", "key_slot": slot,
                "key": ""}
    return {"ok": True, "reason": "", "key_slot": slot, "key": val,
            "base_url": base}


# ----------------------------------------------------------- TokensHubs API ---
class ThError(Exception):
    def __init__(self, code: str, status: int = 0, retry_after: int | None = None):
        self.code = code if TH_CODE_RE.match(code) else "TH-ERROR"
        self.status = int(status or 0)
        self.retry_after = retry_after
        super().__init__(self.code)


def _outbound_open(method: str, url: str, headers: dict, body: bytes | None,
                   timeout: float, settings: dict | None,
                   transport=None) -> tuple[int, dict, str]:
    if transport is not None:
        status, hdrs, text = transport(method, url, headers, body, timeout)
        return int(status), dict(hdrs or {}), str(text or "")
    # Respect the owner's outbound-proxy setting exactly like http_fetch; an
    # unusable configured proxy is a refusal, never a silent direct call.
    try:
        from . import tools as tools_mod
        out = tools_mod.outbound_config(settings)
    except Exception:
        out = {"state": "off", "url": ""}
    if out.get("state") == "bad_url":
        return 0, {}, ""
    if out.get("state") == "ready":
        opener = tools_mod.outbound_opener(out)
    else:
        from . import netguard as netguard_mod
        opener = netguard_mod.origin_lock_opener()
    req = urllib.request.Request(url, data=body, method=method)
    for k, v in headers.items():
        req.add_header(k, v)
    try:
        with opener.open(req, timeout=timeout) as resp:
            data = resp.read(MAX_BODY + 1)
            status = int(getattr(resp, "status", 200) or 200)
            if len(data) > MAX_BODY:
                return status, {}, ""
            text = data.decode("utf-8", "replace")
            hdrs = {str(k).lower(): str(v) for k, v in resp.headers.items()}
            return status, hdrs, text
    except urllib.error.HTTPError as e:
        try:
            data = e.read(MAX_BODY + 1)
            text = data[:MAX_BODY].decode("utf-8", "replace")
        except OSError:
            text = ""
        hdrs = {}
        try:
            hdrs = {str(k).lower(): str(v) for k, v in e.headers.items()}
        except Exception:  # noqa: BLE001
            pass
        return int(e.code), hdrs, text
    except Exception:  # noqa: BLE001 -- network class only, never URL/message
        return 0, {}, ""


class TokensHubsClient:
    def __init__(self, key: str, *, transport=None, settings: dict | None = None,
                 now=None):
        self._key = key
        self._transport = transport
        self._settings = settings
        self._now = now if now is not None else time.time

    def _headers(self, *, post: bool = False, idem: str = "") -> dict:
        h = {"Authorization": "Bearer " + self._key,
             "Accept": "application/json",
             "User-Agent": "aidog-aipay/1"}
        if post:
            h["Content-Type"] = "application/json"
        if idem:
            h["Idempotency-Key"] = idem
        return h

    def _call(self, method: str, path: str, *, body: dict | None = None,
              idem: str = "") -> dict:
        url = TOKENSHUBS_BASE + path
        data = None if body is None else json.dumps(body, separators=(",", ":")).encode("utf-8")
        status, hdrs, text = _outbound_open(
            method, url, self._headers(post=body is not None, idem=idem),
            data, HTTP_TIMEOUT, self._settings, self._transport)
        if status == 0:
            raise ThError("TH-NETWORK", 0)
        try:
            doc = json.loads(text) if text else None
        except ValueError:
            doc = None
        if not (200 <= status < 300):
            code = "TH-HTTP-" + str(status)
            if isinstance(doc, dict) and isinstance(doc.get("error"), dict):
                c = doc["error"].get("code")
                if isinstance(c, str) and TH_CODE_RE.match(c):
                    code = c
            retry = None
            try:
                retry = int(hdrs.get("retry-after") or 0) or None
            except (TypeError, ValueError):
                retry = None
            raise ThError(code, status, retry)
        if doc is None:
            raise ThError("TH-BAD-JSON", status)
        if not isinstance(doc, dict):
            raise ThError("TH-BAD-JSON", status)
        return doc

    def balance(self) -> int:
        doc = self._call("GET", "/v1/balance")
        data = doc.get("data")
        if not isinstance(data, dict):
            raise ThError("TH-BAD-BALANCE", 200)
        raw = data.get("personal_balance")
        if isinstance(raw, str) and raw.isdigit():
            raw = int(raw)
        if isinstance(raw, bool) or not isinstance(raw, int) or raw < 0:
            raise ThError("TH-BAD-BALANCE", 200)
        return raw

    def create_order(self, tier_cents: int, order_key: str) -> dict:
        return self._call("POST", "/agent/v1/recharge/orders",
                          body={"tier_cents": int(tier_cents)}, idem=order_key)

    def get_order(self, order_no: str) -> dict:
        return self._call("GET", "/agent/v1/recharge/orders/" + urllib.parse.quote(order_no, safe=""))

    def verify_order(self, order_no: str) -> dict:
        return self._call("POST", "/agent/v1/recharge/orders/" + urllib.parse.quote(order_no, safe="")
                          + "/verify", body={})

    def cancel_order(self, order_no: str) -> dict:
        return self._call("POST", "/agent/v1/recharge/orders/" + urllib.parse.quote(order_no, safe="")
                          + "/cancel", body={})


def _order_doc(doc: object) -> dict:
    if not isinstance(doc, dict):
        return {}
    if isinstance(doc.get("order"), dict):
        o = dict(doc["order"])
        for k in ("replayed", "credited"):
            if k in doc and k not in o:
                o[k] = doc[k]
        return o
    data = doc.get("data")
    if isinstance(data, dict) and isinstance(data.get("order"), dict):
        return _order_doc(data)
    return doc


def _int_field(val: object) -> int | None:
    if isinstance(val, bool):
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, str) and val.isdigit():
        return int(val)
    return None


def _parse_expiry(raw: object) -> float | None:
    if _num(raw):
        f = float(raw)
        if f > 1e12:
            f /= 1000.0
        if f > 0:
            return f
    if isinstance(raw, str) and raw.strip():
        s = raw.strip()
        try:
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            return None
    return None


def _parse_order_fields(doc: object, *, require_checkout: bool = True) -> dict:
    order = _order_doc(doc)
    if not isinstance(order, dict):
        return {}
    out: dict = {}
    order_no = order.get("order_no")
    if not isinstance(order_no, str) or not (1 <= len(order_no) <= 96) \
            or not re.match(r"^[A-Za-z0-9_.:-]+$", order_no):
        return {}
    out["order_no"] = order_no
    status = order.get("status")
    out["provider_status"] = status if isinstance(status, str) and len(status) <= 24 else ""
    credits = _int_field(order.get("credits_to_mint"))
    if credits is not None:
        if credits <= 0:
            return {}
        out["credits_to_mint"] = credits
    if "amount_usd_cents" in order:
        amount = _int_field(order.get("amount_usd_cents"))
        if amount is None or amount <= 0:
            return {}
        out["amount_usd_cents"] = amount
    if require_checkout or "checkout_url" in order:
        cu = order.get("checkout_url")
        if not isinstance(cu, str) or len(cu) > 1024:
            return {}
        try:
            parts = urllib.parse.urlsplit(cu)
        except ValueError:
            return {}
        if (parts.scheme != "https" or not parts.hostname or parts.username
                or parts.password or any(ord(c) < 33 for c in cu)):
            return {}
        out["checkout_url"] = cu
    if "expires_at" in order:
        out["expires_at"] = _parse_expiry(order.get("expires_at"))
    credited = order.get("credited")
    out["credited"] = credited is True
    return out


# ------------------------------------------------------------- runtime -------
HOME_ENV_KEYS = (
    "PATH", "HOME", "USER", "USERPROFILE", "TMPDIR", "TEMP", "TMP",
    "LANG", "LC_ALL", "SYSTEMROOT", "PATHEXT", "COMSPEC",
    "HTTPS_PROXY", "HTTP_PROXY", "NO_PROXY", "https_proxy", "http_proxy",
    "no_proxy", "SSL_CERT_FILE", "NODE_EXTRA_CA_CERTS", "XDG_CONFIG_HOME",
)


class AipayError(Exception):
    def __init__(self, code: str, *, next_action: str = "", retryable: bool = False):
        self.code = _safe_reason(code, "runtime_error")
        self.next_action = next_action[:32]
        self.retryable = bool(retryable)
        super().__init__(self.code)


def _runtime_env(home: Path, *, extra_slot: tuple[str, str] | None = None) -> dict:
    env = {k: os.environ[k] for k in HOME_ENV_KEYS if k in os.environ}
    env["AIPAY_AGENT_HOME"] = str(home)
    # Forbidden: the agent must never inherit an approval or main-wallet
    # passphrase from the service environment. Explicitly drop them.
    for forbidden in ("AIPAY_AGENT_APPROVAL_PASSPHRASE", "AIPAY_AGENT_PASSPHRASE",
                      "AIPAY_AGENT_MNEMONIC", "AIPAY_AGENT_MNEMONIC_FILE"):
        env.pop(forbidden, None)
    if extra_slot:
        name, value = extra_slot
        if value:
            env[name] = value
    else:
        val = (os.environ.get(PASSPHRASE_SLOT) or envslots.slot_value(PASSPHRASE_SLOT) or "").strip()
        if val:
            env[RUNTIME_PASSPHRASE_ENV] = val
    return env


def _error_code_from_stderr(err: str) -> str:
    m = ERR_CODE_RE.search(err or "")
    return m.group(1) if m else "runtime_error"


def validate_import_package(package_text: object, passphrase: object) -> str:
    """Validate and return canonical package JSON text; never echoes contents."""
    if not isinstance(passphrase, str) or len(passphrase) < 8 or len(passphrase) > 256:
        raise AipayError("passphrase_invalid")
    if any(ord(c) < 32 or ord(c) == 127 for c in passphrase):
        raise AipayError("passphrase_invalid")
    if isinstance(package_text, dict):
        raw = package_text
    elif isinstance(package_text, str):
        if not package_text.strip() or len(package_text) > PACKAGE_MAX_CHARS:
            raise AipayError("package_invalid")
        try:
            raw = json.loads(package_text)
        except ValueError:
            raise AipayError("package_invalid") from None
    else:
        raise AipayError("package_invalid")
    if not isinstance(raw, dict):
        raise AipayError("package_invalid")
    text = json.dumps(raw, ensure_ascii=False, separators=(",", ":"))
    if len(text) > PACKAGE_MAX_CHARS:
        raise AipayError("package_invalid")
    return text


def import_subwallet(package_text: object, passphrase: object, *, runtime=None) -> dict:
    runtime = runtime if runtime is not None else AipayRuntime()
    validate_import_package(package_text, passphrase)
    return runtime.import_subwallet(package_text, passphrase)


class AipayRuntime:
    """Thin bridge to the operator-installed official `aipay-agent` CLI.

    Only one-shot `tool <allowlisted>` invocations are allowed here; wallet /
    approval / grant commands are human CLI helpers elsewhere in this module
    and are never reachable from the console or the service loop."""
    def __init__(self, *, home: Path | None = None, cli_path: Path | None = None,
                 node: str | None = None, runner=None, passphrase: str | None = None):
        self.home = Path(home) if home is not None else aipay_home()
        self.cli_path = Path(cli_path) if cli_path is not None else runtime_cli_path(self.home)
        self.node = node or shutil.which("node") or ""
        self._runner = runner
        self._passphrase = passphrase

    def info(self) -> dict:
        version = ""
        installed = bool(self.cli_path and self.cli_path.is_file())
        if installed:
            try:
                pkg = json.loads((self.cli_path.parent.parent / "package.json").read_text(encoding="utf-8"))
                if isinstance(pkg.get("version"), str):
                    version = pkg["version"][:24]
            except (OSError, ValueError):
                version = ""
        return {"installed": installed, "node_found": bool(self.node),
                "version": version, "ready": bool(installed and self.node),
                "home": str(self.home)}

    def import_subwallet(self, package_text: str, passphrase: str) -> dict:
        """Import an encrypted AIPAY key package without echoing it.

        The package is written to a 0600 temp file under the private runtime
        home, handed to the official CLI through its path argument, and the
        passphrase travels only in the child environment. The temp directory is
        removed in a finally block. Returns public sub-wallet metadata only."""
        text = validate_import_package(package_text, passphrase)
        if not (self.cli_path and self.cli_path.is_file()):
            raise AipayError("runtime_missing")
        if not self.node:
            raise AipayError("node_missing")
        try:
            self.home.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.home, 0o700)
            except OSError:
                pass
            tmpdir = tempfile.mkdtemp(prefix=".import-", dir=str(self.home))
        except OSError:
            raise AipayError("runtime_home_unwritable") from None
        pkgfile = Path(tmpdir) / "package.json"
        try:
            try:
                os.chmod(tmpdir, 0o700)
            except OSError:
                pass
            pkgfile.write_text(text, encoding="utf-8")
            try:
                os.chmod(pkgfile, 0o600)
            except OSError:
                pass
            env = _runtime_env(self.home, extra_slot=(RUNTIME_PASSPHRASE_ENV, passphrase))
            argv = [self.node, str(self.cli_path), "subwallet", "import",
                    "--package", str(pkgfile)]
            if self._runner is not None:
                rc, out, err = self._runner(argv, env)
            else:
                try:
                    proc = subprocess.run(argv, env=env, cwd=str(self.home),
                                          capture_output=True, text=True,
                                          timeout=RUNTIME_TIMEOUT)
                    rc, out, err = proc.returncode, proc.stdout, proc.stderr
                except subprocess.TimeoutExpired:
                    raise AipayError("runtime_timeout") from None
                except OSError:
                    raise AipayError("runtime_spawn_failed") from None
            if int(rc) != 0:
                raise AipayError(_error_code_from_stderr(err))
        finally:
            try:
                shutil.rmtree(tmpdir, ignore_errors=True)
            except OSError:
                pass
        try:
            before = self._subwallet_rows()
        except AipayError:
            before = []
        try:
            after = self._subwallet_rows()
        except AipayError:
            after = []
        known = {(r.get("family"), r.get("address")) for r in before}
        new_rows = [r for r in after if (r.get("family"), r.get("address")) not in known]
        chosen = new_rows[-1] if new_rows else (after[-1] if after else None)
        return {"ok": True, "subwallet": chosen, "subwallets": after}

    def _subwallet_rows(self) -> list[dict]:
        raw = self.call("aipay_subwallet_list", {})
        rows = raw.get("subWallets") if isinstance(raw, dict) else None
        out = []
        if isinstance(rows, list):
            for row in rows:
                if isinstance(row, dict) and isinstance(row.get("address"), str):
                    out.append({"family": str(row.get("family") or "")[:16],
                                "address": row["address"][:MAX_ADDRESS]})
        return out

    def call(self, name: str, args: dict | None = None) -> object:
        if name not in ALLOWED_TOOLS:
            raise AipayError("tool_not_allowed")
        if not (self.cli_path and self.cli_path.is_file()):
            raise AipayError("runtime_missing")
        if not self.node:
            raise AipayError("node_missing")
        try:
            self.home.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.home, 0o700)
            except OSError:
                pass
        except OSError:
            raise AipayError("runtime_home_unwritable") from None
        env = _runtime_env(self.home, extra_slot=(RUNTIME_PASSPHRASE_ENV, self._passphrase)
                           if self._passphrase is not None else None)
        payload = json.dumps(args or {}, separators=(",", ":"))
        argv = [self.node, str(self.cli_path), "tool", name, "--json", payload]
        if self._runner is not None:
            rc, out, err = self._runner(argv, env)
        else:
            try:
                proc = subprocess.run(argv, env=env, cwd=str(self.home),
                                      capture_output=True, text=True,
                                      timeout=RUNTIME_TIMEOUT)
                rc, out, err = proc.returncode, proc.stdout, proc.stderr
            except subprocess.TimeoutExpired:
                raise AipayError("runtime_timeout") from None
            except OSError:
                raise AipayError("runtime_spawn_failed") from None
        if rc != 0:
            code = "runtime_error"
            m = ERR_CODE_RE.search(err or "")
            if m:
                code = m.group(1)
            next_action = ""
            retryable = False
            nm = re.search(r"next_action=([a-z_]{1,32})", err or "")
            if nm:
                next_action = nm.group(1)
            retryable = "retryable=true" in (err or "")
            raise AipayError(code, next_action=next_action, retryable=retryable)
        try:
            return json.loads(out or "")
        except ValueError:
            raise AipayError("runtime_bad_output") from None


def _runtime_info(runtime) -> dict:
    if runtime is None:
        return AipayRuntime().info()
    try:
        info = runtime.info()
    except Exception:  # noqa: BLE001
        info = {}
    if not isinstance(info, dict):
        info = {}
    return {
        "installed": bool(info.get("installed")),
        "node_found": bool(info.get("node_found")),
        "version": str(info.get("version") or "")[:24],
        "ready": bool(info.get("ready")),
    }


def _call_runtime(runtime, name: str, args: dict | None = None):
    try:
        return runtime.call(name, args or {})
    except AipayError as e:
        raise
    except Exception as e:  # noqa: BLE001 -- fake/injected runtime errors
        code = getattr(e, "code", None)
        if isinstance(code, str) and SAFE_REASON_RE.match(code):
            raise AipayError(code) from None
        raise AipayError("runtime_error") from None


# ------------------------------------------------------------ policy read ----
def summarize_policy(doc: object) -> dict:
    """Sanitized policy status (no signatures, no raw capability material)."""
    out = {"state": "unavailable", "reason": "", "capabilities": 0,
           "unsigned": 0, "pending_escalations": 0, "expires_at": "",
           "capability_ids": [], "remaining_fp": []}
    if not isinstance(doc, dict):
        out["reason"] = "bad_output"
        return out
    kill = doc.get("killSwitch")
    killed = bool(isinstance(kill, dict) and kill.get("killed") is True)
    caps = doc.get("capabilities")
    if not isinstance(caps, list):
        out["reason"] = "bad_output"
        return out
    pending = _int_field(doc.get("pendingEscalations"))
    out["pending_escalations"] = pending if pending is not None and pending >= 0 else 0
    valid_ids: list[str] = []
    unsigned = 0
    expiries: list[float] = []
    remaining_fp: list[str] = []
    for row in caps:
        if not isinstance(row, dict):
            continue
        cap = row.get("capability") if isinstance(row.get("capability"), dict) else {}
        signed = row.get("signed") is True
        trusted = row.get("trusted") is True
        expired = row.get("expired") is True
        revoked = row.get("revoked") is True
        if not signed:
            unsigned += 1
        if signed and trusted and not expired and not revoked and not killed:
            cid = cap.get("id") if isinstance(cap.get("id"), str) else ""
            if cid:
                valid_ids.append(cid[:64])
            exp = cap.get("expiry")
            if _num(exp):
                expiries.append(float(exp))
            rem = row.get("remaining")
            if isinstance(rem, list):
                for r in rem:
                    if isinstance(r, dict):
                        remaining_fp.append(json.dumps({
                            "asset": r.get("asset"), "window": r.get("window"),
                            "total": r.get("total")}, sort_keys=True)[:160])
    out["unsigned"] = unsigned
    out["capabilities"] = len(valid_ids)
    out["capability_ids"] = sorted(valid_ids)[:32]
    out["remaining_fp"] = sorted(remaining_fp)[:32]
    if expiries:
        out["expires_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(min(expiries)))
    if killed:
        out["state"] = "kill_switch"
        out["reason"] = "session_killed"
    elif valid_ids:
        out["state"] = "ready"
    elif unsigned:
        out["state"] = "unsigned"
        out["reason"] = "capability_unsigned"
    else:
        out["state"] = "missing"
        out["reason"] = "capability_missing"
    return out


def _policy_fp(summary: dict, block: dict, now: float) -> str:
    doc = {"killed": summary.get("state") == "kill_switch",
           "ids": summary.get("capability_ids", []),
           "remaining": summary.get("remaining_fp", []),
           "unsigned": summary.get("unsigned", 0),
           "tier": block.get("auto_topup", {}).get("tier_cents"),
           "daily": block.get("auto_topup", {}).get("daily_cap_cents"),
           "monthly": block.get("auto_topup", {}).get("monthly_cap_cents"),
           "day": _utc_keys(now)[0]}
    raw = json.dumps(doc, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:24]


def _quote_normalize(doc: object) -> dict:
    if not isinstance(doc, dict):
        raise AipayError("quote_invalid")
    chain = doc.get("chainKey")
    recipient = doc.get("recipientAddress")
    symbol = doc.get("symbol")
    amount = doc.get("amount")
    if not isinstance(chain, str) or not CHAIN_RE.match(chain):
        raise AipayError("quote_invalid")
    if not isinstance(recipient, str) or not ADDRESS_RE.match(recipient):
        raise AipayError("quote_invalid")
    if not isinstance(symbol, str) or not (1 <= len(symbol) <= 24):
        raise AipayError("quote_invalid")
    amount_s = str(amount).strip() if isinstance(amount, (str, int, float)) and not isinstance(amount, bool) else ""
    try:
        if not amount_s or Decimal(amount_s) <= 0:
            raise InvalidOperation
    except (InvalidOperation, ValueError):
        raise AipayError("quote_invalid") from None
    if len(amount_s) > 32:
        raise AipayError("quote_invalid")
    pre = doc.get("preflight")
    if not isinstance(pre, dict) or not isinstance(pre.get("ok"), bool):
        raise AipayError("quote_invalid")
    pol = doc.get("policy")
    if not isinstance(pol, dict):
        raise AipayError("policy_unavailable")
    decision = pol.get("decision")
    if decision not in ("allow", "escalate", "deny"):
        raise AipayError("policy_unavailable")
    reason = _safe_reason(pol.get("reason"), "policy_unknown")
    pre_reason = _safe_reason(pre.get("reason"), "preflight_failed")
    return {
        "chain_key": chain[:32],
        "asset": symbol[:24],
        "recipient_address": recipient[:MAX_ADDRESS],
        "amount": amount_s[:32],
        "policy_decision": decision,
        "policy_reason": reason,
        "preflight_ok": bool(pre["ok"]),
        "preflight_reason": "" if pre["ok"] else pre_reason,
    }


def _grant_command(block: dict, quote: dict, now: float) -> str:
    """Copyable human-only grant command; no secret is included."""
    auto = block.get("auto_topup", {})
    tier_usd = Decimal(int(auto.get("tier_cents", 0))) / Decimal(100)
    daily_usd = Decimal(int(auto.get("daily_cap_cents", 0))) / Decimal(100)
    monthly_usd = Decimal(int(auto.get("monthly_cap_cents", 0))) / Decimal(100)
    try:
        amt = Decimal(str(quote.get("amount", "")))
    except InvalidOperation:
        return ""
    if amt <= 0 or amt > tier_usd:
        return ""
    if not (amt <= daily_usd <= monthly_usd):
        return ""
    escalate = amt + Decimal("0.01")
    expiry = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now + GRANT_DAYS * 86400))

    def dec(d: Decimal) -> str:
        s = format(d.normalize(), "f")
        return s if s else "0"

    args = ["python3", "-m", "mycore.aipay", "grant",
            "--chain", str(quote["chain_key"]),
            "--asset", str(quote["asset"]),
            "--to", str(quote["recipient_address"]),
            "--per-payment", dec(amt),
            "--per-window", dec(daily_usd),
            "--window-seconds", "86400",
            "--total", dec(monthly_usd),
            "--approval-mode", "auto",
            "--escalate-above", dec(escalate),
            "--expiry", expiry]
    return " ".join(shlex.quote(a) for a in args)


def _human_grant_command() -> str:
    return "python3 -m mycore.aipay grant --chain <chain> --asset <asset> --to <recipient> ..."


# ----------------------------------------------------------- read / status ---
def _fmt_usd(credits: int | None) -> str | None:
    if credits is None:
        return None
    whole, frac = divmod(int(credits), CREDITS_PER_USD)
    if frac == 0:
        return f"{whole}.00"
    s = f"{frac:06d}".rstrip("0")
    if len(s) < 2:
        s += "0" * (2 - len(s))
    return f"{whole}.{s}"


def _balance_state(credits: int | None) -> str:
    return "ok" if credits is not None else "unavailable"


def _public_attempt(attempt: dict | None, block: dict, now: float) -> dict | None:
    if not isinstance(attempt, dict):
        return None
    tier = attempt.get("tier_cents")
    tier_usd = f"{(int(tier) / 100):.2f}" if isinstance(tier, int) and not isinstance(tier, bool) else ""
    status = str(attempt.get("status") or "preparing")
    grant = ""
    if status == "needs_policy" and isinstance(attempt.get("quote"), dict):
        grant = _grant_command(block, attempt["quote"], now)
    tx = attempt.get("tx_hash")
    order_no = attempt.get("order_no")
    q = attempt.get("quote") if isinstance(attempt.get("quote"), dict) else {}
    exp = attempt.get("expires_at")
    return {
        "order_no": order_no if isinstance(order_no, str) else "",
        "status": status,
        "tier_cents": tier if isinstance(tier, int) and not isinstance(tier, bool) else None,
        "tier_usd": tier_usd,
        "created_at": int(attempt.get("created_at") or 0),
        "expires_at": int(exp) if _num(exp) else None,
        "credits_to_mint": attempt.get("credits_to_mint") if isinstance(attempt.get("credits_to_mint"), int) else None,
        "tx_hash": tx if isinstance(tx, str) else "",
        "chain_key": attempt.get("chain_key") if isinstance(attempt.get("chain_key"), str) else "",
        "provider_status": attempt.get("provider_status") if isinstance(attempt.get("provider_status"), str) else "",
        "credited": bool(attempt.get("credited")),
        "quote": {
            "chain_key": str(q.get("chain_key", "")),
            "asset": str(q.get("asset", "")),
            "recipient_address": str(q.get("recipient_address", "")),
            "amount": str(q.get("amount", "")),
            "policy_decision": str(q.get("policy_decision", "")),
            "policy_reason": str(q.get("policy_reason", "")),
            "preflight_ok": q.get("preflight_ok") if isinstance(q.get("preflight_ok"), bool) else None,
            "preflight_reason": str(q.get("preflight_reason", "")),
        } if q else None,
        "grant_command": grant,
        "can_cancel": bool(order_no and not tx and status in ("order_ready", "needs_policy", "ready")),
        "needs_attention": bool(status == "needs_policy"),
    }


def _public_history(rows: object) -> list[dict]:
    out = []
    if not isinstance(rows, list):
        return out
    for row in list(reversed(rows))[:10]:
        if not isinstance(row, dict):
            continue
        out.append({
            "order_no": str(row.get("order_no") or "")[:96],
            "status": str(row.get("status") or "")[:24],
            "reason": str(row.get("reason") or "")[:48],
            "tier_cents": row.get("tier_cents") if isinstance(row.get("tier_cents"), int) else None,
            "credits": row.get("credits") if isinstance(row.get("credits"), int) else None,
            "tx_hash": str(row.get("tx_hash") or "")[:128],
            "at": int(row.get("at") or 0),
        })
    return out


def _merchant_profile(doc: object) -> dict | None:
    if not isinstance(doc, dict):
        return None
    prof = doc.get("profile") if "profile" in doc else doc
    if not isinstance(prof, dict):
        return None
    addr = prof.get("recipientAddress") or prof.get("recipient_address")
    shop = prof.get("shopName") or prof.get("shop_name")
    if not isinstance(addr, str) or not addr:
        return None
    return {"shop_name": shop[:MAX_SHOP] if isinstance(shop, str) else "",
            "recipient_address": addr[:MAX_ADDRESS]}


def collect_status(settings: object = None, *, state_dir: str | Path | None = None,
                   runtime=None, transport=None, account: dict | None = None,
                   now: float | None = None, probe: bool = True) -> dict:
    """Read-only status for the console card. Never creates an order or pays."""
    now = time.time() if now is None else float(now)
    block, block_err = _block_from(settings)
    st, st_err = load_state(state_dir)
    runtime = runtime if runtime is not None else AipayRuntime()
    info = _runtime_info(runtime)
    subwallets: list[dict] = []
    policy = {"state": "unavailable", "reason": "", "capabilities": 0,
              "unsigned": 0, "pending_escalations": 0, "expires_at": ""}
    merchant = None
    merchant_error = ""
    if probe and info.get("ready"):
        try:
            sw = _call_runtime(runtime, "aipay_subwallet_list", {})
            rows = sw.get("subWallets") if isinstance(sw, dict) else None
            if isinstance(rows, list):
                for row in rows:
                    if isinstance(row, dict) and isinstance(row.get("address"), str):
                        subwallets.append({
                            "family": str(row.get("family") or "")[:16],
                            "address": row["address"][:MAX_ADDRESS],
                        })
        except AipayError:
            pass
        try:
            raw = _call_runtime(runtime, "aipay_policy_status", {})
            policy = summarize_policy(raw)
        except AipayError as e:
            policy = {"state": "unavailable", "reason": e.code,
                      "capabilities": 0, "unsigned": 0,
                      "pending_escalations": 0, "expires_at": ""}
        try:
            raw = _call_runtime(runtime, "aipay_merchant_profile_get", {})
            merchant = _merchant_profile(raw)
        except AipayError as e:
            merchant_error = e.code
    elif probe and not info.get("ready"):
        policy["reason"] = ("runtime_missing" if not info.get("installed")
                            else "node_missing")

    # TokensHubs balance (read-only; no charge).
    acct = account if account is not None else tokenshubs_account()
    ts = {"state": "unavailable", "reason": "", "key_slot": "",
          "balance_credits": None, "balance_usd": None}
    if isinstance(acct, dict):
        ts["key_slot"] = str(acct.get("key_slot") or "")
        if not acct.get("ok"):
            ts["state"] = str(acct.get("reason") or "unavailable")
            ts["reason"] = ts["state"]
        else:
            try:
                client = TokensHubsClient(str(acct.get("key") or ""), transport=transport)
                bal = client.balance()
                ts.update({"state": "ok", "balance_credits": bal,
                           "balance_usd": _fmt_usd(bal)})
            except ThError as e:
                ts["state"] = ("unauth" if e.status in (401, 403)
                               else "rate_limited" if e.status == 429
                               else "unavailable")
                ts["reason"] = e.code
    auto = block.get("auto_topup", {})
    attempt = st.get("attempt") if isinstance(st, dict) else None
    hold = st.get("hold", "") if isinstance(st, dict) else "state_unreadable"
    if st_err:
        hold = "state_unreadable"
    if block_err:
        auto_state = "invalid_settings"
    elif not block.get("enabled") or not auto.get("enabled"):
        auto_state = "off"
    elif hold:
        auto_state = "held"
    elif attempt:
        auto_state = str(attempt.get("status") or "preparing")
    elif ts.get("state") == "ok" and isinstance(ts.get("balance_credits"), int):
        low = int(auto.get("low_balance_cents") or 0) * CREDITS_PER_CENT
        auto_state = "low" if ts["balance_credits"] < low else "idle"
    else:
        auto_state = "idle"
    spent_day, spent_month = _cap_spent(st, now) if isinstance(st, dict) else (0, 0)
    passphrase_set = False
    try:
        passphrase_set = bool((os.environ.get(PASSPHRASE_SLOT)
                               or envslots.slot_value(PASSPHRASE_SLOT) or "").strip())
    except Exception:  # noqa: BLE001
        passphrase_set = False
    cloud_key_set = bool(_slot_secret(CLOUD_KEY_SLOT))
    webhook_secret_set = bool(_slot_secret(WEBHOOK_SECRET_SLOT))
    recv = block.get("receiving", {})
    webhook_last = st.get("webhook") if isinstance(st, dict) and isinstance(st.get("webhook"), dict) else {}
    recv_applied = bool(merchant and merchant.get("recipient_address") == recv.get("recipient_address")
                        and merchant.get("shop_name") == recv.get("shop_name"))
    return {
        "ok": True,
        "settings": block,
        "settings_error": block_err,
        "wallet": {
            "runtime_installed": info["installed"],
            "node_found": info["node_found"],
            "runtime_version": info["version"],
            "ready": info["ready"],
            "subwallets": subwallets[:8],
            "passphrase_set": passphrase_set,
            "cloud_key_set": cloud_key_set,
            "webhook_secret_set": webhook_secret_set,
            "policy": {
                "state": policy.get("state", "unavailable"),
                "reason": policy.get("reason", ""),
                "capabilities": int(policy.get("capabilities") or 0),
                "unsigned": int(policy.get("unsigned") or 0),
                "pending_escalations": int(policy.get("pending_escalations") or 0),
                "expires_at": str(policy.get("expires_at") or ""),
            },
            "setup": {
                "import_command": "python3 -m mycore.aipay import-subwallet --package <your-package.json>",
                "grant_example": _human_grant_command(),
            },
        },
        "tokenshubs": ts,
        "auto": {
            "state": auto_state,
            "enabled": bool(block.get("enabled") and auto.get("enabled")),
            "hold": hold,
            "attempt": _public_attempt(attempt, block, now),
            "receipts": _public_history(st.get("history") if isinstance(st, dict) else []),
            "spent_today_cents": spent_day,
            "spent_month_cents": spent_month,
            "last_notice": st.get("last_notice") if isinstance(st, dict) and isinstance(st.get("last_notice"), dict) else {},
            "can_resume": bool(hold and not st_err),
            "can_topup": bool(not block_err and block.get("enabled") and auto.get("enabled") and not hold),
            "can_cancel": bool(attempt and not hold and not (attempt or {}).get("tx_hash")
                               and attempt.get("order_no")
                               and str(attempt.get("status")) in ("order_ready", "needs_policy", "ready")),
        },
        "receiving": {
            "saved": recv,
            "enabled": bool(block.get("enabled") and recv.get("enabled")),
            "applied_profile": merchant,
            "applied": recv_applied,
            "state": ("off" if not (block.get("enabled") and recv.get("enabled"))
                      else "ready" if recv_applied else "saved"),
            "error": merchant_error,
            "webhook_secret_set": webhook_secret_set,
            "webhook_test": {
                "ok": bool(webhook_last.get("ok")),
                "status": webhook_last.get("status") if isinstance(webhook_last.get("status"), int) else None,
                "reason": str(webhook_last.get("reason") or "")[:64],
                "at": int(webhook_last.get("at") or 0),
            } if webhook_last else None,
        },
        "state_error": st_err,
    }


# ------------------------------------------------------ cloud merchant ----
class CloudError(Exception):
    def __init__(self, code: str, status: int = 0):
        self.code = _safe_reason(code, "cloud_error")
        self.status = int(status or 0)
        super().__init__(self.code)


def _cloud_reason_from_status(status: int) -> str:
    if status == 401:
        return "cloud_unauthorized"
    if status == 403:
        return "cloud_forbidden"
    if status == 429:
        return "cloud_rate_limited"
    if 400 <= status < 500:
        return "cloud_validation_failed"
    if status >= 500:
        return "cloud_upstream_error"
    return "cloud_error"


def _cloud_call(method: str, path: str, key: str, body: dict | None = None, *,
                transport=None, settings: dict | None = None) -> dict:
    url = AIPAY_API_BASE + path
    headers = {"Authorization": "Bearer " + key, "Accept": "application/json",
               "User-Agent": "aidog-aipay/1"}
    data = None
    if body is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(body, separators=(",", ":")).encode("utf-8")
    status, _hdrs, text = _outbound_open(method, url, headers, data,
                                          HTTP_TIMEOUT, settings, transport)
    if status == 0:
        raise CloudError("cloud_network", 0)
    try:
        doc = json.loads(text) if text else None
    except ValueError:
        doc = None
    if not (200 <= status < 300):
        code = _cloud_reason_from_status(status)
        if isinstance(doc, dict) and isinstance(doc.get("error"), dict):
            c = doc["error"].get("code")
            if isinstance(c, str) and re.match(r"^[a-z][a-z0-9_]{0,40}$", c):
                code = "cloud_" + c
        raise CloudError(code, status)
    if not isinstance(doc, dict):
        raise CloudError("cloud_bad_json", status)
    return doc


def _clean_cloud_test_error(raw: object) -> str:
    if raw is None or raw == "":
        return ""
    text = str(raw).strip().lower()
    if text.startswith("network_error"):
        return "network_error"
    if text.startswith("timeout"):
        return "timeout"
    m = re.match(r"^[a-z][a-z0-9_]{0,40}$", text)
    if m:
        return text
    m = re.match(r"^(http_[0-9]{3})$", text)
    return m.group(1) if m else "callback_rejected"


def configure_cloud_webhook(settings: object = None, *, store_secret=None,
                            transport=None, state_dir: str | Path | None = None,
                            now: float | None = None, cloud_key: str | None = None) -> dict:
    """Save the owner's HTTPS callback URL on the cloud merchant and send
    AIPAY's signed self-test (`POST /v1/merchants/me/notifications/test`).

    The response never carries the API key, the webhook secret or the raw
    provider error body. `store_secret` receives the one-time secret so the
    caller can write it to the write-only slot; it is never placed in the
    returned document."""
    now = time.time() if now is None else float(now)
    block, err = _block_from(settings)
    if err:
        return {"ok": False, "reason": "settings_invalid", "callback": None,
                "secret_saved": False}
    recv = block["receiving"]
    if not (block.get("enabled") and recv.get("enabled") and recv.get("cloud_orders")):
        return {"ok": False, "reason": "cloud_orders_off", "callback": None,
                "secret_saved": False}
    url = _clean_https_url(str(recv.get("webhook_url") or ""))
    if not url:
        return {"ok": False, "reason": "webhook_url_missing", "callback": None,
                "secret_saved": False}
    key = str(cloud_key if cloud_key is not None else _slot_secret(CLOUD_KEY_SLOT))
    if not key:
        return {"ok": False, "reason": "cloud_key_missing", "callback": None,
                "secret_saved": False}
    secret_saved = False
    try:
        doc = _cloud_call("PATCH", "/v1/merchants/me", key,
                          {"webhookUrl": url}, transport=transport,
                          settings=settings)
    except CloudError as e:
        return {"ok": False, "reason": e.code, "callback": None,
                "secret_saved": False}
    secret = doc.get("webhookSecret") or doc.get("webhook_secret")
    if not isinstance(secret, str) or not secret:
        m = doc.get("merchant") if isinstance(doc.get("merchant"), dict) else {}
        secret = m.get("webhookSecret") if isinstance(m, dict) else None
    if (not isinstance(secret, str) or not secret) and not _slot_secret(WEBHOOK_SECRET_SLOT):
        # AIPAY only shows a newly generated secret once; rotating is the one
        # way to obtain it when the merchant already had a callback URL but
        # this install has never stored the secret.
        try:
            rot = _cloud_call("PATCH", "/v1/merchants/me", key,
                              {"rotateWebhookSecret": True}, transport=transport,
                              settings=settings)
            secret = rot.get("webhookSecret") or rot.get("webhook_secret")
        except CloudError:
            secret = None
    if isinstance(secret, str) and secret:
        if store_secret is not None:
            try:
                store_secret(secret)
                secret_saved = True
            except Exception:  # noqa: BLE001
                return {"ok": False, "reason": "webhook_secret_store_failed",
                        "callback": None, "secret_saved": False}
    cb = {"ok": False, "status": None, "error": "", "duration_ms": None}
    try:
        test = _cloud_call("POST", "/v1/merchants/me/notifications/test", key,
                           {"channel": "webhook"}, transport=transport,
                           settings=settings)
        st = _int_field(test.get("status"))
        dur = _int_field(test.get("durationMs"))
        if dur is None:
            dur = _int_field(test.get("duration_ms"))
        cb = {"ok": test.get("ok") is True,
              "status": st if st is not None and st >= 0 else None,
              "error": "" if test.get("ok") is True else (
                  _clean_cloud_test_error(test.get("error")) or "callback_rejected"),
              "duration_ms": dur if dur is not None and dur >= 0 else None}
    except CloudError as e:
        cb = {"ok": False, "status": e.status or None, "error": e.code,
              "duration_ms": None}
    result = {"ok": cb["ok"], "reason": "" if cb["ok"] else cb["error"],
              "callback": cb, "secret_saved": secret_saved}
    sd = state_dir or pp.state_dir(REPO)
    try:
        st_doc, st_err = load_state(sd)
        if not st_err:
            st_doc["webhook"] = {"ok": cb["ok"], "status": cb["status"],
                                 "reason": cb["error"], "at": int(now)}
            if _lock_acquire(sd, now):
                try:
                    save_state(st_doc, sd)
                finally:
                    _lock_release(sd)
    except OSError:
        pass
    return result


def receive_webhook(raw_body: bytes, headers: dict, *, secret: str | None = None,
                    state_dir: str | Path | None = None,
                    now: float | None = None) -> tuple[int, dict]:
    """Verify one AIPAY signed webhook over the RAW body.

    Status codes: 200 accepted (test or stored/deduplicated receipt), 400 bad
    body/event, 401 bad signature/timestamp, 413 too large, 503 secret not
    configured or durable receipt write failed (so AIPAY retries)."""
    now = time.time() if now is None else float(now)
    h = {str(k).lower(): str(v) for k, v in (headers or {}).items()}
    raw = raw_body if isinstance(raw_body, (bytes, bytearray)) else b""
    if len(raw) == 0 or len(raw) > WEBHOOK_BODY_MAX:
        return (413 if len(raw) > WEBHOOK_BODY_MAX else 400,
                {"ok": False, "error": "body_size"})
    sec = str(secret if secret is not None else _slot_secret(WEBHOOK_SECRET_SLOT))
    if not sec:
        return 503, {"ok": False, "error": "webhook_secret_missing"}
    ts = h.get("x-aipay-timestamp", "").strip()
    sig = h.get("x-aipay-signature", "").strip()
    if not ts.isdigit():
        return 401, {"ok": False, "error": "bad_timestamp"}
    if abs(now - int(ts)) > WEBHOOK_MAX_AGE_SEC:
        return 401, {"ok": False, "error": "stale_timestamp"}
    expected = "sha256=" + hmac.new(sec.encode("utf-8"),
                                    f"{ts}.".encode("utf-8") + bytes(raw),
                                    hashlib.sha256).hexdigest()
    if not sig or not hmac.compare_digest(expected, sig):
        return 401, {"ok": False, "error": "bad_signature"}
    try:
        doc = json.loads(bytes(raw).decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return 400, {"ok": False, "error": "bad_json"}
    if not isinstance(doc, dict):
        return 400, {"ok": False, "error": "bad_json"}
    event = h.get("x-aipay-event") or doc.get("event") or ""
    if event not in WEBHOOK_EVENTS:
        return 400, {"ok": False, "error": "unknown_event"}
    if event == "webhook.test" or doc.get("test") is True:
        return 200, {"ok": True, "test": True}
    delivery = h.get("x-aipay-delivery", "")[:96]
    sd = state_dir or pp.state_dir(REPO)
    if not _lock_acquire(sd, now):
        return 503, {"ok": False, "error": "busy"}
    try:
        wpath = Path(sd) / "aipay_webhook.json"
        docst: dict = {"deliveries": {}, "receipts": []}
        try:
            old = json.loads(wpath.read_text(encoding="utf-8"))
            if isinstance(old, dict) and isinstance(old.get("deliveries"), dict) \
                    and isinstance(old.get("receipts"), list):
                docst = old
        except (OSError, ValueError):
            pass
        if delivery and delivery in docst["deliveries"]:
            return 200, {"ok": True, "duplicate": True}
        order = doc.get("order") if isinstance(doc.get("order"), dict) else {}
        payout = doc.get("payout") if isinstance(doc.get("payout"), dict) else {}
        row = {
            "event": event,
            "reference": str(order.get("reference") or payout.get("reference") or "")[:96],
            "status": str(order.get("status") or payout.get("status") or "")[:24],
            "confirmed_source": str(order.get("confirmedSource") or "")[:32],
            "tx_hash": str(order.get("txHash") or payout.get("txHash") or "")[:128],
            "delivery": delivery,
            "at": int(now),
        }
        if delivery:
            docst["deliveries"][delivery] = int(now)
        docst["receipts"].append(row)
        docst["receipts"] = docst["receipts"][-50:]
        if len(docst["deliveries"]) > 200:
            keep = sorted(docst["deliveries"].items(), key=lambda kv: kv[1], reverse=True)[:100]
            docst["deliveries"] = dict(keep)
        wpath.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(wpath, (json.dumps(docst, ensure_ascii=False, sort_keys=True) + "\n").encode("utf-8"))
    except OSError:
        return 500, {"ok": False, "error": "state_write_failed"}
    finally:
        _lock_release(sd)
    return 200, {"ok": True}


# --------------------------------------------------------------- helpers ----
def _hold(state: dict, reason: str, now: float) -> bool:
    reason = _safe_reason(reason, "held")
    if state.get("hold") == reason:
        return False
    state["hold"] = reason
    state["last_notice"] = {"action": "held", "reason": reason, "at": int(now)}
    return True


def _release_attempt(state: dict, now: float, *, receipt_status: str,
                     reason: str = "", release_caps: bool = True) -> None:
    attempt = state.get("attempt")
    if not isinstance(attempt, dict):
        state["attempt"] = None
        return
    if release_caps and attempt.get("caps_reserved") is True:
        tier = attempt.get("tier_cents")
        if isinstance(tier, int) and not isinstance(tier, bool):
            _cap_release(state, now, tier)
    row = {
        "order_no": attempt.get("order_no") if isinstance(attempt.get("order_no"), str) else "",
        "status": receipt_status[:24],
        "reason": _safe_reason(reason, "") if reason else "",
        "tier_cents": attempt.get("tier_cents") if isinstance(attempt.get("tier_cents"), int) else None,
        "credits": attempt.get("credits_to_mint") if isinstance(attempt.get("credits_to_mint"), int) else None,
        "tx_hash": attempt.get("tx_hash") if isinstance(attempt.get("tx_hash"), str) else "",
        "at": int(now),
    }
    hist = state.setdefault("history", [])
    hist.append(row)
    del hist[:-HISTORY_KEEP]
    state["attempt"] = None


def _order_status_plain(fields: dict) -> str:
    s = str(fields.get("provider_status") or "").lower()
    return s if s in ("pending", "paid", "credited", "expired", "cancelled", "canceled", "failed", "refunded") else ""


def _pay_idem(order_no: str) -> str:
    return "aidog-th-" + hashlib.sha256(order_no.encode("utf-8")).hexdigest()[:32]


def _close_expired_if_needed(state: dict, attempt: dict, client, now: float,
                              state_dir: str | Path | None = None) -> tuple[bool, str]:
    """Check an expired order. Returns (closed, reason_code). Closes only when
    provider evidence says it was never paid."""
    if not attempt.get("order_no"):
        created = float(attempt.get("created_at") or now)
        if now - created > CREATE_WAIT_SEC:
            _hold(state, "create_unresolved", now)
            return False, "held"
        return False, ""
    exp = attempt.get("expires_at")
    if not (_num(exp) and now > float(exp)):
        return False, ""
    if attempt.get("tx_hash"):
        return False, ""
    try:
        doc = client.get_order(str(attempt["order_no"]))
        fields = _parse_order_fields(doc, require_checkout=False)
        st_word = _order_status_plain(fields) or str((doc or {}).get("status") or "").lower()
        credited = fields.get("credited", False)
        if credited or st_word in ("paid", "credited"):
            _hold(state, "provider_paid_without_tx", now)
            save_state(state, state_dir)
            return False, "provider_paid_without_tx"
        if st_word in ("expired", "cancelled", "canceled", "failed", "refunded"):
            _release_attempt(state, now, receipt_status="expired", reason=st_word)
            save_state(state, state_dir)
            return True, "expired"
        if st_word == "pending":
            try:
                client.cancel_order(str(attempt["order_no"]))
            except ThError as e:
                _hold(state, "cancel_" + e.code.lower().replace("-", "_")[:32], now)
                save_state(state, state_dir)
                return False, "held"
            _release_attempt(state, now, receipt_status="cancelled", reason="expired")
            save_state(state, state_dir)
            return True, "cancelled"
    except ThError as e:
        if e.status == 404:
            _release_attempt(state, now, receipt_status="expired", reason="not_found")
            save_state(state, state_dir)
            return True, "expired"
        # Network/429: keep the attempt; next tick checks again.
        attempt["last_error"] = e.code
        save_state(state, state_dir)
        return False, "waiting"
    # Unknown provider status: hold rather than open another order.
    _hold(state, "provider_state_unknown", now)
    save_state(state, state_dir)
    return False, "held"


def _create_attempt(state: dict, block: dict, balance: int, now: float) -> str:
    """Reserve caps and persist an attempt before the provider call."""
    auto = block["auto_topup"]
    tier = int(auto["tier_cents"])
    _cap_reserve(state, now, tier)
    state["attempt"] = {
        "status": "preparing",
        "order_key": "aidog-" + secrets.token_hex(12),
        "tier_cents": tier,
        "balance_before": int(balance),
        "created_at": now,
        "caps_reserved": True,
        "order_no": "",
        "checkout_url": "",
        "credits_to_mint": None,
        "expires_at": None,
        "quote": None,
        "policy_fp": "",
        "tx_hash": "",
        "chain_key": "",
        "paid_at": None,
        "credited_at": None,
        "provider_status": "",
        "credited": False,
        "last_error": "",
    }
    return "preparing"


def _return_action(state: dict, action: str, reason: str, now: float,
                   state_dir, *, save: bool = True) -> dict:
    changed = _notice(state, action, reason, now)
    if save and (changed or state.get("attempt") is not None):
        try:
            save_state(state, state_dir)
        except OSError:
            return {"ok": False, "action": "error", "reason": "state_write_failed"}
    return {"ok": not reason.startswith("error"), "action": action,
            "reason": _safe_reason(reason, "") if reason else ""}


# ------------------------------------------------------------------ tick ----
def _wallet_policy_guard(auto: dict, now: float) -> tuple[str, dict]:
    """P4 owner policy above AIPAY's signed limits (only when enabled).

    Returns (state, info): state is "off" (policy engine disabled — legacy
    behavior unchanged), "allow" (preauthorized within caps), "approval"
    (waiting for owner / needs approval), or "deny".
    """
    try:
        from . import walletpolicy
        pol = walletpolicy.load_policy()
    except Exception:  # noqa: BLE001 — fail closed only when enabled unknown
        return "off", {}
    if not pol.get("enabled"):
        return "off", {}
    tier = int(auto.get("tier_cents") or 0)
    ev = walletpolicy.ensure_approval(
        "model_credit", amount_cents=tier, merchant="TokensHubs",
        summary=f"Model credit top-up ${tier / 100:.2f}",
        ref="aipay:model_credit", now=now)
    decision = ev.get("decision")
    if decision == "deny":
        return "deny", {"reason": str(ev.get("reason") or "policy_deny")}
    if decision == "allow":
        if ev.get("approved") and ev.get("id"):
            got, err = walletpolicy.consume_approval(
                str(ev["id"]), ev.get("digest"), now=now, actor="aipay")
            if got is None:
                return "deny", {"reason": "approval_" + (err or "invalid")}
        return "allow", {"policy": "allow", "approval_id": ev.get("id", "")}
    return "approval", {"approval_id": ev.get("id", ""),
                        "broker_id": ev.get("broker_id", ""),
                        "command": ev.get("command", ""),
                        "reason": str(ev.get("reason") or "owner_approval")}


def tick(settings: object = None, *, state_dir: str | Path | None = None,
         runtime=None, client: TokensHubsClient | None = None,
         account: dict | None = None, now: float | None = None,
         transport=None, force: bool = False) -> dict:
    """One bounded pass. Safe to call repeatedly; never raises."""
    now = time.time() if now is None else float(now)
    block, block_err = _block_from(settings)
    if block_err:
        return {"ok": False, "action": "blocked", "reason": "settings_invalid"}
    auto = block["auto_topup"]
    if not block.get("enabled") or not auto.get("enabled"):
        return {"ok": True, "action": "off", "reason": "off"}
    sd = state_dir or pp.state_dir(REPO)
    state, st_err = load_state(sd)
    if st_err:
        return {"ok": False, "action": "held", "reason": "state_unreadable"}
    if state.get("hold"):
        return {"ok": False, "action": "held", "reason": state["hold"]}
    if not _lock_acquire(sd, now):
        return {"ok": True, "action": "busy", "reason": "busy"}
    try:
        runtime = runtime if runtime is not None else AipayRuntime()
        acct = account if account is not None else tokenshubs_account()
        if not isinstance(acct, dict) or not acct.get("ok"):
            reason = str((acct or {}).get("reason") or "key_missing")
            res = _return_action(state, "blocked", reason, now, sd)
            return res
        if client is None:
            client = TokensHubsClient(str(acct.get("key") or ""), transport=transport)
        attempt = state.get("attempt") if isinstance(state.get("attempt"), dict) else None

        if attempt is None:
            info = _runtime_info(runtime)
            if not info.get("ready"):
                reason = "runtime_missing" if not info.get("installed") else "node_missing"
                return _return_action(state, "blocked", reason, now, sd)
            try:
                balance = client.balance()
            except ThError as e:
                reason = ("key_unauth" if e.status in (401, 403)
                          else "rate_limited" if e.status == 429
                          else "balance_unavailable")
                return _return_action(state, "blocked", reason, now, sd)
            low = int(auto.get("low_balance_cents") or 0) * CREDITS_PER_CENT
            if balance >= low:
                return _return_action(state, "idle", "above_low", now, sd)
            day_spent, month_spent = _cap_spent(state, now)
            tier = int(auto["tier_cents"])
            gate_state, gate = _wallet_policy_guard(auto, now)
            if gate_state == "deny":
                return _return_action(state, "blocked",
                                      "wallet_" + gate.get("reason", "denied"),
                                      now, sd)
            if gate_state == "approval":
                out = _return_action(state, "needs_owner_approval", now, sd)
                out.update({k: gate.get(k) for k in ("approval_id", "broker_id",
                                                     "command")
                            if gate.get(k)})
                return out
            if day_spent + tier > int(auto["daily_cap_cents"]):
                return _return_action(state, "blocked", "daily_cap", now, sd)
            if month_spent + tier > int(auto["monthly_cap_cents"]):
                return _return_action(state, "blocked", "monthly_cap", now, sd)
            try:
                policy_raw = _call_runtime(runtime, "aipay_policy_status", {})
                summary = summarize_policy(policy_raw)
            except AipayError as e:
                return _return_action(state, "blocked", "policy_" + e.code, now, sd)
            if summary.get("state") == "kill_switch":
                return _return_action(state, "blocked", "kill_switch", now, sd)
            _create_attempt(state, block, balance, now)
            try:
                save_state(state, sd)
            except OSError:
                return {"ok": False, "action": "error", "reason": "state_write_failed"}
            attempt = state["attempt"]

        # Always re-check expiry for an unpaid order before touching it.
        status = str(attempt.get("status") or "preparing")
        closed, why = _close_expired_if_needed(state, attempt, client, now, sd)
        if closed:
            return {"ok": True, "action": "closed", "reason": why}
        if why == "held":
            return {"ok": False, "action": "held", "reason": state.get("hold", "held")}
        if why == "waiting":
            return {"ok": True, "action": "waiting", "reason": "order_expiry_pending"}
        attempt = state.get("attempt")
        if not isinstance(attempt, dict):
            return {"ok": True, "action": "idle", "reason": "above_low"}
        status = str(attempt.get("status") or "preparing")

        if status == "preparing":
            if not attempt.get("order_no"):
                try:
                    doc = client.create_order(int(attempt["tier_cents"]),
                                              str(attempt["order_key"]))
                except ThError as e:
                    if 400 <= e.status < 500:
                        if e.status == 429 or e.code == "TH-RATE-LIMITED":
                            _release_attempt(state, now, receipt_status="rate_limited",
                                             reason="rate_limited")
                            save_state(state, sd)
                            return {"ok": True, "action": "waiting", "reason": "rate_limited"}
                        _release_attempt(state, now, receipt_status="failed",
                                         reason=e.code)
                        safe = "create_" + e.code.lower().replace("-", "_")[:32]
                        _hold(state, safe, now)
                        save_state(state, sd)
                        return {"ok": False, "action": "held", "reason": state["hold"]}
                    attempt["last_error"] = e.code
                    if now - float(attempt.get("created_at") or now) > CREATE_WAIT_SEC:
                        _hold(state, "create_unresolved", now)
                        save_state(state, sd)
                        return {"ok": False, "action": "held", "reason": "create_unresolved"}
                    save_state(state, sd)
                    return {"ok": True, "action": "retry", "reason": "order_create_unclear"}
                fields = _parse_order_fields(doc, require_checkout=True)
                if not fields.get("order_no") or not fields.get("checkout_url") \
                        or not fields.get("credits_to_mint"):
                    _hold(state, "order_invalid", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "order_invalid"}
                amount = fields.get("amount_usd_cents")
                if amount is not None and amount != int(attempt["tier_cents"]):
                    _hold(state, "order_amount_mismatch", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "order_amount_mismatch"}
                try:
                    from . import walletpolicy as _wp
                    if _wp.load_policy().get("enabled"):
                        _wp.record_spend("model_credit",
                                         int(attempt["tier_cents"]),
                                         merchant="TokensHubs",
                                         ref=str(fields["order_no"]), now=now)
                except Exception:  # noqa: BLE001 — audit trail only
                    pass
                attempt.update({
                    "status": "order_ready",
                    "order_no": fields["order_no"],
                    "checkout_url": fields["checkout_url"],
                    "credits_to_mint": fields["credits_to_mint"],
                    "expires_at": fields.get("expires_at"),
                    "provider_status": fields.get("provider_status", ""),
                })
                save_state(state, sd)
                status = "order_ready"

        if status in ("order_ready", "needs_policy", "ready"):
            # Decision: do not re-quote while a needs_policy order waits on
            # the same policy/settings fingerprint (avoids a CLI call every
            # five minutes and avoids any state change).
            if status == "needs_policy":
                try:
                    raw_pol = _call_runtime(runtime, "aipay_policy_status", {})
                    summary = summarize_policy(raw_pol)
                except AipayError:
                    return {"ok": True, "action": "waiting", "reason": "needs_policy"}
                fp = _policy_fp(summary, block, now)
                if fp == attempt.get("policy_fp"):
                    return {"ok": True, "action": "waiting", "reason": "needs_policy"}
                if summary.get("state") == "kill_switch":
                    _hold(state, "kill_switch", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "kill_switch"}
            checkout = str(attempt.get("checkout_url") or "")
            if not checkout:
                _hold(state, "order_invalid", now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": "order_invalid"}
            try:
                qraw = _call_runtime(runtime, "aipay_quote", {"intentUrl": checkout})
                q = _quote_normalize(qraw)
            except AipayError as e:
                # Quote is read-only; a transient failure should not turn into
                # a payment. Hold for an explicit owner check.
                _hold(state, "quote_" + e.code, now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": state["hold"]}
            attempt["quote"] = q
            if not q["preflight_ok"]:
                attempt["status"] = "needs_policy"
                _hold(state, "preflight_" + q["preflight_reason"], now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": state["hold"]}
            if q["policy_decision"] != "allow":
                attempt["status"] = "needs_policy"
                try:
                    raw_pol = _call_runtime(runtime, "aipay_policy_status", {})
                    attempt["policy_fp"] = _policy_fp(summarize_policy(raw_pol), block, now)
                except AipayError:
                    attempt["policy_fp"] = _policy_fp({"state": "missing"}, block, now)
                save_state(state, sd)
                return {"ok": True, "action": "needs_policy",
                        "reason": q["policy_reason"], "order_no": attempt.get("order_no", "")}
            attempt["status"] = "ready"
            save_state(state, sd)
            status = "ready"

        if status == "ready":
            order_no = str(attempt.get("order_no") or "")
            if not order_no:
                _hold(state, "order_invalid", now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": "order_invalid"}
            checkout = str(attempt.get("checkout_url") or "")
            try:
                pay_doc = _call_runtime(runtime, "aipay_pay", {
                    "intentUrl": checkout,
                    "idempotencyKey": _pay_idem(order_no),
                })
            except AipayError as e:
                _hold(state, "pay_" + e.code, now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": state["hold"]}
            if not isinstance(pay_doc, dict):
                _hold(state, "pay_bad_output", now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": "pay_bad_output"}
            tx = pay_doc.get("txHash")
            chain = pay_doc.get("chainKey")
            if not isinstance(tx, str) or not tx or len(tx) > 160 \
                    or not re.match(r"^[A-Za-z0-9:_-]+$", tx):
                _hold(state, "pay_no_tx", now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": "pay_no_tx"}
            attempt.update({
                "status": "awaiting_provider",
                "tx_hash": tx,
                "chain_key": chain if isinstance(chain, str) else "",
                "paid_at": now,
            })
            save_state(state, sd)
            status = "awaiting_provider"

        if status == "awaiting_provider":
            if not attempt.get("tx_hash"):
                _hold(state, "state_missing_tx", now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": "state_missing_tx"}
            order_no = str(attempt.get("order_no") or "")
            try:
                client.verify_order(order_no)
            except ThError as e:
                attempt["last_error"] = e.code
                if e.status in (401, 403):
                    _hold(state, "provider_key_rejected", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "provider_key_rejected"}
            try:
                doc = client.get_order(order_no)
            except ThError as e:
                attempt["last_error"] = e.code
                if e.status == 404:
                    _hold(state, "provider_order_missing", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "provider_order_missing"}
                if now - float(attempt.get("paid_at") or now) > PROVIDER_WAIT_SEC:
                    _hold(state, "provider_timeout", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "provider_timeout"}
                save_state(state, sd)
                return {"ok": True, "action": "waiting", "reason": "provider_unreadable"}
            fields = _parse_order_fields(doc, require_checkout=False)
            st_word = _order_status_plain(fields) or str((doc or {}).get("status") or "").lower()
            attempt["provider_status"] = st_word[:24]
            credited = fields.get("credited") is True
            if credited:
                attempt.update({"status": "awaiting_balance", "credited": True,
                                "credited_at": now})
                save_state(state, sd)
                status = "awaiting_balance"
            elif st_word in ("expired", "cancelled", "canceled", "failed", "refunded"):
                _hold(state, "provider_state_" + st_word[:24], now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": state["hold"]}
            elif now - float(attempt.get("paid_at") or now) > PROVIDER_WAIT_SEC:
                _hold(state, "credits_timeout", now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": "credits_timeout"}
            else:
                save_state(state, sd)
                return {"ok": True, "action": "waiting", "reason": "awaiting_provider"}

        if status == "awaiting_balance":
            try:
                balance = client.balance()
            except ThError as e:
                attempt["last_error"] = e.code
                if e.status in (401, 403):
                    _hold(state, "provider_key_rejected", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "provider_key_rejected"}
                if now - float(attempt.get("credited_at") or now) > BALANCE_WAIT_SEC:
                    _hold(state, "balance_timeout", now)
                    save_state(state, sd)
                    return {"ok": False, "action": "held", "reason": "balance_timeout"}
                save_state(state, sd)
                return {"ok": True, "action": "waiting", "reason": "balance_unreadable"}
            before = attempt.get("balance_before")
            if isinstance(before, int) and balance > before:
                order_no = attempt.get("order_no", "")
                _release_attempt(state, now, receipt_status="done",
                                 release_caps=False)
                _notice(state, "done", "credited", now)
                save_state(state, sd)
                return {"ok": True, "action": "done", "reason": "credited",
                        "order_no": order_no,
                        "balance_credits": balance}
            if now - float(attempt.get("credited_at") or now) > BALANCE_WAIT_SEC:
                _hold(state, "balance_timeout", now)
                save_state(state, sd)
                return {"ok": False, "action": "held", "reason": "balance_timeout"}
            save_state(state, sd)
            return {"ok": True, "action": "waiting", "reason": "awaiting_balance"}

        _hold(state, "state_unexpected", now)
        save_state(state, sd)
        return {"ok": False, "action": "held", "reason": "state_unexpected"}
    except OSError:
        return {"ok": False, "action": "error", "reason": "state_write_failed"}
    except Exception:  # noqa: BLE001 -- the loop never crashes the service
        return {"ok": False, "action": "error", "reason": "internal_error"}
    finally:
        _lock_release(sd)


def run_topup(settings: object = None, *, state_dir: str | Path | None = None,
              runtime=None, client=None, account: dict | None = None,
              now: float | None = None, transport=None) -> dict:
    """Owner-clicked one-shot: same policy, caps and safety as the loop; only
    runs an immediate tick (never bypasses threshold, signed capability or caps)."""
    return tick(settings, state_dir=state_dir, runtime=runtime, client=client,
                account=account, now=now, transport=transport, force=True)


# --------------------------------------------------------------- receiving ---
def apply_receiving(settings: object = None, *, runtime=None) -> dict:
    block, err = _block_from(settings)
    if err:
        return {"ok": False, "reason": "settings_invalid"}
    recv = block["receiving"]
    if not (block.get("enabled") and recv.get("enabled")):
        return {"ok": False, "reason": "receiving_off"}
    if not recv.get("shop_name") or not recv.get("recipient_address") or not recv.get("chain"):
        return {"ok": False, "reason": "receiving_incomplete"}
    if recv.get("cloud_orders") and not (os.environ.get(CLOUD_KEY_SLOT)
                                         or envslots.slot_value(CLOUD_KEY_SLOT)):
        return {"ok": False, "reason": "cloud_key_missing"}
    runtime = runtime if runtime is not None else AipayRuntime()
    try:
        doc = _call_runtime(runtime, "aipay_merchant_profile_set", {
            "recipientAddress": recv["recipient_address"],
            "shopName": recv["shop_name"],
        })
    except AipayError as e:
        return {"ok": False, "reason": e.code}
    return {"ok": True, "profile": _merchant_profile(doc) or {
        "shop_name": recv["shop_name"],
        "recipient_address": recv["recipient_address"],
    }}


# ----------------------------------------------------------------- admin -----
def cancel_attempt(*, state_dir: str | Path | None = None, runtime=None,
                   client=None, account: dict | None = None,
                   now: float | None = None, transport=None) -> dict:
    now = time.time() if now is None else float(now)
    sd = state_dir or pp.state_dir(REPO)
    state, err = load_state(sd)
    if err:
        return {"ok": False, "reason": "state_unreadable"}
    attempt = state.get("attempt")
    if not isinstance(attempt, dict):
        return {"ok": False, "reason": "no_attempt"}
    if attempt.get("tx_hash") or str(attempt.get("status")) in ("awaiting_provider", "awaiting_balance"):
        return {"ok": False, "reason": "payment_maybe_sent"}
    order_no = attempt.get("order_no")
    if not isinstance(order_no, str) or not order_no:
        return {"ok": False, "reason": "create_unresolved"}
    if not _lock_acquire(sd, now):
        return {"ok": False, "reason": "busy"}
    try:
        acct = account if account is not None else tokenshubs_account()
        if not isinstance(acct, dict) or not acct.get("ok"):
            return {"ok": False, "reason": "account_unavailable"}
        cl = client if client is not None else TokensHubsClient(str(acct.get("key") or ""),
                                                                 transport=transport)
        try:
            cl.cancel_order(order_no)
        except ThError as e:
            if e.code == "TH-ORDER-NOT-FOUND" or e.status == 404:
                _release_attempt(state, now, receipt_status="cancelled", reason="not_found")
                save_state(state, sd)
                return {"ok": True, "reason": "cancelled"}
            return {"ok": False, "reason": "cancel_" + e.code.lower().replace("-", "_")[:32]}
        _release_attempt(state, now, receipt_status="cancelled", reason="owner")
        save_state(state, sd)
        return {"ok": True, "reason": "cancelled"}
    finally:
        _lock_release(sd)


def clear_hold(*, state_dir: str | Path | None = None, confirm: object = None,
               now: float | None = None) -> dict:
    if confirm != "checked":
        return {"ok": False, "reason": "confirm_required"}
    sd = state_dir or pp.state_dir(REPO)
    state, err = load_state(sd)
    if err:
        return {"ok": False, "reason": "state_unreadable"}
    if not state.get("hold"):
        return {"ok": False, "reason": "no_hold"}
    state["hold"] = ""
    state["last_notice"] = {"action": "resumed", "reason": "owner_checked",
                            "at": int(now if now is not None else time.time())}
    try:
        save_state(state, sd)
    except OSError:
        return {"ok": False, "reason": "state_write_failed"}
    return {"ok": True, "reason": "resumed"}


# ------------------------------------------------------- human CLI helpers ---
def _human_env(home: Path, extra_env: dict) -> dict:
    env = {k: os.environ[k] for k in HOME_ENV_KEYS if k in os.environ}
    for forbidden in ("AIPAY_AGENT_APPROVAL_PASSPHRASE", "AIPAY_AGENT_PASSPHRASE",
                      "AIPAY_AGENT_MNEMONIC", "AIPAY_AGENT_MNEMONIC_FILE",
                      "AIPAY_AGENT_SUBWALLET_PASSPHRASE"):
        env.pop(forbidden, None)
    env["AIPAY_AGENT_HOME"] = str(home)
    env.update(extra_env)
    return env


def _human_runtime_invoke(rest: list[str], *, passphrase_env: str,
                          prompt: str, home: Path) -> int:
    if any(a == "--passphrase" or a.startswith("--passphrase=") for a in rest):
        print("refused: do not pass a passphrase on the command line; this helper prompts for it.",
              file=sys.stderr)
        return 2
    cli_path = runtime_cli_path(home)
    node = shutil.which("node")
    if not cli_path or not node:
        print("AIPAY runtime or Node was not found; install the official runtime first.", file=sys.stderr)
        return 2
    try:
        pw = getpass.getpass(prompt)
    except (EOFError, KeyboardInterrupt):
        print("\ncancelled", file=sys.stderr)
        return 130
    if not pw:
        print("empty passphrase refused", file=sys.stderr)
        return 2
    env = _human_env(home, {passphrase_env: pw})
    proc = subprocess.run([node, str(cli_path)] + rest, env=env, text=True)
    return int(proc.returncode)


# ------------------------------------------------------------------- CLI -----
def _cli(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    home = aipay_home()
    if args and args[0] == "grant":
        rest = args[1:]
        return _human_runtime_invoke(
            ["capabilities", "grant"] + rest, passphrase_env="AIPAY_AGENT_APPROVAL_PASSPHRASE",
            prompt="AIPAY approval-key passphrase (hidden, never stored): ", home=home)
    if args and args[0] == "approval-keygen":
        rest = args[1:]
        return _human_runtime_invoke(
            ["approval", "keygen"] + rest,
            passphrase_env="AIPAY_AGENT_APPROVAL_PASSPHRASE",
            prompt="New approval-key passphrase (hidden, never stored): ", home=home)
    if args and args[0] == "import-subwallet":
        rest = args[1:]
        if "--package" not in rest:
            print("usage: python3 -m mycore.aipay import-subwallet --package <file.json>", file=sys.stderr)
            return 2
        return _human_runtime_invoke(
            ["subwallet", "import"] + rest,
            passphrase_env="AIPAY_AGENT_SUBWALLET_PASSPHRASE",
            prompt="Sub-wallet package passphrase (hidden, never stored): ", home=home)
    ap = argparse.ArgumentParser(prog="python3 -m mycore.aipay", add_help=True)
    sub = ap.add_subparsers(dest="cmd")
    sub.add_parser("status", help="read-only wallet, balance and policy status")
    sub.add_parser("tick", help="run one auto-top-up pass now")
    p_cancel = sub.add_parser("cancel", help="cancel a provably unpaid order")
    p_cancel.add_argument("--yes", action="store_true")
    p_resume = sub.add_parser("resume", help="clear a safety hold after checking")
    p_resume.add_argument("--confirm", default="", help='must be "checked"')
    ns = ap.parse_args(args)
    if ns.cmd == "status":
        doc = collect_status()
        w = doc.get("wallet", {})
        ts = doc.get("tokenshubs", {})
        auto = doc.get("auto", {})
        print("aipay: wallet=" + ("ready" if w.get("ready") else "not ready")
              + " policy=" + str((w.get("policy") or {}).get("state", "?")))
        print("tokenshubs: " + str(ts.get("state", "?"))
              + (f" balance_usd={ts.get('balance_usd')}" if ts.get("balance_usd") is not None else ""))
        print("auto: " + str(auto.get("state", "?"))
              + (f" hold={auto.get('hold')}" if auto.get("hold") else ""))
        return 0
    if ns.cmd == "tick":
        res = tick()
        print(json.dumps({"action": res.get("action"), "reason": res.get("reason")},
                         ensure_ascii=False))
        return 0 if res.get("ok") else 1
    if ns.cmd == "cancel":
        if not ns.yes:
            print("add --yes to cancel the unpaid order", file=sys.stderr)
            return 2
        res = cancel_attempt()
        print(json.dumps({"ok": res.get("ok"), "reason": res.get("reason")}))
        return 0 if res.get("ok") else 1
    if ns.cmd == "resume":
        res = clear_hold(confirm=ns.confirm)
        print(json.dumps({"ok": res.get("ok"), "reason": res.get("reason")}))
        return 0 if res.get("ok") else 1
    ap.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(_cli())
