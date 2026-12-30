"""Local im-CryptoKey (CKX-K) authority for AiDog high-risk approvals.

Stores only public keys, challenges, hashes and an audit tail in
state/auth/ckxk.json (mode 0600). The RP Ed25519 seed lives in secrets.env
via callbacks (never in state or logs). No private user key ever leaves the
phone; every enrollment/login is verified against our own stored bytes.
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets as _secrets
import time
from pathlib import Path

from mycore import ckxk


class AuthorityError(ValueError):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def parse_response(raw) -> dict:
    """Accept a scanned/uploaded response as JSON text or dict."""
    if isinstance(raw, dict):
        doc = raw
    else:
        text = str(raw or "").strip()
        if text.startswith("ckxk://"):
            text = text[len("ckxk://"):]
        try:
            doc = json.loads(text)
        except Exception:
            raise AuthorityError("CKXK_INVALID_CHALLENGE") from None
    if not isinstance(doc, dict):
        raise AuthorityError("CKXK_INVALID_CHALLENGE")
    return doc


class Authority:
    def __init__(self, *, seed_read, seed_write, state_dir=None,
                 origin: str = ckxk.DEFAULT_ORIGIN, label: str = ckxk.DEFAULT_LABEL,
                 now=None):
        self._seed_read = seed_read
        self._seed_write = seed_write
        self._state_dir = state_dir
        self.origin = origin
        self.rp_id = ckxk.assert_origin(origin)[0]
        self.label = label
        self._now = now or time.time

    # ------------------------------------------------------------ storage --
    def _path(self) -> Path:
        if self._state_dir is not None:
            base = Path(self._state_dir)
        else:
            from lib import profile_paths as pp
            base = pp.state_dir(Path(__file__).resolve().parent.parent)
        return base / "auth" / "ckxk.json"

    def _load(self) -> dict:
        try:
            doc = json.loads(self._path().read_text(encoding="utf-8"))
        except (OSError, ValueError):
            doc = {}
        if not isinstance(doc, dict):
            doc = {}
        doc.setdefault("epoch", 1)
        doc.setdefault("credentials", [])
        doc.setdefault("challenges", {})
        doc.setdefault("recovery", [])
        doc.setdefault("audit", [])
        return doc

    def _save(self, doc: dict) -> None:
        path = self._path()
        path.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
        payload = json.dumps(doc, ensure_ascii=False, separators=(",", ":"))
        tmp = path.with_suffix(".tmp")
        fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload.encode("utf-8"))
        finally:
            os.close(fd)
        try:
            os.chmod(tmp, 0o600)
        except OSError:
            pass
        os.replace(tmp, path)

    def _audit(self, doc: dict, event: str, result: str, **fields) -> None:
        row = {"at": round(self._now(), 3), "event": event, "result": result}
        for k, v in fields.items():
            if v is not None and k in ("credential_id", "digest_prefix",
                                        "approval_id", "reason"):
                row[k] = str(v)[:80]
        doc["audit"] = (doc["audit"] + [row])[-200:]

    # ------------------------------------------------------------- RP key --
    def _seed(self) -> bytes:
        raw = (self._seed_read() or "").strip()
        if raw:
            seed = ckxk.unb64u(raw)
            if len(seed) != 32:
                raise AuthorityError("CKXK_BAD_KEY")
            return seed
        seed = _secrets.token_bytes(32)
        try:
            self._seed_write(ckxk.b64u(seed))
        except Exception as exc:  # noqa: BLE001
            raise AuthorityError(f"CKXK_KEY_STORE_{type(exc).__name__.upper()}") from None
        return seed

    def discovery(self) -> dict:
        seed = self._seed()
        pub = ckxk.public_key(seed)
        fp = ckxk.fingerprint(pub)
        return {"rpId": self.rp_id, "origin": self.origin, "pub": ckxk.b64u(pub),
                "kid": fp.replace("-", ""), "alg": "ed25519",
                "algs": list(ckxk.ALGS), "label": self.label,
                "fingerprint": fp}

    def pair_payload(self) -> dict:
        disc = self.discovery()
        doc = {"ckxk": "pair", "v": ckxk.PROTO_VER, "rpId": disc["rpId"],
               "origin": disc["origin"], "pub": disc["pub"], "label": self.label}
        return {**disc, "payload": doc, "payload_text": json.dumps(
            doc, ensure_ascii=False, separators=(",", ":"))}

    # ------------------------------------------------------------ helpers --
    @staticmethod
    def _active(doc: dict, cred_id: str | None = None):
        for row in doc.get("credentials", []):
            if row.get("status") != "active":
                continue
            if cred_id is None or row.get("credId") == cred_id:
                return row
        return None

    def _challenge_live(self, doc: dict, sid: str, now: float):
        ch = doc.get("challenges", {}).get(sid)
        if not isinstance(ch, dict):
            return None
        if float(ch.get("expires_at") or 0) <= now:
            doc["challenges"].pop(sid, None)
            return None
        if ch.get("epoch") != doc.get("epoch"):
            doc["challenges"].pop(sid, None)
            return None
        return ch

    # ---------------------------------------------------------- enrollment --
    def enroll_challenge(self, *, replaces: str | None = None,
                         ttl_sec: int = 600) -> dict:
        if isinstance(ttl_sec, bool) or not isinstance(ttl_sec, int) or not (30 <= ttl_sec <= 600):
            ttl_sec = 600
        doc = self._load()
        now = float(self._now())
        seed = self._seed()
        replaces_id = None
        generation = 1
        if replaces:
            old = self._active(doc, str(replaces))
            if old is None:
                raise AuthorityError("CKXK_INVALID_CHALLENGE")
            replaces_id = old["credId"]
            generation = int(old.get("generation") or 1) + 1
        sid = _secrets.token_bytes(32)
        nonce = _secrets.token_bytes(32)
        env_sig = ckxk.sign_envelope(seed, {
            "kind": ckxk.KIND_ENROLL, "origin": self.origin,
            "challenge": nonce, "sid": sid})
        sid_s = ckxk.b64u(sid)
        doc["challenges"][sid_s] = {
            "kind": "enroll", "nonce": ckxk.b64u(nonce), "generation": generation,
            "replaces": replaces_id, "created_at": now, "expires_at": now + ttl_sec,
            "epoch": doc.get("epoch", 1),
        }
        self._save(doc)
        payload = {"ckxk": "enroll", "v": ckxk.PROTO_VER, "rpId": self.rp_id,
                   "origin": self.origin, "sid": sid_s, "nonce": ckxk.b64u(nonce),
                   "envSig": ckxk.b64u(env_sig), "algs": list(ckxk.ALGS),
                   "generation": generation}
        return {"ok": True, "payload": payload,
                "payload_text": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                "sid": sid_s, "generation": generation,
                "fingerprint": ckxk.fingerprint(ckxk.public_key(seed)),
                "expires_in": ttl_sec}

    def enroll_complete(self, raw) -> dict:
        resp = parse_response(raw)
        doc = self._load()
        now = float(self._now())
        if resp.get("ckxk") != "enroll-resp" or resp.get("v") != ckxk.PROTO_VER \
                or resp.get("kind") != ckxk.KIND_ENROLL:
            self._audit(doc, "enroll", "fail", reason="shape")
            self._save(doc)
            raise AuthorityError("CKXK_ASSERTION_INVALID")
        alg = resp.get("alg", "ed25519")
        if alg != "ed25519":
            raise AuthorityError("CKXK_UNSUPPORTED_ALG")
        sid = str(resp.get("sid") or "")
        ch = self._challenge_live(doc, sid, now)
        if not ch or ch.get("kind") != "enroll":
            self._audit(doc, "enroll", "fail", reason="challenge")
            self._save(doc)
            raise AuthorityError("CKXK_INVALID_CHALLENGE")
        # Challenge is one-shot on any attempt.
        doc["challenges"].pop(sid, None)
        try:
            pub = ckxk.unb64u(str(resp.get("pub") or ""))
            cred_id = ckxk.unb64u(str(resp.get("credId") or ""))
            sig = ckxk.unb64u(str(resp.get("sig") or ""))
            nonce = ckxk.unb64u(ch["nonce"])
            ok = (len(pub) == 32 and len(cred_id) == 16 and len(sig) == 64
                  and ckxk.verify_enrollment(public_key_raw=pub, cred_id=cred_id,
                        rp_id=self.rp_id, origin=self.origin, nonce=nonce,
                        generation=int(ch.get("generation") or 1), signature=sig))
        except (ckxk.CkxkError, AuthorityError):
            ok = False
        if not ok:
            self._audit(doc, "enroll", "fail", reason="sig")
            self._save(doc)
            raise AuthorityError("CKXK_ASSERTION_INVALID")
        cred_id_b64 = ckxk.b64u(cred_id)
        if len([r for r in doc["credentials"] if r.get("status") == "active"]) >= 10:
            self._save(doc)
            raise AuthorityError("CKXK_TOO_MANY_CREDS")
        for row in doc["credentials"]:
            if row.get("credId") == cred_id_b64 and row.get("status") == "active" \
                    and row.get("pub") != ckxk.b64u(pub):
                self._audit(doc, "enroll", "fail", reason="conflict")
                self._save(doc)
                raise AuthorityError("CKXK_ASSERTION_INVALID")
        replaced = None
        if ch.get("replaces"):
            old = self._active(doc, ch["replaces"])
            if old:
                old["status"] = "revoked"
                old["revoked_at"] = now
                old["revoke_reason"] = "replaced"
                replaced = old["credId"]
                doc["epoch"] = int(doc.get("epoch") or 1) + 1
        fp = ckxk.fingerprint(pub)
        row = {"credId": cred_id_b64, "pub": ckxk.b64u(pub),
               "generation": int(ch.get("generation") or 1), "status": "active",
               "fingerprint": fp, "created_at": now, "last_used_at": None,
               "auth_seq": 0}
        doc["credentials"].append(row)
        recovery_codes = None
        if not doc.get("recovery"):
            recovery_codes = self._new_recovery(doc)
        self._audit(doc, "enroll", "ok", credential_id=cred_id_b64)
        self._save(doc)
        out = {"ok": True, "credential_id": cred_id_b64, "fingerprint": fp,
               "generation": row["generation"], "replaced": replaced}
        if recovery_codes:
            out["recovery_codes"] = recovery_codes
        return out

    def _new_recovery(self, doc: dict) -> list[str]:
        codes = []
        rows = []
        now = float(self._now())
        for _ in range(8):
            raw = ckxk.base32(_secrets.token_bytes(5))[:8]
            code = raw[:4] + "-" + raw[4:]
            codes.append(code)
            rows.append({"hash": hashlib.sha256(code.encode()).hexdigest(),
                         "used_at": None, "created_at": now})
        doc["recovery"] = rows
        return codes

    def rotate_recovery(self) -> dict:
        doc = self._load()
        codes = self._new_recovery(doc)
        self._audit(doc, "recovery", "ok")
        self._save(doc)
        return {"ok": True, "recovery_codes": codes}

    def use_recovery(self, code: str) -> dict:
        doc = self._load()
        h = hashlib.sha256(str(code or "").strip().upper().encode()).hexdigest()
        for row in doc.get("recovery", []):
            if row.get("hash") == h and row.get("used_at") is None:
                row["used_at"] = float(self._now())
                self._audit(doc, "recovery_use", "ok")
                self._save(doc)
                left = len([r for r in doc["recovery"] if r.get("used_at") is None])
                return {"ok": True, "remaining": left}
        self._audit(doc, "recovery_use", "fail", reason="code")
        self._save(doc)
        raise AuthorityError("CKXK_RECOVERY_INVALID")

    # ----------------------------------------------------------- approvals --
    def approval_challenge(self, tx: dict, *, approval_id: str, cred_id: str | None = None,
                           ttl_sec: int = 150) -> dict:
        canon = ckxk.canonical_tx(tx)
        if canon is None:
            raise AuthorityError("CKXK_BAD_TX")
        if isinstance(ttl_sec, bool) or not isinstance(ttl_sec, int) or not (30 <= ttl_sec <= 600):
            ttl_sec = 150
        doc = self._load()
        now = float(self._now())
        cred = self._active(doc, cred_id)
        if cred is None:
            raise AuthorityError("CKXK_KEYER_REQUIRED")
        cred_bytes = ckxk.unb64u(cred["credId"])
        sid = _secrets.token_bytes(32)
        digest = ckxk.tx_digest(canon)
        challenge = ckxk.challenge_from_tx(sid, digest)
        seed = self._seed()
        env_sig = ckxk.sign_envelope(seed, {
            "kind": ckxk.KIND_LOGIN, "origin": self.origin,
            "challenge": challenge, "sid": b""})
        sid_s = ckxk.b64u(sid)
        # Only one live challenge per approval id: drop earlier ones.
        for old_sid, old in list(doc["challenges"].items()):
            if old.get("approval_id") == approval_id and old.get("kind") == "login":
                doc["challenges"].pop(old_sid, None)
        doc["challenges"][sid_s] = {
            "kind": "login", "credId": cred["credId"],
            "generation": int(cred.get("generation") or 1),
            "challenge": ckxk.b64u(challenge),
            "tx": canon, "tx_digest": ckxk.b64u(digest),
            "tx_digest_prefix": ckxk.b64u(digest)[:8],
            "approval_id": str(approval_id)[:80],
            "created_at": now, "expires_at": now + ttl_sec,
            "epoch": doc.get("epoch", 1), "auth_seq": int(cred.get("auth_seq") or 0),
        }
        self._audit(doc, "challenge", "ok", credential_id=cred["credId"],
                    approval_id=approval_id, digest_prefix=ckxk.b64u(digest)[:8])
        self._save(doc)
        payload = {"ckxk": "login", "v": ckxk.PROTO_VER, "rpId": self.rp_id,
                   "origin": self.origin, "sid": sid_s,
                   "challenge": ckxk.b64u(challenge), "envSig": ckxk.b64u(env_sig),
                   "algs": list(ckxk.ALGS)}
        return {"ok": True, "payload": payload,
                "payload_text": json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
                "sid": sid_s, "challenge": ckxk.b64u(challenge),
                "credential_id": cred["credId"], "fingerprint": cred.get("fingerprint", ""),
                "approval_id": str(approval_id)[:80],
                "digest_prefix": ckxk.b64u(digest)[:8],
                "tx": canon, "expires_in": ttl_sec,
                "expires_at": now + ttl_sec,
                "origin": self.origin, "rp_id": self.rp_id}

    def verify_approval(self, raw) -> dict:
        try:
            resp = parse_response(raw)
        except AuthorityError:
            raise
        doc = self._load()
        now = float(self._now())
        if resp.get("ckxk") != "login-resp" or resp.get("v") != ckxk.PROTO_VER \
                or resp.get("kind") != ckxk.KIND_LOGIN:
            raise AuthorityError("CKXK_ASSERTION_INVALID")
        if resp.get("alg", "ed25519") != "ed25519":
            raise AuthorityError("CKXK_UNSUPPORTED_ALG")
        sid = str(resp.get("sid") or "")
        ch = self._challenge_live(doc, sid, now)
        if not ch or ch.get("kind") != "login":
            self._audit(doc, "approval", "fail", reason="challenge",
                        approval_id=None)
            self._save(doc)
            raise AuthorityError("CKXK_INVALID_CHALLENGE")
        # One attempt per challenge: claim before verifying.
        doc["challenges"].pop(sid, None)
        approval_id = ch.get("approval_id")
        digest_prefix = ch.get("tx_digest_prefix")
        cred = self._active(doc, ch.get("credId"))
        if cred is None:
            self._audit(doc, "approval", "fail", reason="credential",
                        approval_id=approval_id, digest_prefix=digest_prefix)
            self._save(doc)
            raise AuthorityError("CKXK_ASSERTION_INVALID")
        if resp.get("tx") is not None:
            got_tx = ckxk.canonical_tx(resp.get("tx"))
            if got_tx != ch.get("tx"):
                self._audit(doc, "approval", "fail", reason="tx",
                            credential_id=cred["credId"], approval_id=approval_id,
                            digest_prefix=digest_prefix)
                self._save(doc)
                raise AuthorityError("CKXK_TX_MISMATCH")
        if str(resp.get("credId") or "") != cred["credId"]:
            self._audit(doc, "approval", "fail", reason="credId",
                        credential_id=cred["credId"], approval_id=approval_id,
                        digest_prefix=digest_prefix)
            self._save(doc)
            raise AuthorityError("CKXK_ASSERTION_INVALID")
        if int(cred.get("auth_seq") or 0) != int(ch.get("auth_seq") or 0):
            self._audit(doc, "approval", "fail", reason="auth_seq",
                        credential_id=cred["credId"], approval_id=approval_id,
                        digest_prefix=digest_prefix)
            self._save(doc)
            raise AuthorityError("CKXK_STALE_AUTH_SEQ")
        ok = False
        try:
            pub = ckxk.unb64u(cred["pub"])
            cred_id = ckxk.unb64u(cred["credId"])
            sig = ckxk.unb64u(str(resp.get("sig") or ""))
            challenge = ckxk.unb64u(ch["challenge"])
            ok = ckxk.verify_assertion(
                public_key_raw=pub, cred_id=cred_id, rp_id=self.rp_id,
                origin=self.origin, challenge=challenge,
                generation=int(ch.get("generation") or 1), signature=sig,
                expect_kind=ckxk.KIND_LOGIN)
        except (ckxk.CkxkError, ValueError):
            ok = False
        if not ok:
            self._audit(doc, "approval", "fail", reason="sig",
                        credential_id=cred["credId"], approval_id=approval_id,
                        digest_prefix=digest_prefix)
            self._save(doc)
            raise AuthorityError("CKXK_ASSERTION_INVALID")
        cred["auth_seq"] = int(cred.get("auth_seq") or 0) + 1
        cred["last_used_at"] = now
        self._audit(doc, "approval", "ok", credential_id=cred["credId"],
                    approval_id=approval_id, digest_prefix=digest_prefix)
        self._save(doc)
        return {"ok": True, "approval_id": approval_id,
                "credential_id": cred["credId"],
                "fingerprint": cred.get("fingerprint", ""),
                "digest_prefix": digest_prefix, "tx": ch.get("tx"),
                "auth_seq": cred["auth_seq"]}

    # ------------------------------------------------------- device admin --
    def devices(self) -> dict:
        doc = self._load()
        creds = []
        for row in doc.get("credentials", []):
            if row.get("status") == "active":
                creds.append({"credential_id": row.get("credId"),
                              "fingerprint": row.get("fingerprint", ""),
                              "generation": row.get("generation", 1),
                              "created_at": row.get("created_at"),
                              "last_used_at": row.get("last_used_at"),
                              "auth_seq": row.get("auth_seq", 0)})
        return {"ok": True, "devices": creds, "epoch": doc.get("epoch", 1),
                "fingerprint": ckxk.fingerprint(ckxk.public_key(self._seed())),
                "origin": self.origin, "rp_id": self.rp_id}

    def revoke_device(self, cred_id: str) -> dict:
        doc = self._load()
        row = self._active(doc, cred_id)
        if row is None:
            raise AuthorityError("CKXK_INVALID_CHALLENGE")
        row["status"] = "revoked"
        row["revoked_at"] = float(self._now())
        row["revoke_reason"] = "owner"
        doc["epoch"] = int(doc.get("epoch") or 1) + 1
        for sid, ch in list(doc["challenges"].items()):
            if ch.get("credId") == cred_id:
                doc["challenges"].pop(sid, None)
        self._audit(doc, "revoke", "ok", credential_id=cred_id)
        self._save(doc)
        return {"ok": True, "revoked": cred_id, "epoch": doc["epoch"]}

    def audit_tail(self, limit: int = 30) -> dict:
        doc = self._load()
        rows = list(reversed(doc.get("audit", [])))[:max(1, min(int(limit or 30), 200))]
        return {"ok": True, "rows": rows}

    def status(self) -> dict:
        doc = self._load()
        active = [r for r in doc.get("credentials", []) if r.get("status") == "active"]
        return {"ok": True, "paired": bool(active), "devices": len(active),
                "origin": self.origin, "rp_id": self.rp_id,
                "fingerprint": ckxk.fingerprint(ckxk.public_key(self._seed())),
                "pending_challenges": len(doc.get("challenges", {}))}
