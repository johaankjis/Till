"""Local, one-use pairing and revocable seller sessions; never logs credentials."""
from collections import deque
from datetime import timedelta
import hashlib
import re
import secrets
import threading

from .contracts import DomainError
from .db import format_ts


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
        """Return a newly generated code ONLY to the explicit local provisioning CLI."""
        with self._lock, self.engine.transaction() as conn:
            self.engine.get_seller(seller_id)
            now = self.engine.now()
            conn.execute("UPDATE pairing_codes SET consumed_at=? WHERE consumed_at IS NULL", (format_ts(now),))
            # Retained hashes prevent accidentally colliding with an older code record.
            for _ in range(100):
                code = f"{secrets.randbelow(1_000_000):06d}"
                if not conn.execute("SELECT 1 FROM pairing_codes WHERE code_hash=?", (digest(code),)).fetchone():
                    break
            else:
                raise RuntimeError("Unable to issue pairing code")
            conn.execute("INSERT INTO pairing_codes(code_hash,seller_id,expires_at) VALUES(?,?,?)",
                         (digest(code), seller_id, format_ts(now + timedelta(minutes=5))))
            return code

    def pair(self, code):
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
                row = conn.execute("SELECT * FROM pairing_codes WHERE consumed_at IS NULL AND expires_at>? ORDER BY expires_at DESC LIMIT 1",
                                   (format_ts(now),)).fetchone()
                valid_shape = isinstance(code, str) and re.fullmatch(r"[0-9]{6}", code)
                if row is None or not valid_shape or not secrets.compare_digest(row["code_hash"], digest(code)):
                    failure = True
                    if row is not None:
                        attempts = row["failed_attempts"] + 1
                        conn.execute("UPDATE pairing_codes SET failed_attempts=?,consumed_at=? WHERE code_hash=?",
                                     (attempts, format_ts(now) if attempts >= 5 else None, row["code_hash"]))
                else:
                    token = secrets.token_urlsafe(32)
                    expires = format_ts(now + timedelta(hours=24))
                    conn.execute("UPDATE pairing_codes SET consumed_at=? WHERE code_hash=?", (format_ts(now), row["code_hash"]))
                    conn.execute("INSERT INTO sessions(token_hash,seller_id,expires_at) VALUES(?,?,?)", (digest(token), row["seller_id"], expires))
                    result = {"session_token": token, "expires_at": expires}
        # Invalid attempts must commit before raising, rather than rolling back the counter.
        if failure:
            raise DomainError("Pairing code invalid or expired")
        return result

    def authenticate(self, token):
        if not isinstance(token, str) or not 32 <= len(token) <= 128:
            raise DomainError("Session invalid or expired")
        with self.engine.transaction() as conn:
            row = conn.execute("SELECT seller_id FROM sessions WHERE token_hash=? AND revoked_at IS NULL AND expires_at>?",
                               (digest(token), format_ts(self.engine.now()))).fetchone()
            if row is None:
                raise DomainError("Session invalid or expired")
            return row["seller_id"]

    def revoke_all(self, seller_id=1):
        with self.engine.transaction() as conn:
            conn.execute("UPDATE sessions SET revoked_at=? WHERE seller_id=? AND revoked_at IS NULL",
                         (format_ts(self.engine.now()), seller_id))
