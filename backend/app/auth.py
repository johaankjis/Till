"""Local, one-use pairing, revocable glasses sessions and merchant console keys; never logs credentials.

M9 (docs/72 §2): two credential kinds that are never interchangeable.

* **Glasses session** (unchanged shape, ``token_urlsafe(32)``, 24 h): hash in ``sessions``; grants
  ``/ws``, ``/seller/*`` and ``/demo/*`` for its merchant. :meth:`Auth.authenticate`.
* **Merchant key** (``till_mk_`` + 43 characters): SHA-256 hash in ``merchant_credentials``; grants
  only the ``/merchant/*`` console. :meth:`Auth.authenticate_merchant`.

Both are deny-by-default: a missing, malformed, unknown, expired or revoked credential, or a
merchant whose profile is not ``active``, is refused. Pairing codes are per merchant: issuing one
consumes only that merchant's open codes, and :meth:`Auth.pair` finds a code by its hash among all
open codes, so codes of different merchants coexist. The global limit of 5 attempts per minute is
kept.
"""
from collections import deque
from datetime import timedelta
import hashlib
import re
import secrets
import threading

from . import merchant_contracts as mc
from . import merchants
from .contracts import DomainError
from .db import format_ts

#: A wrong code counts against every open code; a code is burned after this many (unchanged rule).
MAX_FAILED_ATTEMPTS = 5


class PairingRateLimit(DomainError):
    pass


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


class Auth:
    def __init__(self, engine):
        self.engine = engine
        self._attempts = deque()
        self._lock = threading.RLock()

    def issue_pairing_code(self, seller_id=1):
        """Return a newly generated code ONLY to the local CLI or the authenticated merchant console.

        Consumes only THIS merchant's open codes (at most one open code per merchant)."""
        return self._issue(seller_id)[0]

    def issue_pairing_code_with_expiry(self, seller_id):
        """``{pairing_code, expires_at}`` for the merchant console (``POST /merchant/pairing-code``)."""
        code, expires = self._issue(seller_id)
        return {"pairing_code": code, "expires_at": expires}

    def _issue(self, seller_id):
        with self._lock, self.engine.transaction() as conn:
            self.engine.get_seller(seller_id)
            if not self.engine.merchant_is_active(seller_id):
                raise DomainError("Merchant is not active")
            now = self.engine.now()
            conn.execute("UPDATE pairing_codes SET consumed_at=? WHERE consumed_at IS NULL AND seller_id=?",
                         (format_ts(now), seller_id))
            # Retained hashes (every merchant's) prevent colliding with an older or open code record.
            for _ in range(100):
                code = f"{secrets.randbelow(1_000_000):06d}"
                if not conn.execute("SELECT 1 FROM pairing_codes WHERE code_hash=?", (digest(code),)).fetchone():
                    break
            else:
                raise RuntimeError("Unable to issue pairing code")
            expires = format_ts(now + timedelta(minutes=5))
            conn.execute("INSERT INTO pairing_codes(code_hash,seller_id,expires_at) VALUES(?,?,?)",
                         (digest(code), seller_id, expires))
            return code, expires

    def pair(self, code):
        """One glasses session for the merchant whose open code this is.

        Returns ``{session_token, expires_at, seller_id}``; the caller adds the merchant summary."""
        failure = False
        result = None
        with self._lock:
            now = self.engine.now()
            while self._attempts and self._attempts[0] <= now.timestamp() - 60:
                self._attempts.popleft()
            if len(self._attempts) >= 5:
                raise PairingRateLimit("Too many pairing attempts; retry later")
            self._attempts.append(now.timestamp())
            with self.engine.transaction() as conn:
                valid_shape = isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code)
                row = None
                if valid_shape:
                    row = conn.execute(
                        "SELECT * FROM pairing_codes WHERE code_hash=? AND consumed_at IS NULL AND expires_at>?",
                        (digest(code), format_ts(now))).fetchone()
                if row is not None and not self.engine.merchant_is_active(row["seller_id"]):
                    row = None  # deny by default: a suspended merchant's code pairs nothing
                if row is None:
                    failure = True
                    # A wrong code cannot be attributed to one merchant: it counts against every open
                    # code, so each code still survives at most MAX_FAILED_ATTEMPTS wrong guesses.
                    conn.execute(
                        "UPDATE pairing_codes SET failed_attempts=failed_attempts+1 "
                        "WHERE consumed_at IS NULL AND expires_at>?", (format_ts(now),))
                    conn.execute(
                        "UPDATE pairing_codes SET consumed_at=? WHERE consumed_at IS NULL AND failed_attempts>=?",
                        (format_ts(now), MAX_FAILED_ATTEMPTS))
                else:
                    token = secrets.token_urlsafe(32)
                    expires = format_ts(now + timedelta(hours=24))
                    conn.execute("UPDATE pairing_codes SET consumed_at=? WHERE code_hash=?", (format_ts(now), row["code_hash"]))
                    conn.execute("INSERT INTO sessions(token_hash,seller_id,expires_at) VALUES(?,?,?)", (digest(token), row["seller_id"], expires))
                    result = {"session_token": token, "expires_at": expires, "seller_id": row["seller_id"]}
        # Invalid attempts must commit before raising, rather than rolling back the counter.
        if failure:
            raise DomainError("Pairing code invalid or expired")
        return result

    def authenticate(self, token):
        """The seller of a valid, unrevoked, unexpired glasses session of an ACTIVE merchant.

        A merchant console key is never a session (it is refused by shape and by table)."""
        if not isinstance(token, str) or not 32 <= len(token) <= 128 or token.startswith(mc.MERCHANT_KEY_PREFIX):
            raise DomainError("Session invalid or expired")
        with self.engine.transaction() as conn:
            row = conn.execute("SELECT s.seller_id FROM sessions s JOIN merchant_profiles p ON p.seller_id=s.seller_id "
                               "WHERE s.token_hash=? AND s.revoked_at IS NULL AND s.expires_at>? AND p.status='active'",
                               (digest(token), format_ts(self.engine.now()))).fetchone()
            if row is None:
                raise DomainError("Session invalid or expired")
            return row["seller_id"]

    def authenticate_merchant(self, key):
        """The seller of a valid merchant console key. Raises :class:`merchants.MerchantError`
        (``unauthorized`` or ``merchant_inactive``, both 401). A glasses session is never a key."""
        if not merchants.is_key_shape(key):
            raise merchants.MerchantError("unauthorized", merchants.MSG_UNAUTHORIZED, 401)
        found = self.engine.merchant_for_key_hash(merchants.key_hash(key))
        if found is None:
            raise merchants.MerchantError("unauthorized", merchants.MSG_UNAUTHORIZED, 401)
        seller, status = found
        if status != merchants.STATUS_ACTIVE:
            raise merchants.MerchantError("merchant_inactive", merchants.MSG_INACTIVE, 401)
        return seller

    def logout(self, token):
        """Revoke exactly this glasses session (``POST /session/logout``)."""
        seller = self.authenticate(token)
        with self.engine.transaction() as conn:
            conn.execute("UPDATE sessions SET revoked_at=? WHERE token_hash=? AND revoked_at IS NULL",
                         (format_ts(self.engine.now()), digest(token)))
        return seller

    def revoke_all(self, seller_id=1):
        """Revoke every glasses session of one merchant; returns how many were active."""
        with self.engine.transaction() as conn:
            return conn.execute("UPDATE sessions SET revoked_at=? WHERE seller_id=? AND revoked_at IS NULL",
                                (format_ts(self.engine.now()), seller_id)).rowcount
