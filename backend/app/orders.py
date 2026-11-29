"""Till order engine: orders, immutable payment ledger, lifecycle and notifications.

Implements ``OrderEngine`` exactly as specified in docs/15-milestone-2-contracts.md
("Engine contract"). Standard library only; no FastAPI or adapter imports. The
manager wires this engine into the application; it is not a second app layer.

Handoff notes for the manager (contract interpretations, see also final report):

* All writes and reads take one ``threading.RLock`` and run in explicit
  ``BEGIN IMMEDIATE`` transactions on one ``check_same_thread=False`` connection.
  ``transaction()`` yields that connection (reentrant; nested use = SAVEPOINT).
* Timestamps are canonical UTC second precision ``YYYY-MM-DDTHH:MM:SSZ``; the clock
  reading is truncated to the second. Expiry therefore happens exactly when
  ``trunc(now) >= expires_at`` which equals ``now >= expires_at``.
* Ledger ``observed_at`` is the engine's processing time (the time that decides
  eligibility). An adapter-supplied ``PaymentObservation.observed_at`` is validated
  (timezone-aware) but not stored.
* Receiving accounts and seller wallets must already be canonical raw
  ``workchain:hex`` (``0:``/``-1:`` + 64 hex, case-insensitive, stored lowercase).
  Friendly-address decoding belongs to ``payments.canonical_address``.
* ``get_order(code)`` without ``seller_id`` returns the full private dict
  (username, chat IDs); public endpoints must project the documented minimal fields.
* ``snapshot`` includes ``simulation`` = seller receiver is the documented synthetic
  unowned mock receiver (``0:`` + 64 ``1``); the manager adds ``watcher`` and may
  override ``simulation`` from its own mode flag.
* ``cancel_order`` on an already terminal (or just-expired) order returns the current
  order unchanged rather than raising, per the WebSocket "refresh and show result" rule.
* Milestone 6B (docs/34-35): schema v2 adds the append-only audited history journal.
  ``commit_verified_history_batch`` is the only checkpoint-advancing operation; it
  re-encodes and re-assesses every record with the approved profiles
  (``history.PRODUCTION_REGISTRY``: positive native payment only, empty non-credit
  allowlist) and commits evidence, dispositions, payments, order changes and the
  checkpoint in one transaction. ``history_profiles`` is a code-level test seam only.
* Milestone 6D (docs/39-40): schema v3 adds the immutable provisioning boundary.
  ``provision_boundary`` is the only way to create a non-empty initial checkpoint: in
  one transaction it inserts the seller, the ``provisioning_boundary``, the complete
  pre-boundary evidence and the checkpoint at exactly the acknowledged head.
  ``initialize_checkpoint`` now only creates an empty ``simulation_empty`` boundary
  (mock provisioning). Pre-boundary rows never become journal evidence, assessments,
  dispositions, payments or allocations (also SQLite-enforced).
* Milestone 6D-R2 (docs/42): chain-time timeliness with a bounded reconciliation
  grace. On the verified history path only (``commit_verified_history_batch``, whose
  chain time is the engine-re-encoded row's ``now``), a payment to an ``expired``
  order is allocated when ``created_at <= chain_time < expires_at`` and processing
  time ``<= expires_at + RECONCILIATION_GRACE_SECONDS``. It is recorded first as an
  immutable ``delayed_confirmations`` row (schema v4); the order becomes ``paid`` when
  the exact allocated sum reaches the amount, otherwise it stays ``expired`` with the
  allocation retained (no reopenable state). Cancelled and paid orders never change;
  the payment-only ``process_batch`` keeps the conservative processing-time rule.
* docs/43 (schema v5): an existing immutable ``late`` receipt can be allocated once to
  the order it references only through the offline, owner-approved
  :meth:`apply_allocation_correction` (plan with ``app.allocation_correction``). The
  ``allocation_corrections`` row and the order's ``expired`` -> ``paid`` settlement are
  inseparable (SQL trigger). The effective order credit used by every read
  (single/bulk orders, payment page, snapshot, notification ack fingerprint) is the
  allocated ledger sum plus correction credit (:meth:`_received`); the original
  payment keeps classification ``late`` and leaves the active problems feed.
"""
from __future__ import annotations

import functools
import re
import secrets
import sqlite3
import threading
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone, tzinfo
from pathlib import Path
from typing import Any, Callable, Iterable, Iterator, Sequence

from . import allocation_correction, boundary, db, history, journal, merchants, provisioning_audit
from .contracts import Checkpoint, DomainError, PaymentObservation

__all__ = [
    "OrderEngine",
    "ManualClock",
    "CODE_ALPHABET",
    "SYNTHETIC_RECEIVER",
    "generate_code",
    "extract_code",
    "canonical_raw_address",
    "display_refs",
    "redact_error",
]

CODE_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODE_RANDOM_LENGTH = 12
CODE_PREFIX = "TILL-"
CODE_RE = re.compile(r"^TILL-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}$")
# A candidate starts with a left-bounded "TILL-"; it is valid only when followed by
# exactly 12 alphabet characters and a right boundary.
_CANDIDATE_RE = re.compile(r"(?<![\w-])TILL-")
_TOKEN_RE = re.compile(r"TILL-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}(?![\w-])")
_RAW_ADDRESS_RE = re.compile(r"^(0|-1):[0-9a-fA-F]{64}$")
_USERNAME_RE = re.compile(r"^[a-z0-9_]{1,32}$")
_TX_HASH_RE = re.compile(r"^[A-Za-z0-9+/=_-]{1,128}$")
_DRAFT_RE = re.compile(r"^[\x21-\x7e]{1,128}$")

SYNTHETIC_RECEIVER = "0:" + "1" * 64
#: Bounded reconciliation grace after ``expires_at`` for verified on-chain payments
#: sent before expiry but indexed late (docs/42 §5). Mirrored by schema v4 CHECKs.
RECONCILIATION_GRACE_SECONDS = db.RECONCILIATION_GRACE_SECONDS
DEFAULT_TTL_SECONDS = 600
MAX_TTL_SECONDS = 86_400
CODE_ATTEMPTS = 32
DISPLAY_SUFFIX = 6
ELLIPSIS = "…"

ACTIVE = ("pending", "underpaid")
TERMINAL = ("paid", "expired", "cancelled")
STATUSES = ACTIVE + TERMINAL

TIMEZONE_NAME = "Asia/Dubai"

#: M7C read-only views (docs/49 §2): roster bound and history page clamp.
ROSTER_LIMIT = 50
HISTORY_PAGE_DEFAULT = 10
HISTORY_PAGE_MAX = 20


def _dubai_tz() -> tzinfo:
    try:
        from zoneinfo import ZoneInfo

        return ZoneInfo(TIMEZONE_NAME)
    except Exception:  # pragma: no cover - tzdata missing; Dubai has had no DST since 1970s
        return timezone(timedelta(hours=4), TIMEZONE_NAME)


DUBAI = _dubai_tz()


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def _system_clock() -> datetime:
    return datetime.now(timezone.utc)


class ManualClock:
    """Deterministic, thread-safe, timezone-aware clock for tests and demos."""

    def __init__(self, start: datetime) -> None:
        self._lock = threading.Lock()
        self._now = db.require_aware(start)

    def __call__(self) -> datetime:
        with self._lock:
            return self._now

    def now(self) -> datetime:
        return self()

    def advance(self, seconds: float = 0, **kwargs: float) -> datetime:
        with self._lock:
            self._now = self._now + timedelta(seconds=seconds, **kwargs)
            return self._now

    def set(self, value: datetime) -> None:
        with self._lock:
            self._now = db.require_aware(value)


def generate_code() -> str:
    """Cryptographically random permanent order code."""
    return CODE_PREFIX + "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_RANDOM_LENGTH))


def extract_code(comment: str | None) -> str | None:
    """Return the single complete order code in a comment, else ``None``.

    Whitespace is collapsed and case folded to upper. Exactly one left-bounded
    ``TILL-`` candidate must exist and it must be a complete, right-bounded code.
    Multiple candidates (even identical repeats) or malformed candidates are invalid.
    """
    if not isinstance(comment, str):
        return None
    text = " ".join(comment.split()).upper()
    candidates = list(_CANDIDATE_RE.finditer(text))
    if len(candidates) != 1:
        return None
    match = _TOKEN_RE.match(text, candidates[0].start())
    return match.group(0) if match else None


def canonical_raw_address(address: object) -> str:
    """Canonical raw ``workchain:hex`` (lowercase). Friendly forms are rejected here."""
    if not isinstance(address, str) or not _RAW_ADDRESS_RE.match(address.strip()):
        raise DomainError("Receiver must be a canonical raw workchain:hex address")
    workchain, account = address.strip().split(":")
    return f"{workchain}:{account.lower()}"


def display_refs(codes: Iterable[str]) -> dict[str, str]:
    """Collision-safe lens references: ``…`` + suffix, extended until distinct."""
    unique = sorted(set(codes))
    refs: dict[str, str] = {}
    for code in unique:
        length = DISPLAY_SUFFIX
        while length < len(code) and any(
            other != code and other[-length:] == code[-length:] for other in unique
        ):
            length += 1
        refs[code] = code if length >= len(code) else ELLIPSIS + code[-length:]
    return refs


def default_ref(code: str) -> str:
    return ELLIPSIS + code[-DISPLAY_SUFFIX:]


_URL_RE = re.compile(r"[A-Za-z][A-Za-z0-9+.-]*://\S+")
_BOT_TOKEN_RE = re.compile(r"\d{5,}:[A-Za-z0-9_-]{20,}")
_LONG_SECRET_RE = re.compile(r"[A-Za-z0-9_+/=-]{32,}")


def redact_error(error: object) -> str:
    """Safe, bounded seller-visible error text (no URLs, tokens or control chars)."""
    text = "" if error is None else str(error)
    text = _URL_RE.sub("[url]", text)
    text = _BOT_TOKEN_RE.sub("[redacted]", text)
    text = _LONG_SECRET_RE.sub("[redacted]", text)
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = " ".join(text.split())[:200]
    return text or "Telegram delivery failed"


def _normalize_username(username: object, *, required: bool) -> str | None:
    if username is None:
        if required:
            raise DomainError("Customer username is required")
        return None
    if not isinstance(username, str):
        raise DomainError("Customer username must be text")
    value = username.strip()
    if value.startswith("@"):
        value = value[1:]
    value = value.lower()
    if not value:
        if required:
            raise DomainError("Customer username is required")
        return None
    if not _USERNAME_RE.match(value):
        raise DomainError("Customer username is invalid")
    return value


def _domain(fn: Callable[[], Any], message: str | None = None) -> Any:
    try:
        return fn()
    except DomainError:
        raise
    except (TypeError, ValueError) as exc:
        raise DomainError(message or str(exc)) from exc


def _business_bounds(now: datetime, tz: tzinfo = DUBAI) -> tuple[date, str, str]:
    """The business day containing ``now`` in ``tz`` (M9: the merchant's time zone) as UTC bounds.

    Midnight is resolved with the zone's rules (``fold=0``); on a DST gap day the day may be 23 h
    and on a fall-back day 25 h, which is the local calendar day."""
    local_day = now.astimezone(tz).date()
    start = datetime.combine(local_day, time(0), tz).astimezone(timezone.utc)
    end = datetime.combine(local_day + timedelta(days=1), time(0), tz).astimezone(timezone.utc)
    return local_day, db.format_ts(start), db.format_ts(end)


def merchant_zone(conn: Any, seller_id: int) -> tuple[str, tzinfo]:
    """``(name, tzinfo)`` of a seller's business time zone (M9, docs/72 §4)."""
    row = conn.execute("SELECT timezone FROM merchant_profiles WHERE seller_id = ?", (seller_id,)).fetchone()
    if row is None or row[0] == TIMEZONE_NAME:
        return TIMEZONE_NAME, DUBAI
    return row[0], merchants.zone(row[0])


@dataclass(frozen=True)
class _Observation:
    receiving_account: str
    network: str
    tx_hash: str
    tx_lt: str
    lt: int
    chain_time: str
    amount_nano: int
    comment: str | None


def _validate_observation(item: object, index: int) -> _Observation:
    prefix = f"payment[{index}]: "
    if not isinstance(item, PaymentObservation):
        raise DomainError(prefix + "not a PaymentObservation")
    if item.network != "testnet":
        raise DomainError(prefix + "only testnet is supported")
    account = canonical_raw_address(item.receiving_account)
    if not isinstance(item.tx_hash, str) or not _TX_HASH_RE.match(item.tx_hash):
        raise DomainError(prefix + "invalid transaction hash")
    lt = _domain(lambda: db.parse_lt(item.tx_lt), prefix + "invalid logical time")
    chain_time = _domain(lambda: db.format_ts(db.parse_external_ts(item.chain_time)),
                         prefix + "invalid chain time")
    if item.observed_at is not None:
        _domain(lambda: db.parse_external_ts(item.observed_at), prefix + "invalid observed_at")
    amount = item.amount_nano
    if isinstance(amount, bool) or not isinstance(amount, int):
        raise DomainError(prefix + "amount_nano must be an integer")
    if amount <= 0 or amount > db.INT64_MAX:
        raise DomainError(prefix + "amount_nano out of range")
    if item.comment is not None and not isinstance(item.comment, str):
        raise DomainError(prefix + "comment must be text or null")
    return _Observation(account, item.network, item.tx_hash, item.tx_lt, lt, chain_time,
                        amount, item.comment)


def _validate_checkpoint(checkpoint: object) -> Checkpoint:
    if not isinstance(checkpoint, Checkpoint):
        raise DomainError("checkpoint must be a Checkpoint")
    if (checkpoint.tx_hash is None) != (checkpoint.tx_lt is None):
        raise DomainError("checkpoint hash and logical time must both be set or both null")
    if checkpoint.tx_hash is not None:
        if not isinstance(checkpoint.tx_hash, str) or not _TX_HASH_RE.match(checkpoint.tx_hash):
            raise DomainError("invalid checkpoint hash")
        _domain(lambda: db.parse_lt(checkpoint.tx_lt), "invalid checkpoint logical time")
    return checkpoint


def _locked(method: Callable[..., Any]) -> Callable[..., Any]:
    @functools.wraps(method)
    def wrapper(self: "OrderEngine", *args: Any, **kwargs: Any) -> Any:
        with self._lock:
            if self._closed:
                raise RuntimeError("OrderEngine is closed")
            return method(self, *args, **kwargs)

    return wrapper


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class OrderEngine:
    """Synchronous, thread-safe order/ledger engine over one SQLite connection."""

    def __init__(
        self,
        database_path: str | Path,
        *,
        clock: Callable[[], datetime] | None = None,
        code_factory: Callable[[], str] | None = None,
        history_profiles: "history.ProfileRegistry | None" = None,
        migrate_legacy: bool = False,
    ) -> None:
        """``history_profiles`` is a code-level test seam only: the application never
        passes it, so it always uses :data:`history.PRODUCTION_REGISTRY` (non-credit
        allowlist empty). There is no environment/config/runtime way to change it."""
        if history_profiles is None:
            history_profiles = history.PRODUCTION_REGISTRY
        if not isinstance(history_profiles, history.ProfileRegistry):
            raise TypeError("history_profiles must be a ProfileRegistry")
        self._lock = threading.RLock()
        self._clock = clock or _system_clock
        self._code_factory = code_factory or generate_code
        self._closed = False
        self._registry = history_profiles
        self._history_fault: Callable[[str], None] | None = None  # crash-injection seam (tests)
        self._conn = db.connect(database_path, migrate_legacy=migrate_legacy)
        self._tx = db.TransactionManager(self._conn, self._lock)
        try:
            with self._tx.transaction() as conn:
                # Release provenance timestamp: wall time, independent of the injected clock.
                self._approvals = journal.ensure_approvals(conn, self._registry, db.format_ts(_system_clock()))
        except BaseException:
            self._closed = True
            self._conn.close()
            raise

    # -- infrastructure --------------------------------------------------

    def now(self) -> datetime:
        """Current timezone-aware UTC datetime from the injected clock."""
        return db.require_aware(self._clock())

    def _now_ts(self) -> str:
        return db.format_ts(self.now())

    @contextmanager
    def transaction(self) -> Iterator[Any]:
        """Explicit immediate transaction yielding the shared connection (reentrant)."""
        with self._lock:
            if self._closed:
                raise RuntimeError("OrderEngine is closed")
            with self._tx.transaction() as conn:
                yield conn

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._closed = True
                self._conn.close()

    def __enter__(self) -> "OrderEngine":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internal queries -------------------------------------------------

    @staticmethod
    def _seller_id(value: object) -> int:
        return _domain(lambda: db.require_int64(value, "seller_id", positive=True), "Invalid seller")

    def _require_seller(self, conn: Any, seller_id: int) -> Any:
        row = conn.execute("SELECT * FROM sellers WHERE id = ?", (seller_id,)).fetchone()
        if row is None:
            raise DomainError("Unknown seller")
        return row

    @staticmethod
    def _expire_due(conn: Any, now_ts: str, *, seller_id: int | None = None,
                    code: str | None = None) -> int:
        sql = ("UPDATE orders SET status = 'expired', telegram_sync_pending = 1 "
               "WHERE status IN ('pending','underpaid') AND expires_at <= ?")
        params: list[Any] = [now_ts]
        if seller_id is not None:
            sql += " AND seller_id = ?"
            params.append(seller_id)
        if code is not None:
            sql += " AND code = ?"
            params.append(code)
        return conn.execute(sql, params).rowcount

    @staticmethod
    def _received(conn: Any, code: str) -> int:
        """Effective order credit (docs/43): allocated ledger rows plus correction credit.

        Exact Python integer accumulation (SQLite SUM would overflow past int64).
        """
        return sum(r[0] for r in conn.execute(
            "SELECT amount_nano FROM payments WHERE order_code = ? "
            "UNION ALL SELECT amount_nano FROM allocation_corrections WHERE order_code = ?", (code, code)))

    @staticmethod
    def _received_map(conn: Any, seller_id: int) -> dict[str, int]:
        """Effective credit of every credited order of a seller (same definition as :meth:`_received`)."""
        totals: dict[str, int] = {}
        for code, amount in conn.execute(
                "SELECT order_code, amount_nano FROM payments "
                "WHERE seller_id = ? AND order_code IS NOT NULL "
                "UNION ALL SELECT order_code, amount_nano FROM allocation_corrections WHERE seller_id = ?",
                (seller_id, seller_id)):
            totals[code] = totals.get(code, 0) + amount
        return totals

    @staticmethod
    def _terminal_at(row: Any) -> str | None:
        status = row["status"]
        if status == "paid":
            return row["paid_at"]
        if status == "cancelled":
            return row["cancelled_at"]
        if status == "expired":
            return row["expires_at"]
        return None

    def _serialize_order(self, row: Any, received: int, ref: str | None = None) -> dict[str, Any]:
        amount = row["amount_nano"]
        return {
            "code": row["code"],
            "display_ref": ref or default_ref(row["code"]),
            "seller_id": row["seller_id"],
            "customer_id": row["customer_id"],
            "customer": row["customer_username"],
            "amount_nano": str(amount),
            "received_nano": str(received),
            "remaining_nano": str(max(amount - received, 0)),
            "extra_nano": str(max(received - amount, 0)),
            "status": row["status"],
            "created_at": row["created_at"],
            "expires_at": row["expires_at"],
            "paid_at": row["paid_at"],
            "cancelled_at": row["cancelled_at"],
            "terminal_at": self._terminal_at(row),
            "telegram_chat_id": row["telegram_chat_id"],
            "telegram_message_id": row["telegram_message_id"],
            "telegram_sync_pending": bool(row["telegram_sync_pending"]),
            "telegram_error": row["telegram_error"],
        }

    def _order_dict(self, conn: Any, code: str) -> dict[str, Any]:
        row = conn.execute("SELECT * FROM orders WHERE code = ?", (code,)).fetchone()
        return self._serialize_order(row, self._received(conn, code))

    @staticmethod
    def _serialize_seller(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "display_name": row["display_name"],
            "wallet_address": row["wallet_address"],
            "network": row["network"],
            "created_at": row["created_at"],
        }

    @staticmethod
    def _serialize_payment(row: Any) -> dict[str, Any]:
        return {
            "id": row["id"],
            "network": row["network"],
            "seller_id": row["seller_id"],
            "receiving_account": row["receiving_account"],
            "tx_hash": row["tx_hash"],
            "tx_lt": row["tx_lt"],
            "chain_time": row["chain_time"],
            "observed_at": row["observed_at"],
            "amount_nano": str(row["amount_nano"]),
            "comment": row["comment"],
            "order_code": row["order_code"],
            "referenced_code": row["referenced_code"],
            "classification": row["classification"],
        }

    @staticmethod
    def _require_code(code: object) -> str:
        if not isinstance(code, str) or not CODE_RE.match(code):
            raise DomainError("Unknown order")
        return code

    # -- sellers and customers -------------------------------------------

    @_locked
    def provision_seller(self, display_name: str, wallet_address: str, seller_id: int = 1) -> dict[str, Any]:
        sid = self._seller_id(seller_id)
        if not isinstance(display_name, str):
            raise DomainError("Seller name must be text")
        name = " ".join(display_name.split())
        if not 1 <= len(name) <= 64 or not name.isprintable():
            raise DomainError("Seller name must be 1-64 printable characters")
        address = canonical_raw_address(wallet_address)
        with self._tx.transaction() as conn:
            row = conn.execute("SELECT * FROM sellers WHERE id = ?", (sid,)).fetchone()
            if row is not None:
                if row["wallet_address"] != address:
                    raise DomainError("Seller receiver is immutable")
                if row["display_name"] != name:
                    conn.execute("UPDATE sellers SET display_name = ? WHERE id = ?", (name, sid))
            else:
                if conn.execute("SELECT 1 FROM sellers WHERE wallet_address = ?", (address,)).fetchone():
                    raise DomainError("Receiver already belongs to another seller")
                conn.execute(
                    "INSERT INTO sellers (id, display_name, network, wallet_address, created_at) "
                    "VALUES (?, ?, 'testnet', ?, ?)", (sid, name, address, self._now_ts()))
                self._insert_profile(conn, sid, db.MERCHANT_DEFAULT_TIMEZONE)
            return self._serialize_seller(
                conn.execute("SELECT * FROM sellers WHERE id = ?", (sid,)).fetchone())

    @_locked
    def get_seller(self, seller_id: int) -> dict[str, Any]:
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return self._serialize_seller(self._require_seller(conn, sid))

    @_locked
    def upsert_customer(self, seller_id: int, telegram_id: int, chat_id: int,
                        username: str | None) -> dict[str, Any]:
        sid = self._seller_id(seller_id)
        tid = _domain(lambda: db.require_int64(telegram_id, "telegram_id", positive=True))
        cid = _domain(lambda: db.require_int64(chat_id, "chat_id", nonzero=True))
        name = _normalize_username(username, required=False)
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            now = self._now_ts()
            if name is not None:
                # Numeric ID is authoritative: a verified update moving a username to
                # this account releases it from any stale holder.
                conn.execute("UPDATE customers SET username = NULL "
                             "WHERE username = ? AND telegram_id <> ?", (name, tid))
            if conn.execute("SELECT 1 FROM customers WHERE telegram_id = ?", (tid,)).fetchone():
                conn.execute("UPDATE customers SET username = ?, chat_id = ? WHERE telegram_id = ?",
                             (name, cid, tid))
            else:
                conn.execute("INSERT INTO customers (telegram_id, username, chat_id, first_seen_at) "
                             "VALUES (?, ?, ?, ?)", (tid, name, cid, now))
            conn.execute("INSERT OR IGNORE INTO seller_customers (seller_id, customer_id, joined_at) "
                         "VALUES (?, ?, ?)", (sid, tid, now))
            row = conn.execute(
                "SELECT c.telegram_id, c.username, c.chat_id, c.first_seen_at, sc.seller_id, sc.joined_at "
                "FROM customers c JOIN seller_customers sc ON sc.customer_id = c.telegram_id "
                "WHERE sc.seller_id = ? AND c.telegram_id = ?", (sid, tid)).fetchone()
            return {
                "id": row["telegram_id"],
                "telegram_id": row["telegram_id"],
                "username": row["username"],
                "chat_id": row["chat_id"],
                "first_seen_at": row["first_seen_at"],
                "seller_id": row["seller_id"],
                "joined_at": row["joined_at"],
            }

    # -- merchants (M9, docs/72) --------------------------------------------

    def _insert_profile(self, conn: Any, sid: int, tz_name: str, status: str = merchants.STATUS_ACTIVE) -> None:
        now = self._now_ts()
        conn.execute("INSERT INTO merchant_profiles (seller_id, timezone, onboarding_slug, status, created_at, "
                     "updated_at) VALUES (?, ?, ?, ?, ?, ?)",
                     (sid, merchants.validate_timezone(tz_name), merchants.unused_slug(conn), status, now, now))

    _PROFILE_SQL = ("SELECT s.id, s.display_name, s.wallet_address, s.created_at, p.timezone, p.status, "
                    "p.onboarding_slug FROM sellers s JOIN merchant_profiles p ON p.seller_id = s.id ")

    @_locked
    def register_merchant(self, display_name: object, wallet_address: object, timezone_name: object, *,
                          key_hash: str | None = None) -> dict[str, Any]:
        """Create a simulation merchant in ONE transaction (docs/72 §3): seller, active profile,
        optional console-key hash, ``simulation_empty`` boundary and the null checkpoint.

        Wallet key material is refused before anything else and never echoed. A wallet already used by
        any seller gives ``wallet_in_use`` (409). The caller decides that simulation mode applies."""
        address = merchants.validate_wallet(wallet_address)
        name = merchants.validate_display_name(display_name)
        tz_name = merchants.validate_timezone(timezone_name)
        if key_hash is not None and (not isinstance(key_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", key_hash)):
            raise ValueError("key_hash must be SHA-256 hex")
        with self._tx.transaction() as conn:
            if conn.execute("SELECT 1 FROM sellers WHERE wallet_address = ?", (address,)).fetchone():
                raise merchants.MerchantError("wallet_in_use", merchants.MSG_WALLET_IN_USE, 409)
            sid = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM sellers").fetchone()[0]
            now = self._now_ts()
            conn.execute("INSERT INTO sellers (id, display_name, network, wallet_address, created_at) "
                         "VALUES (?, ?, 'testnet', ?, ?)", (sid, name, address, now))
            self._insert_profile(conn, sid, tz_name)
            if key_hash is not None:
                conn.execute("INSERT INTO merchant_credentials (seller_id, key_hash, created_at) VALUES (?, ?, ?)",
                             (sid, key_hash, now))
            self._fault("after_merchant_profile")
            try:
                self._insert_boundary(conn, sid, address, boundary.SIMULATION_EMPTY, None, (),
                                      boundary.build_disclosure([]), None, None, None, now)
                conn.execute("INSERT INTO watcher_checkpoints (seller_id, tx_hash, tx_lt, updated_at) "
                             "VALUES (?, NULL, NULL, ?)", (sid, now))
            except sqlite3.IntegrityError as exc:
                raise DomainError(f"Initial boundary refused: {exc}") from None
            return self._merchant(conn, sid)

    def _merchant(self, conn: Any, sid: int) -> dict[str, Any]:
        row = conn.execute(self._PROFILE_SQL + "WHERE s.id = ?", (sid,)).fetchone()
        if row is None:
            raise DomainError("Unknown merchant")
        return dict(row)

    @_locked
    def merchant(self, seller_id: int) -> dict[str, Any]:
        """Joined seller + profile row (``id, display_name, wallet_address, created_at, timezone, status,
        onboarding_slug``); format with :func:`app.merchants.profile_dict`."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return self._merchant(conn, sid)

    @_locked
    def merchants(self) -> list[dict[str, Any]]:
        with self._tx.transaction() as conn:
            return [dict(r) for r in conn.execute(self._PROFILE_SQL + "ORDER BY s.id")]

    @_locked
    def active_merchant_ids(self) -> list[int]:
        with self._tx.transaction() as conn:
            return [r[0] for r in conn.execute("SELECT seller_id FROM merchant_profiles WHERE status = 'active' "
                                               "ORDER BY seller_id")]

    @_locked
    def merchant_is_active(self, seller_id: int) -> bool:
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            row = conn.execute("SELECT status FROM merchant_profiles WHERE seller_id = ?", (sid,)).fetchone()
            return row is not None and row[0] == merchants.STATUS_ACTIVE

    @_locked
    def merchant_by_slug(self, slug: object) -> int | None:
        """The ACTIVE merchant whose onboarding slug this is, else ``None`` (never enumerable)."""
        if not merchants.is_slug(slug):
            return None
        with self._tx.transaction() as conn:
            row = conn.execute("SELECT seller_id FROM merchant_profiles WHERE onboarding_slug = ? "
                               "AND status = 'active'", (slug,)).fetchone()
            return None if row is None else row[0]

    @_locked
    def merchant_for_key_hash(self, digest: str) -> tuple[int, str] | None:
        """``(seller_id, status)`` of the merchant whose console-key hash this is, else ``None``."""
        with self._tx.transaction() as conn:
            row = conn.execute("SELECT c.seller_id, p.status FROM merchant_credentials c JOIN merchant_profiles p "
                               "ON p.seller_id = c.seller_id WHERE c.key_hash = ?", (digest,)).fetchone()
            return None if row is None else (row[0], row[1])

    @_locked
    def set_merchant_key(self, seller_id: int, digest: str, *,
                         audit: "provisioning_audit.OperatorContext | None" = None) -> None:
        """Install (first time) or rotate a merchant console-key hash; the old hash stops working.
        With ``audit`` (operator commands) the provisioning audit row commits in the same transaction."""
        sid = self._seller_id(seller_id)
        if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
            raise ValueError("key hash must be SHA-256 hex")
        with self._tx.transaction() as conn:
            self._merchant(conn, sid)
            now = self._now_ts()
            if conn.execute("SELECT 1 FROM merchant_credentials WHERE seller_id = ?", (sid,)).fetchone():
                conn.execute("UPDATE merchant_credentials SET key_hash = ?, rotated_at = ? WHERE seller_id = ?",
                             (digest, now, sid))
            else:
                conn.execute("INSERT INTO merchant_credentials (seller_id, key_hash, created_at) VALUES (?, ?, ?)",
                             (sid, digest, now))
            self._audit(conn, audit, sid)

    @_locked
    def update_merchant(self, seller_id: int, *, display_name: object = None,
                        timezone_name: object = None) -> dict[str, Any]:
        """Edit the display name and/or time zone (both validated). The wallet is immutable."""
        sid = self._seller_id(seller_id)
        name = None if display_name is None else merchants.validate_display_name(display_name)
        tz_name = None if timezone_name is None else merchants.validate_timezone(timezone_name)
        with self._tx.transaction() as conn:
            self._merchant(conn, sid)
            if name is not None:
                conn.execute("UPDATE sellers SET display_name = ? WHERE id = ? AND display_name IS NOT ?",
                             (name, sid, name))
            if tz_name is not None:
                conn.execute("UPDATE merchant_profiles SET timezone = ?, updated_at = ? WHERE seller_id = ?",
                             (tz_name, self._now_ts(), sid))
            return self._merchant(conn, sid)

    @_locked
    def set_merchant_status(self, seller_id: int, status: str, *,
                            audit: "provisioning_audit.OperatorContext | None" = None) -> dict[str, Any]:
        """Operator/test seam: ``active`` or ``suspended``. A suspended merchant is denied everywhere.
        With ``audit`` (operator commands) the provisioning audit row commits in the same transaction."""
        sid = self._seller_id(seller_id)
        if status not in (merchants.STATUS_ACTIVE, merchants.STATUS_SUSPENDED):
            raise DomainError("Invalid merchant status")
        with self._tx.transaction() as conn:
            self._merchant(conn, sid)
            conn.execute("UPDATE merchant_profiles SET status = ?, updated_at = ? WHERE seller_id = ?",
                         (status, self._now_ts(), sid))
            self._audit(conn, audit, sid)
            return self._merchant(conn, sid)

    @_locked
    def order_message_ids(self, seller_id: int) -> set[int]:
        """Telegram message ids of this seller's order requests (``/demo/messages`` scoping)."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return {r[0] for r in conn.execute("SELECT telegram_message_id FROM orders WHERE seller_id = ? "
                                               "AND telegram_message_id IS NOT NULL", (sid,))}

    # -- orders -----------------------------------------------------------

    @_locked
    def create_order(self, seller_id: int, customer_id: int, customer_username: str,
                     amount_nano: int | str, draft_id: str,
                     ttl_seconds: int = DEFAULT_TTL_SECONDS) -> dict[str, Any]:
        sid = self._seller_id(seller_id)
        cust = _domain(lambda: db.require_int64(customer_id, "customer_id", positive=True))
        username = _normalize_username(customer_username, required=True)
        amount = _domain(lambda: db.parse_nano(amount_nano))
        if not isinstance(draft_id, str) or not _DRAFT_RE.match(draft_id):
            raise DomainError("Invalid draft")
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) \
                or not 1 <= ttl_seconds <= MAX_TTL_SECONDS:
            raise DomainError("Invalid order lifetime")
        with self._tx.transaction() as conn:
            now = self._now_ts()
            existing = conn.execute("SELECT * FROM orders WHERE draft_id = ?", (draft_id,)).fetchone()
            if existing is not None:
                if existing["seller_id"] != sid:
                    raise DomainError("Unknown draft")
                ttl = int((db.parse_ts(existing["expires_at"]) - db.parse_ts(existing["created_at"]))
                          .total_seconds())
                if (existing["customer_id"], existing["customer_username"], existing["amount_nano"], ttl) \
                        != (cust, username, amount, ttl_seconds):
                    raise DomainError("Draft was already confirmed with different details")
                self._expire_due(conn, now, code=existing["code"])
                return self._order_dict(conn, existing["code"])
            self._require_seller(conn, sid)
            member = conn.execute(
                "SELECT c.username, c.chat_id FROM seller_customers sc "
                "JOIN customers c ON c.telegram_id = sc.customer_id "
                "WHERE sc.seller_id = ? AND sc.customer_id = ?", (sid, cust)).fetchone()
            if member is None:
                raise DomainError("Name a customer linked to this seller")
            if member["username"] is None or member["username"] != username:
                raise DomainError("Customer username is not current")
            code = self._new_code(conn)
            conn.execute(
                "INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, amount_nano, "
                "status, created_at, expires_at, telegram_chat_id, telegram_sync_pending) "
                "VALUES (?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?, 1)",
                (code, draft_id, sid, cust, username, amount, now,
                 db.add_seconds(now, ttl_seconds), member["chat_id"]))
            return self._order_dict(conn, code)

    def _new_code(self, conn: Any) -> str:
        for _ in range(CODE_ATTEMPTS):
            code = self._code_factory()
            if not isinstance(code, str) or not CODE_RE.match(code):
                raise RuntimeError("code factory produced an invalid order code")
            if conn.execute("SELECT 1 FROM orders WHERE code = ?", (code,)).fetchone() is None:
                return code
        raise RuntimeError("could not allocate a unique order code")

    @_locked
    def get_order(self, code: str, seller_id: int | None = None) -> dict[str, Any] | None:
        if not isinstance(code, str) or not CODE_RE.match(code):
            return None
        sid = None if seller_id is None else self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            row = conn.execute("SELECT seller_id FROM orders WHERE code = ?", (code,)).fetchone()
            if row is None or (sid is not None and row["seller_id"] != sid):
                return None
            self._expire_due(conn, self._now_ts(), code=code)
            return self._order_dict(conn, code)

    @_locked
    def cancel_order(self, seller_id: int, code: str) -> dict[str, Any]:
        sid = self._seller_id(seller_id)
        code = self._require_code(code)
        with self._tx.transaction() as conn:
            now = self._now_ts()
            row = conn.execute("SELECT status FROM orders WHERE code = ? AND seller_id = ?",
                               (code, sid)).fetchone()
            if row is None:
                raise DomainError("Unknown order")
            self._expire_due(conn, now, code=code)
            conn.execute(
                "UPDATE orders SET status = 'cancelled', cancelled_at = ?, telegram_sync_pending = 1 "
                "WHERE code = ? AND status IN ('pending','underpaid')", (now, code))
            return self._order_dict(conn, code)

    @_locked
    def expire_orders(self, seller_id: int | None = None) -> int:
        sid = None if seller_id is None else self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return self._expire_due(conn, self._now_ts(), seller_id=sid)

    # -- payments ---------------------------------------------------------

    @_locked
    def initialize_checkpoint(self, seller_id: int, checkpoint: Checkpoint) -> None:
        """Initial *empty* boundary without a live capture (mock/simulation provisioning).

        Schema v3 (M6D): records an immutable ``simulation_empty`` provisioning
        boundary and the null/null checkpoint in one transaction. An empty boundary
        excludes no history: the watcher must still reconcile every record from the
        account's zero predecessor. A non-empty initial checkpoint is refused here;
        it exists only through :meth:`provision_boundary` with the complete,
        acknowledged pre-boundary evidence. An identical re-initialisation is a no-op;
        an existing checkpoint is never replaced (also enforced by SQLite triggers).
        """
        sid = self._seller_id(seller_id)
        cp = _validate_checkpoint(checkpoint)
        with self._tx.transaction() as conn:
            seller = self._require_seller(conn, sid)
            row = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints WHERE seller_id = ?",
                               (sid,)).fetchone()
            if row is not None:
                if (row["tx_hash"], row["tx_lt"]) == (cp.tx_hash, cp.tx_lt):
                    return  # idempotent re-provisioning of the identical boundary
                raise DomainError("Checkpoint already initialised; it is never replaced")
            if cp.tx_hash is not None or cp.tx_lt is not None:
                raise DomainError("A non-empty initial checkpoint requires audited provisioning with complete "
                                  "pre-boundary evidence (provision-plan, then provision --confirm-boundary)")
            now = self._now_ts()
            try:
                self._insert_boundary(conn, sid, seller["wallet_address"], boundary.SIMULATION_EMPTY, None, (),
                                      boundary.build_disclosure([]), None, None, None, now)
                conn.execute("INSERT INTO watcher_checkpoints (seller_id, tx_hash, tx_lt, updated_at) "
                             "VALUES (?, NULL, NULL, ?)", (sid, now))
            except sqlite3.IntegrityError as exc:
                raise DomainError(f"Initial boundary refused: {exc}") from None

    def _insert_boundary(self, conn: Any, sid: int, receiver: str, kind: str, head: tuple[str, str] | None,
                         rows: tuple, disclosure: dict, provider: str | None, endpoint: str | None,
                         captured_at: str | None, now: str, plan_digest: str | None = None) -> int:
        manifest = history.canonical_text(boundary.manifest_rows(rows))
        record = boundary.boundary_record(
            seller_id=sid, receiver=receiver, kind=kind, head=head, row_count=len(rows), manifest_json=manifest,
            manifest_sha256=history.sha256_hex(manifest), disclosure_json=history.canonical_text(disclosure),
            positive_credit_rows=disclosure["positive_credit_rows"],
            positive_credit_nano=disclosure["positive_credit_nano"], provider=provider, endpoint=endpoint,
            captured_at=captured_at, committed_at=now, plan_digest_=plan_digest, source_version=db.SOURCE_VERSION,
            schema_version=db.BOUNDARY_SCHEMA_VERSION)
        names = list(boundary.BOUNDARY_COLUMNS) + ["boundary_digest"]
        cursor = conn.execute(
            f"INSERT INTO provisioning_boundary ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
            tuple(record[key] for key in boundary.BOUNDARY_COLUMNS) + (boundary.boundary_digest(record),))
        return cursor.lastrowid

    @_locked
    def provision_boundary(self, display_name: str, capture: "boundary.BoundaryCapture",
                           acknowledged_plan_digest: str, seller_id: int = 1, *,
                           audit: "provisioning_audit.OperatorContext | None" = None) -> dict[str, Any]:
        """One-time audited initial boundary (docs/39 §3) in ONE ``BEGIN IMMEDIATE`` transaction.

        The engine re-derives the capture from its own canonical bytes and refuses
        unless its plan digest equals ``acknowledged_plan_digest``. It then inserts
        the seller, the immutable ``provisioning_boundary`` (``captured_head`` or
        ``empty_account``), every pre-boundary evidence row in chain order and the
        initial checkpoint at exactly the boundary head, re-verifies every digest
        inside the transaction and commits. Refused unless the database is pristine
        (no seller, checkpoint, order, payment, batch or disposition; SQL-enforced).
        No assessment, disposition, payment or allocation is ever created for a
        pre-boundary row.
        """
        sid = self._seller_id(seller_id)
        if not isinstance(display_name, str):
            raise DomainError("Seller name must be text")
        name = " ".join(display_name.split())
        if not 1 <= len(name) <= 64 or not name.isprintable():
            raise DomainError("Seller name must be 1-64 printable characters")
        try:
            verified = boundary.verify_capture(capture)
        except boundary.CaptureRefused as exc:
            raise DomainError(f"Provisioning refused ({exc.reason_code}): {exc}") from None
        if not isinstance(acknowledged_plan_digest, str) or verified.plan_digest != acknowledged_plan_digest:
            raise DomainError("Provisioning refused (plan_mismatch): the captured history differs from the "
                              "acknowledged plan; run provision-plan again")
        receiver = canonical_raw_address(verified.receiver)
        try:
            with self._tx.transaction() as conn:
                if conn.execute("SELECT 1 FROM sellers").fetchone() is not None:
                    raise DomainError("Provisioning refused (not_pristine): the database already has a seller")
                now = self._now_ts()
                conn.execute("INSERT INTO sellers (id, display_name, network, wallet_address, created_at) "
                             "VALUES (?, ?, 'testnet', ?, ?)", (sid, name, receiver, now))
                self._insert_profile(conn, sid, db.MERCHANT_DEFAULT_TIMEZONE)
                self._fault("after_seller")
                boundary_id = self._insert_boundary(
                    conn, sid, receiver, verified.kind, verified.head, verified.rows, verified.disclosure,
                    verified.provider, verified.endpoint, verified.captured_at, now, verified.plan_digest)
                self._fault("after_boundary")
                for row in verified.rows:
                    conn.execute(
                        "INSERT INTO pre_boundary_evidence (boundary_id, receiving_account, position, tx_hash, "
                        "tx_lt, prev_tx_hash, prev_tx_lt, encoding_version, raw_json, raw_bytes, raw_sha256) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (boundary_id, receiver, row.position, row.tx_hash, row.tx_lt, row.prev_tx_hash,
                         row.prev_tx_lt, boundary.ENCODING_VERSION, row.raw_text, row.raw_bytes, row.raw_sha256))
                    self._fault("after_pre_boundary_evidence")
                head = verified.head or (None, None)
                conn.execute("INSERT INTO watcher_checkpoints (seller_id, tx_hash, tx_lt, updated_at) "
                             "VALUES (?, ?, ?, ?)", (sid, head[0], head[1], now))
                self._fault("after_provision_checkpoint")
                try:
                    boundary.verify_database(conn)
                except boundary.BoundaryIntegrityError as exc:
                    raise DomainError(f"Provisioning refused (verification_failed): {exc}") from None
                self._audit(conn, audit, sid)  # M12: same transaction as the boundary
                self._fault("before_provision_commit")
                summary = boundary.summary(conn, sid)
        except sqlite3.IntegrityError as exc:
            raise DomainError(f"Provisioning refused (schema_guard): {exc}") from None
        return summary

    # -- M11 (docs/84): additional audited testnet merchants --------------------

    #: The v3 creation guard that keeps a LIVE boundary to a pristine whole file. It is the only schema
    #: v6 rule that stops a second audited receiver; every per-seller key and invariant suffices.
    PRISTINE_TRIGGER = "provisioning_boundary_pristine"
    LIVE_KINDS = (boundary.CAPTURED_HEAD, boundary.EMPTY_ACCOUNT)
    #: Tables whose rows name a receiving account: a new merchant's wallet must appear in none.
    _ACCOUNT_TABLES = ("payments", "history_evidence", "history_window_observations", "history_batches",
                       "history_dispositions", "pre_boundary_evidence", "provisioning_boundary")

    @staticmethod
    def merchant_state_rows(conn: Any) -> list[list[Any]]:
        """Every merchant's identity, wallet and boundary record (the approval's database binding)."""
        rows = conn.execute(
            "SELECT s.id, s.network, s.wallet_address, b.kind, b.boundary_digest, u.unattested_digest "
            "FROM sellers s LEFT JOIN provisioning_boundary b ON b.seller_id = s.id "
            "LEFT JOIN legacy_unattested_boundary u ON u.seller_id = s.id ORDER BY s.id").fetchall()
        return [[r[0], r[1], r[2], r[3], r[4], r[5]] for r in rows]

    @classmethod
    def merchant_state_digest(cls, conn: Any) -> str:
        return history.digest_of({"state_version": "till-merchant-state.v1", "merchants": cls.merchant_state_rows(conn)})

    @classmethod
    def additional_merchant_problem(cls, conn: Any, receiver: str) -> tuple[str, str] | None:
        """``(code, message)`` if this database cannot take another audited testnet receiver, else None.

        Seller 1 is the bootstrap merchant (an audited live boundary, or the M6C legacy unattested
        disclosure). Every other existing merchant must have its own audited live boundary. A
        ``simulation_empty`` (mock) merchant anywhere refuses. The wallet must be unused everywhere."""
        state = cls.merchant_state_rows(conn)
        if not state or state[0][0] != 1:
            return "not_provisioned", "the database has no provisioned bootstrap merchant"
        for sid, network, wallet, kind, _digest, unattested in state:
            if network != boundary.NETWORK or wallet == SYNTHETIC_RECEIVER:
                return "not_testnet", "the database is not a verified testnet database"
            live = kind in cls.LIVE_KINDS
            if not (live or (sid == 1 and kind is None and unattested is not None)):
                return "not_testnet", "every existing merchant needs its audited testnet boundary"
            if conn.execute("SELECT 1 FROM watcher_checkpoints WHERE seller_id = ?", (sid,)).fetchone() is None:
                return "not_testnet", "every existing merchant needs its verified checkpoint"
        if conn.execute("SELECT 1 FROM sellers WHERE wallet_address = ?", (receiver,)).fetchone() is not None:
            return "wallet_in_use", merchants.MSG_WALLET_IN_USE
        for table in cls._ACCOUNT_TABLES:
            if conn.execute(f"SELECT 1 FROM {table} WHERE receiving_account = ? LIMIT 1", (receiver,)).fetchone():
                return "wallet_in_use", merchants.MSG_WALLET_IN_USE
        return None

    @staticmethod
    def _schema_objects(conn: Any) -> list[tuple]:
        return [tuple(r) for r in conn.execute("SELECT type, name, tbl_name, sql FROM sqlite_master "
                                               "ORDER BY type, name")]

    def _canonical_pristine_sql(self) -> str:
        for statement in db._statements(db.BOUNDARY_SCHEMA_PATH.read_text(encoding="utf-8")):
            if re.match(rf"CREATE\s+TRIGGER\s+{self.PRISTINE_TRIGGER}\b", statement):
                return statement[:-1].rstrip() if statement.endswith(";") else statement
        raise db.SchemaError("v3 pristine guard is missing from the schema script")

    @_locked
    def provision_additional_merchant(self, display_name: object, timezone_name: object,
                                      capture: "boundary.BoundaryCapture", acknowledged_plan_digest: str, *,
                                      expected_state: str, key_hash: str | None = None,
                                      audit: "provisioning_audit.OperatorContext | None" = None) -> dict[str, Any]:
        """Add one audited testnet merchant to an existing verified testnet database (docs/84) in ONE
        ``BEGIN IMMEDIATE`` transaction: seller, active profile (validated name and IANA zone), optional
        console-key hash, the immutable live ``provisioning_boundary`` with every pre-boundary evidence
        row in chain order, and the checkpoint at exactly the boundary head.

        Refused, with every row untouched, unless the capture re-derives to ``acknowledged_plan_digest``,
        its kind is ``captured_head`` or ``empty_account``, the database state still equals
        ``expected_state`` (what the operator approved), and :meth:`additional_merchant_problem` finds
        nothing. Inside the transaction the v3 pristine guard (whole-file scope for live kinds) is
        replaced for exactly the one boundary INSERT and restored byte-identically; the complete schema
        object list is compared before commit, and the boundary, evidence and checkpoint triggers stay in
        force throughout. The checks the guard makes per seller hold trivially for the seller created in
        this transaction; the whole-file condition is replaced by the checks above."""
        name = merchants.validate_display_name(display_name)
        merchants.refuse_secret_like(name)
        tz_name = merchants.validate_timezone(timezone_name)
        if key_hash is not None and (not isinstance(key_hash, str) or not re.fullmatch(r"[0-9a-f]{64}", key_hash)):
            raise ValueError("key_hash must be SHA-256 hex")
        try:
            verified = boundary.verify_capture(capture)
        except boundary.CaptureRefused as exc:
            raise DomainError(f"Provisioning refused ({exc.reason_code}): {exc}") from None
        if verified.kind not in self.LIVE_KINDS:
            raise DomainError("Provisioning refused (capture_invalid): an audited testnet capture is required")
        if not isinstance(acknowledged_plan_digest, str) or verified.plan_digest != acknowledged_plan_digest:
            raise DomainError("Provisioning refused (plan_mismatch): the captured history differs from the "
                              "acknowledged plan; run merchant-plan again")
        receiver = canonical_raw_address(verified.receiver)
        canonical_sql = self._canonical_pristine_sql()
        try:
            with self._tx.transaction() as conn:
                if self.merchant_state_digest(conn) != expected_state:
                    raise DomainError("Provisioning refused (state_changed): merchants changed since the plan "
                                      "was approved; run merchant-plan again")
                problem = self.additional_merchant_problem(conn, receiver)
                if problem is not None:
                    if problem[0] == "wallet_in_use":
                        raise merchants.MerchantError("wallet_in_use", merchants.MSG_WALLET_IN_USE, 409)
                    raise DomainError(f"Provisioning refused ({problem[0]}): {problem[1]}")
                stored = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'trigger' AND name = ?",
                                      (self.PRISTINE_TRIGGER,)).fetchone()
                if stored is None or stored[0] != canonical_sql:
                    raise DomainError("Provisioning refused (schema_guard): the pristine guard is not the "
                                      "released v3 definition")
                before = self._schema_objects(conn)
                sid = conn.execute("SELECT COALESCE(MAX(id), 0) + 1 FROM sellers").fetchone()[0]
                now = self._now_ts()
                conn.execute("INSERT INTO sellers (id, display_name, network, wallet_address, created_at) "
                             "VALUES (?, ?, 'testnet', ?, ?)", (sid, name, receiver, now))
                self._insert_profile(conn, sid, tz_name)
                if key_hash is not None:
                    conn.execute("INSERT INTO merchant_credentials (seller_id, key_hash, created_at) "
                                 "VALUES (?, ?, ?)", (sid, key_hash, now))
                self._fault("after_merchant_seller")
                conn.execute(f"DROP TRIGGER {self.PRISTINE_TRIGGER}")
                try:
                    boundary_id = self._insert_boundary(
                        conn, sid, receiver, verified.kind, verified.head, verified.rows, verified.disclosure,
                        verified.provider, verified.endpoint, verified.captured_at, now, verified.plan_digest)
                finally:
                    # Restored even when the INSERT fails (the whole transaction then rolls back anyway).
                    conn.execute(canonical_sql)
                if self._schema_objects(conn) != before:
                    raise DomainError("Provisioning refused (schema_guard): schema objects changed")
                self._fault("after_merchant_boundary")
                for row in verified.rows:
                    conn.execute(
                        "INSERT INTO pre_boundary_evidence (boundary_id, receiving_account, position, tx_hash, "
                        "tx_lt, prev_tx_hash, prev_tx_lt, encoding_version, raw_json, raw_bytes, raw_sha256) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (boundary_id, receiver, row.position, row.tx_hash, row.tx_lt, row.prev_tx_hash,
                         row.prev_tx_lt, boundary.ENCODING_VERSION, row.raw_text, row.raw_bytes, row.raw_sha256))
                    self._fault("after_merchant_evidence")
                head = verified.head or (None, None)
                conn.execute("INSERT INTO watcher_checkpoints (seller_id, tx_hash, tx_lt, updated_at) "
                             "VALUES (?, ?, ?, ?)", (sid, head[0], head[1], now))
                self._fault("after_merchant_checkpoint")
                self._audit(conn, audit, sid)  # M12: same transaction as the merchant
                try:
                    db.verify_current(conn)
                except db.SchemaError as exc:
                    raise DomainError(f"Provisioning refused (verification_failed): {exc}") from None
                self._fault("before_merchant_commit")
                return {"merchant": self._merchant(conn, sid), "boundary": boundary.summary(conn, sid)}
        except sqlite3.IntegrityError as exc:
            raise DomainError(f"Provisioning refused (schema_guard): {exc}") from None

    @classmethod
    def receiver_problem_in(cls, conn: Any, sid: int) -> str | None:
        """:meth:`live_receiver_problem` over any connection (read-only diagnostics use it too)."""
        seller = conn.execute("SELECT network, wallet_address FROM sellers WHERE id = ?", (sid,)).fetchone()
        if seller is None:
            return "unknown merchant"
        if seller["network"] != boundary.NETWORK or seller["wallet_address"] == SYNTHETIC_RECEIVER:
            return "receiver is simulated or not on testnet"
        b = conn.execute("SELECT * FROM provisioning_boundary WHERE seller_id = ?", (sid,)).fetchone()
        if b is None:
            return "no audited provisioning boundary"
        if b["kind"] not in cls.LIVE_KINDS:
            return "boundary is simulated, not audited"
        if b["receiving_account"] != seller["wallet_address"] or b["network"] != seller["network"]:
            return "boundary does not match the receiver"
        if b["boundary_digest"] != boundary.boundary_digest({k: b[k] for k in boundary.BOUNDARY_COLUMNS}):
            return "boundary digest does not verify"
        evidence = conn.execute("SELECT count(*) FROM pre_boundary_evidence WHERE boundary_id = ?",
                                (b["id"],)).fetchone()[0]
        if evidence != b["row_count"]:
            return "boundary evidence is incomplete"
        if conn.execute("SELECT 1 FROM watcher_checkpoints WHERE seller_id = ?", (sid,)).fetchone() is None:
            return "no verified checkpoint"
        return None

    @_locked
    def live_receiver_problem(self, seller_id: int) -> str | None:
        """None when this merchant's immutable receiver is backed by its own audited live boundary and
        checkpoint (recomputed digest); otherwise a short reason. Used before a testnet watcher polls."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return self.receiver_problem_in(conn, sid)

    AUDITED, LEGACY_UNATTESTED, UNVERIFIED = "audited", "legacy_unattested", "unverified"

    @classmethod
    def audit_state_in(cls, conn: Any, sid: int) -> str:
        """:meth:`receiver_audit_state` over any connection (read-only diagnostics use it too)."""
        if cls.receiver_problem_in(conn, sid) is None:
            return cls.AUDITED
        legacy = conn.execute(
            "SELECT 1 FROM legacy_unattested_boundary u JOIN sellers s ON s.id = u.seller_id "
            "WHERE u.seller_id = ? AND u.receiving_account = s.wallet_address", (sid,)).fetchone()
        checkpoint = conn.execute("SELECT 1 FROM watcher_checkpoints WHERE seller_id = ?", (sid,)).fetchone()
        return cls.LEGACY_UNATTESTED if legacy is not None and checkpoint is not None else cls.UNVERIFIED

    @_locked
    def receiver_audit_state(self, seller_id: int) -> str:
        """``audited`` (own verified live boundary), ``legacy_unattested`` (the M6C seller-1 disclosure:
        a checkpoint without any captured pre-Till history) or ``unverified`` (simulated, missing or
        inconsistent). Truthful per merchant; never inherited from seller 1 or the configuration."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return self.audit_state_in(conn, sid)

    # -- M12 (docs/88 §3.A): persistent provisioning audit ----------------------

    def _audit(self, conn: Any, audit: "provisioning_audit.OperatorContext | None", sid: int,
               verification: str | None = None) -> None:
        """Append the audit row of ``audit`` (if any) inside the caller's open transaction."""
        if audit is None:
            return
        if not isinstance(audit, provisioning_audit.OperatorContext):
            raise TypeError("audit must be a provisioning_audit.OperatorContext")
        provisioning_audit.append(conn, audit, seller_id=sid,
                                  verification=verification or self.audit_state_in(conn, sid),
                                  recorded_at=self._now_ts(), source_version=db.SOURCE_VERSION)
        self._fault("after_provisioning_audit")

    @_locked
    def record_provisioning_refusal(self, seller_id: int, audit: "provisioning_audit.OperatorContext",
                                    reason: str) -> dict[str, Any]:
        """Record one refused operator attempt (``refused:<reason>``) in its own transaction. Only for the
        refusals documented in :mod:`app.provisioning_audit` (database verified and open read-write)."""
        sid = self._seller_id(seller_id)
        verification = provisioning_audit.refused(reason)
        with self._tx.transaction() as conn:
            self._merchant(conn, sid)
            self._audit(conn, audit, sid, verification)
            return provisioning_audit.list_records(conn)[-1]

    @_locked
    def provisioning_audit(self, seller_id: int | None = None) -> list[dict[str, Any]]:
        """Read-only list of provisioning audit rows (no secrets exist in them)."""
        sid = None if seller_id is None else self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return provisioning_audit.list_records(conn, sid)

    @_locked
    def boundary_summary(self, seller_id: int) -> dict[str, Any] | None:
        """Redacted provisioning-boundary summary (no raw evidence) for authenticated diagnostics."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            return boundary.summary(conn, sid)

    @_locked
    def get_checkpoint(self, seller_id: int) -> Checkpoint | None:
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            row = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints WHERE seller_id = ?",
                               (sid,)).fetchone()
            return None if row is None else Checkpoint(row["tx_hash"], row["tx_lt"])

    @_locked
    def process_batch(self, seller_id: int, payments: Sequence[PaymentObservation],
                      checkpoint: Checkpoint | None = None) -> list[dict[str, Any]]:
        """Atomically record, deduplicate and allocate a complete oldest-first batch.

        Any invalid member (or checkpoint) raises ``DomainError`` and rolls back every
        insert, allocation and transition of the batch. Since schema v2 (M6B) this
        payment-only interface never advances the checkpoint: ``checkpoint`` may only
        restate the stored boundary; any change requires
        :meth:`commit_verified_history_batch` (also enforced by an SQLite trigger).
        """
        sid = self._seller_id(seller_id)
        if isinstance(payments, (str, bytes)) or not isinstance(payments, Iterable):
            raise DomainError("payments must be a sequence")
        observations = [_validate_observation(p, i) for i, p in enumerate(payments)]
        new_cp = None if checkpoint is None else _validate_checkpoint(checkpoint)
        with self._tx.transaction() as conn:
            seller = self._require_seller(conn, sid)
            now = self._now_ts()
            for i, obs in enumerate(observations):
                if obs.receiving_account != seller["wallet_address"]:
                    raise DomainError(f"payment[{i}]: receiving account is not this seller's receiver")
            stored = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints WHERE seller_id = ?",
                                  (sid,)).fetchone()
            old_lt = None if stored is None or stored["tx_lt"] is None else int(stored["tx_lt"])
            self._check_batch_order(observations, new_cp)
            if new_cp is not None:
                self._check_checkpoint_advance(stored, new_cp, observations)
                if (stored["tx_hash"], stored["tx_lt"]) != (new_cp.tx_hash, new_cp.tx_lt):
                    # docs/34 §6: no payment-only checkpoint advancement (SQL-enforced too).
                    raise DomainError("Checkpoint advancement requires a verified complete history batch")
            # Conservative rule: expire by processing time before any allocation.
            self._expire_due(conn, now, seller_id=sid)
            results = [self._record(conn, sid, obs, i, now, old_lt) for i, obs in enumerate(observations)]
            return results

    @staticmethod
    def _check_batch_order(observations: list[_Observation], new_cp: Checkpoint | None) -> None:
        seen: set[str] = set()
        previous: int | None = None
        for i, obs in enumerate(observations):
            if obs.tx_hash in seen:
                continue  # in-batch repeat; identity consistency checked on record
            seen.add(obs.tx_hash)
            if previous is not None and obs.lt <= previous:
                raise DomainError(f"payment[{i}]: batch must be strictly oldest first")
            previous = obs.lt
            if new_cp is not None and (new_cp.tx_lt is None or obs.lt > int(new_cp.tx_lt)):
                raise DomainError(f"payment[{i}]: beyond the captured head checkpoint")

    @staticmethod
    def _check_checkpoint_advance(stored: Any, new_cp: Checkpoint, observations: list[_Observation]) -> None:
        if stored is None:
            raise DomainError("Watcher checkpoint is not initialised")
        if stored["tx_lt"] is None:
            return  # empty-history boundary: any verified head (or still empty) is an advance
        if new_cp.tx_lt is None:
            raise DomainError("Checkpoint cannot be reset to empty history")
        old_lt, lt = int(stored["tx_lt"]), int(new_cp.tx_lt)
        if lt < old_lt:
            raise DomainError("Checkpoint cannot move backwards")
        if lt == old_lt and new_cp.tx_hash != stored["tx_hash"]:
            raise DomainError("Checkpoint hash conflicts with stored boundary")

    def _record(self, conn: Any, sid: int, obs: _Observation, index: int, now: str,
                old_lt: int | None, *, chain_time_verified: bool = False) -> dict[str, Any]:
        prefix = f"payment[{index}]: "
        existing = conn.execute(
            "SELECT * FROM payments WHERE network = ? AND receiving_account = ? AND tx_hash = ?",
            (obs.network, obs.receiving_account, obs.tx_hash)).fetchone()
        if existing is not None:
            if (existing["tx_lt"], existing["chain_time"], existing["amount_nano"], existing["comment"],
                    existing["seller_id"]) != (obs.tx_lt, obs.chain_time, obs.amount_nano, obs.comment, sid):
                raise DomainError(prefix + "conflicts with previously recorded transaction identity")
            return self._serialize_payment(existing)  # previously recorded identity: no-op
        if conn.execute("SELECT 1 FROM payments WHERE network = ? AND receiving_account = ? AND tx_lt = ?",
                        (obs.network, obs.receiving_account, obs.tx_lt)).fetchone():
            raise DomainError(prefix + "logical time already recorded for a different hash")
        if old_lt is not None and obs.lt <= old_lt:
            raise DomainError(prefix + "unrecorded transaction at or before the stored checkpoint")

        classification, referenced, order, delayed = self._classify(
            conn, sid, obs, now, chain_time_verified=chain_time_verified)
        outcome = None
        if delayed:
            # docs/42 §5: an immutable delayed-confirmation record precedes the ledger row
            # (schema v4 triggers require it for an allocation to an expired order).
            before = self._received(conn, order["code"])
            outcome = "paid" if before + obs.amount_nano >= order["amount_nano"] else "partial"
            conn.execute(
                "INSERT INTO delayed_confirmations (network, seller_id, receiving_account, order_code, tx_hash, "
                "tx_lt, amount_nano, chain_time, order_created_at, order_expires_at, processed_at, "
                "received_before_nano, outcome, rule_version, grace_seconds) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (obs.network, sid, obs.receiving_account, order["code"], obs.tx_hash, obs.tx_lt, obs.amount_nano,
                 obs.chain_time, order["created_at"], order["expires_at"], now, str(before), outcome,
                 db.RECONCILIATION_RULE_VERSION, RECONCILIATION_GRACE_SECONDS))
            self._fault("after_delayed_confirmation")
        cursor = conn.execute(
            "INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
            "observed_at, amount_nano, comment, order_code, referenced_code, classification) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (obs.network, sid, obs.receiving_account, obs.tx_hash, obs.tx_lt, obs.chain_time, now,
             obs.amount_nano, obs.comment, referenced if classification == "allocated" else None,
             referenced, classification))
        self._fault("after_payment")
        if delayed:
            if outcome == "paid":
                conn.execute("UPDATE orders SET status = 'paid', paid_at = ?, telegram_sync_pending = 1 "
                             "WHERE code = ? AND status = 'expired'", (now, order["code"]))
            else:
                # Partial delayed allocation: the order stays expired (no reopenable state);
                # the customer message is re-rendered with the retained partial funds.
                conn.execute("UPDATE orders SET telegram_sync_pending = 1 WHERE code = ?", (order["code"],))
            self._fault("after_order")
        elif order is not None:
            received = self._received(conn, order["code"])
            if received >= order["amount_nano"]:
                conn.execute("UPDATE orders SET status = 'paid', paid_at = ?, telegram_sync_pending = 1 "
                             "WHERE code = ?", (now, order["code"]))
            else:
                conn.execute("UPDATE orders SET status = 'underpaid', telegram_sync_pending = 1 "
                             "WHERE code = ?", (order["code"],))
            self._fault("after_order")
        return self._serialize_payment(
            conn.execute("SELECT * FROM payments WHERE id = ?", (cursor.lastrowid,)).fetchone())

    @staticmethod
    def _classify(conn: Any, sid: int, obs: _Observation, now: str, *,
                  chain_time_verified: bool = False) -> tuple[str, str | None, Any, bool]:
        """Return ``(classification, referenced_code, order_to_allocate, delayed)``.

        ``delayed`` marks the docs/42 §5 chain-time reconciliation of an expired order.
        It is only possible with ``chain_time_verified`` (the verified history path).
        """
        code = extract_code(obs.comment)
        if code is None:
            return "invalid_comment", None, None, False
        order = conn.execute("SELECT * FROM orders WHERE code = ?", (code,)).fetchone()
        if order is None or order["seller_id"] != sid:
            return "unknown_code", code, None, False
        if obs.chain_time < order["created_at"]:
            return "predates_order", code, None, False
        if order["status"] == "paid":
            return "after_paid", code, None, False
        if order["status"] == "cancelled":
            return "late", code, None, False  # cancelled orders are never reopened or settled
        if order["status"] == "expired":
            if (chain_time_verified and obs.chain_time < order["expires_at"]
                    and now <= db.add_seconds(order["expires_at"], RECONCILIATION_GRACE_SECONDS)):
                return "allocated", code, order, True
            return "late", code, None, False
        return "allocated", code, order, False

    # -- audited history (M6B, docs/34) -------------------------------------

    def _fault(self, stage: str) -> None:
        hook = self._history_fault
        if hook is not None:
            hook(stage)

    @_locked
    def commit_verified_history_batch(self, window: "history.HistoryWindow") -> dict[str, Any]:
        """Atomically commit a complete, continuous, fully assessed history window.

        The engine itself re-encodes every row, runs the approved deterministic
        profile validators on the retained canonical bytes and validates the
        complete ordered manifest from the stored checkpoint to the captured head.
        In ONE transaction it compares the expected checkpoint, records evidence,
        eligible assessments, the batch manifest, every disposition, payment ledger
        entries/allocations/order transitions (existing rules, processing-time
        expiry first) and advances the checkpoint exactly to the head.

        * identical replay of a committed batch: no-op (``status = "replay"``);
        * changed checkpoint: :class:`history.StaleHistoryBatch` (recollect);
        * any blocked record, continuity/limit problem: blocked evidence and
          assessments are retained in a separate append-only audit transaction,
          then :class:`history.HistoryBlocked` is raised (nothing financial moves);
        * identity/financial-fact conflicts are retained likewise, then
          :class:`history.HistoryIntegrityError` (non-transient; latched).
        """
        window = journal.validate_window(window)
        sid = self._seller_id(window.seller_id)
        with self._tx.transaction() as conn:
            receiver = self._require_seller(conn, sid)["wallet_address"]
        prepared = journal.prepare(window, receiver, self._registry)
        window.ensure_active()
        failure: Exception | None = None
        with self._tx.transaction() as conn:
            stored = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints WHERE seller_id = ?",
                                  (sid,)).fetchone()
            if stored is None:
                raise DomainError("Watcher checkpoint is not initialised")
            clean = not prepared.problems and not prepared.blocked_rows
            manifest = journal.batch_manifest(window, receiver, prepared) if clean and prepared.rows else None
            manifest_sha = history.digest_of(manifest) if manifest is not None else None
            if (stored["tx_hash"], stored["tx_lt"]) != (window.expected.tx_hash, window.expected.tx_lt):
                if manifest_sha is not None and journal.batch_exists(conn, sid, manifest_sha):
                    return {"status": "replay", "batch_id": None, "payments": [], "non_credit": 0}
                raise history.StaleHistoryBatch("history window is stale: the stored checkpoint changed")
            conflicts = journal.find_conflicts(conn, receiver, prepared)
            now = self._now_ts()
            window.ensure_active()
            if clean and not conflicts:
                if self._storable_anchor(conn, receiver, prepared.anchor):
                    journal.store_evidence(conn, sid, receiver, window.source, prepared.anchor, now)
                if not prepared.rows:
                    return {"status": "noop", "batch_id": None, "payments": [], "non_credit": 0}
                return self._commit_history(conn, sid, receiver, window, prepared, manifest, manifest_sha, now)
            failure = self._store_blocked(conn, sid, receiver, window, prepared, conflicts, now)
        raise failure

    @staticmethod
    def _storable_anchor(conn: Any, receiver: str, anchor: Any) -> bool:
        """A refetched checkpoint record is journal evidence unless it is pre-boundary history
        (the boundary head itself is retained only as immutable pre-boundary evidence)."""
        return anchor is not None and not journal.is_pre_boundary(conn, receiver, anchor.identity)

    def _store_blocked(self, conn: Any, sid: int, receiver: str, window: "history.HistoryWindow",
                       prepared: "journal.Prepared", conflicts: list, now: str) -> Exception:
        """Append blocked evidence/assessments/observation; return the error to raise."""
        entries = []
        evidence_ids: list[int] = []
        storable = not any(code.startswith("evidence_") for code, _ in prepared.problems)
        first_blocked: tuple[Any, int | None] | None = None
        for item in prepared.rows:
            evidence_id = None
            # Pre-boundary history is never journal evidence (M6D; SQL-enforced too).
            if storable and item.evidence.raw_text is not None \
                    and not journal.is_pre_boundary(conn, receiver, item.evidence.identity):
                evidence_id = journal.store_evidence(conn, sid, receiver, window.source, item.evidence, now)
                self._fault("after_evidence")
                journal.store_assessment(conn, evidence_id, item.evidence, item.assessment, self._approvals, now)
                evidence_ids.append(evidence_id)
            if first_blocked is None and item.assessment.verdict != "eligible":
                first_blocked = (item, evidence_id)
            entries.append(journal.manifest_entry(item.index, item.evidence, item.assessment))
        if storable and self._storable_anchor(conn, receiver, prepared.anchor):
            journal.store_evidence(conn, sid, receiver, window.source, prepared.anchor, now)
        if conflicts:
            code, text = conflicts[0]
            journal.store_observation(conn, sid, receiver, window.expected, code,
                                      "; ".join(t for _, t in conflicts)[:300], entries, now)
            return history.HistoryIntegrityError(f"history integrity conflict ({code}): {text}", reason_code=code)
        if prepared.problems:
            code, text = prepared.problems[0]
            journal.store_observation(conn, sid, receiver, window.expected, code, text, entries, now)
            prefix = ("history evidence limit exceeded" if code.startswith("evidence_")
                      else "history continuity unverified")
            return history.HistoryBlocked(f"{prefix} ({code}): {text}", reason_code=code,
                                          evidence_ids=tuple(evidence_ids))
        item, evidence_id = first_blocked
        identity = item.evidence.identity or ("unknown", "unknown")
        journal.store_observation(conn, sid, receiver, window.expected, item.assessment.reason_code,
                                  item.assessment.explanation, entries, now)
        return history.HistoryBlocked(
            f"unsupported transaction lt {identity[1]} hash {identity[0]}: {item.assessment.explanation} "
            f"[{item.assessment.reason_code}; evidence {evidence_id}]",
            reason_code=item.assessment.reason_code, evidence_ids=tuple(evidence_ids))

    def _commit_history(self, conn: Any, sid: int, receiver: str, window: "history.HistoryWindow",
                        prepared: "journal.Prepared", manifest: dict, manifest_sha: str,
                        now: str) -> dict[str, Any]:
        window.ensure_active()
        self._expire_due(conn, now, seller_id=sid)  # processing-time expiry before allocation
        stored_ids = []
        for item in prepared.rows:
            window.ensure_active()
            evidence_id = journal.store_evidence(conn, sid, receiver, window.source, item.evidence, now)
            self._fault("after_evidence")
            assessment_id = journal.store_assessment(conn, evidence_id, item.evidence, item.assessment,
                                                     self._approvals, now)
            self._fault("after_assessment")
            stored_ids.append((evidence_id, assessment_id))
        if self._storable_anchor(conn, receiver, prepared.anchor):
            journal.store_evidence(conn, sid, receiver, window.source, prepared.anchor, now)
        cursor = conn.execute(
            "INSERT INTO history_batches (network, seller_id, receiving_account, expected_tx_hash, expected_tx_lt, "
            "head_tx_hash, head_tx_lt, member_count, aggregate_bytes, assessor_version, manifest_json, "
            "manifest_sha256, committed_at) VALUES ('testnet', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (sid, receiver, window.expected.tx_hash, window.expected.tx_lt, window.head.tx_hash, window.head.tx_lt,
             len(prepared.rows), prepared.aggregate_bytes, history.ASSESSOR_VERSION,
             history.canonical_text(manifest), manifest_sha, now))
        batch_id = cursor.lastrowid
        self._fault("after_batch")
        old_lt = None if window.expected.tx_lt is None else int(window.expected.tx_lt)
        results: list[dict[str, Any]] = []
        non_credit = 0
        for position, (item, (evidence_id, assessment_id)) in enumerate(zip(prepared.rows, stored_ids)):
            window.ensure_active()
            assessment = item.assessment
            payment_id = None
            if assessment.kind == history.PAYMENT_RECORDED:
                obs = _validate_observation(assessment.payment, position)
                if obs.receiving_account != receiver or obs.amount_nano != assessment.value_nano:
                    raise history.HistoryIntegrityError("payment assessment does not match its evidence")
                try:
                    # Chain time here comes from the engine's own re-encoded evidence row.
                    payment = self._record(conn, sid, obs, position, now, old_lt, chain_time_verified=True)
                except DomainError as exc:
                    raise history.HistoryIntegrityError(f"ledger conflict: {exc}") from None
                payment_id = payment["id"]
                results.append(payment)
            else:
                non_credit += 1
            identity, predecessor = item.evidence.identity, item.evidence.predecessor
            conn.execute(
                "INSERT INTO history_dispositions (network, seller_id, receiving_account, tx_hash, tx_lt, "
                "prev_tx_hash, prev_tx_lt, evidence_id, assessment_id, batch_id, batch_position, kind, "
                "incoming_value_nano, payment_id, reason_code, profile_approval_id, created_at) "
                "VALUES ('testnet', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (sid, receiver, identity[0], identity[1], predecessor[0], predecessor[1], evidence_id,
                 assessment_id, batch_id, position, assessment.kind, str(assessment.value_nano), payment_id,
                 assessment.reason_code, self._approvals[(assessment.profile.profile_id,
                                                          assessment.profile.version)], now))
            self._fault("after_disposition")
        window.ensure_active()
        conn.execute("UPDATE watcher_checkpoints SET tx_hash = ?, tx_lt = ?, updated_at = ? WHERE seller_id = ?",
                     (window.head.tx_hash, window.head.tx_lt, now, sid))
        self._fault("after_checkpoint")
        window.ensure_active()
        return {"status": "committed", "batch_id": batch_id, "payments": results, "non_credit": non_credit}

    @_locked
    def record_history_observation(self, seller_id: int, expected: Checkpoint, reason_code: str,
                                   explanation: str, rows: Sequence[Any],
                                   source: "history.HistorySource") -> int:
        """Retain bounded evidence for a window that failed collection (gap/continuity).

        Append-only and deduplicated; never a disposition, payment or checkpoint
        change. Synthesizes no identity for a missing record.
        """
        sid = self._seller_id(seller_id)
        expected = _validate_checkpoint(expected)
        if not isinstance(reason_code, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", reason_code):
            raise DomainError("invalid observation reason code")
        if not isinstance(source, history.HistorySource):
            raise DomainError("history source must be a HistorySource")
        source.validate()
        rows = list(rows)[:journal.MAX_WINDOW_ROWS]
        with self._tx.transaction() as conn:
            receiver = self._require_seller(conn, sid)["wallet_address"]
            now = self._now_ts()
            entries = []
            total = 0
            for index, row in enumerate(rows):
                evidence = history.build_evidence(row, source, receiver)
                total += evidence.raw_bytes
                if evidence.raw_text is not None and total <= history.MAX_BATCH_BYTES \
                        and not journal.is_pre_boundary(conn, receiver, evidence.identity):
                    journal.store_evidence(conn, sid, receiver, source, evidence, now)
                entries.append(journal.manifest_entry(index, evidence, None))
            return journal.store_observation(conn, sid, receiver, expected, reason_code,
                                             history._bounded(explanation), entries, now)

    @_locked
    def history_audit_summary(self, seller_id: int) -> dict[str, Any]:
        """Read-only, redacted journal summary (no raw evidence, no customer data)."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            return journal.audit_summary(conn, sid)

    @_locked
    def list_payments(self, seller_id: int) -> list[dict[str, Any]]:
        """Immutable ledger rows; ``allocation_correction_id`` references a docs/43 correction."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            result = []
            for r in conn.execute("SELECT p.*, k.id AS correction_id FROM payments p LEFT JOIN "
                                  "allocation_corrections k ON k.payment_id = p.id WHERE p.seller_id = ? "
                                  "ORDER BY p.id", (sid,)):
                item = self._serialize_payment(r)
                item["allocation_correction_id"] = r["correction_id"]
                result.append(item)
            return result

    # -- seller views -----------------------------------------------------

    def _today(self, conn: Any, sid: int, now: datetime) -> dict[str, Any]:
        tz_name, tz = merchant_zone(conn, sid)
        business_date, start, end = _business_bounds(now, tz)
        amounts = [r[0] for r in conn.execute(
            "SELECT amount_nano FROM orders WHERE seller_id = ? AND status = 'paid' "
            "AND paid_at >= ? AND paid_at < ?", (sid, start, end))]
        return {
            "business_date": business_date.isoformat(),
            "timezone": tz_name,
            "count": len(amounts),
            "total_nano": str(sum(amounts)),
        }

    @_locked
    def today(self, seller_id: int) -> dict[str, Any]:
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            return self._today(conn, sid, db.parse_ts(self._now_ts()))

    @_locked
    def snapshot(self, seller_id: int) -> dict[str, Any]:
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            seller = self._require_seller(conn, sid)
            now_ts = self._now_ts()
            now = db.parse_ts(now_ts)
            self._expire_due(conn, now_ts, seller_id=sid)
            tz_name, tz = merchant_zone(conn, sid)
            business_date, start, end = _business_bounds(now, tz)
            received = self._received_map(conn, sid)

            open_rows = conn.execute(
                "SELECT * FROM orders WHERE seller_id = ? AND status IN ('pending','underpaid') "
                "ORDER BY created_at DESC, code ASC", (sid,)).fetchall()
            terminal_rows = conn.execute(
                "SELECT * FROM orders WHERE seller_id = :sid AND ("
                " (status = 'paid' AND paid_at >= :start AND paid_at < :end) OR"
                " (status = 'cancelled' AND cancelled_at >= :start AND cancelled_at < :end) OR"
                " (status = 'expired' AND expires_at >= :start AND expires_at < :end))",
                {"sid": sid, "start": start, "end": end}).fetchall()
            terminal_rows.sort(key=lambda r: r["code"])
            terminal_rows.sort(key=lambda r: self._terminal_at(r), reverse=True)
            # A late receipt resolved by an audited allocation correction (docs/43) is no
            # longer an active problem; the payment keeps its original classification.
            payment_rows = conn.execute(
                "SELECT * FROM payments p WHERE seller_id = ? AND classification <> 'allocated' "
                "AND observed_at >= ? AND observed_at < ? "
                "AND NOT EXISTS (SELECT 1 FROM allocation_corrections k WHERE k.payment_id = p.id) "
                "ORDER BY observed_at DESC, id DESC",
                (sid, start, end)).fetchall()
            partial_rows = [r for r in terminal_rows
                            if r["status"] in ("expired", "cancelled") and received.get(r["code"], 0) > 0]
            error_rows = conn.execute(
                "SELECT * FROM orders WHERE seller_id = ? AND telegram_error IS NOT NULL "
                "ORDER BY created_at DESC, code ASC", (sid,)).fetchall()

            codes = [r["code"] for r in open_rows] + [r["code"] for r in terminal_rows]
            codes += [r["referenced_code"] for r in payment_rows if r["referenced_code"]]
            codes += [r["code"] for r in error_rows]
            refs = display_refs(codes)

            def order(row: Any) -> dict[str, Any]:
                return self._serialize_order(row, received.get(row["code"], 0), refs[row["code"]])

            problems: list[dict[str, Any]] = []
            for r in payment_rows:
                ref_code = r["referenced_code"]
                problems.append({
                    "kind": r["classification"],
                    "payment_id": r["id"],
                    "referenced_code": ref_code,
                    "display_ref": refs[ref_code] if ref_code else None,
                    "amount_nano": str(r["amount_nano"]),
                    "observed_at": r["observed_at"],
                })
            for r in partial_rows:
                problems.append({
                    "kind": "partial_closed",
                    "code": r["code"],
                    "display_ref": refs[r["code"]],
                    "status": r["status"],
                    "amount_nano": str(r["amount_nano"]),
                    "received_nano": str(received.get(r["code"], 0)),
                    "terminal_at": self._terminal_at(r),
                })
            for r in error_rows:
                problems.append({
                    "kind": "delivery_error",
                    "code": r["code"],
                    "display_ref": refs[r["code"]],
                    "message": r["telegram_error"],
                })
            today = self._today(conn, sid, now)
            return {
                "type": "snapshot",
                "server_time": now_ts,
                "business_date": business_date.isoformat(),
                "timezone": tz_name,
                "today": {"count": today["count"], "total_nano": today["total_nano"]},
                "open_orders": [order(r) for r in open_rows],
                "recent_terminal_orders": [order(r) for r in terminal_rows],
                "problems": problems,
                "simulation": seller["wallet_address"] == SYNTHETIC_RECEIVER,
            }

    # -- Telegram notification state ----------------------------------------

    @_locked
    def pending_notifications(self, seller_id: int) -> list[dict[str, Any]]:
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            self._expire_due(conn, self._now_ts(), seller_id=sid)
            received = self._received_map(conn, sid)
            result = []
            for r in conn.execute("SELECT * FROM orders WHERE seller_id = ? AND telegram_sync_pending = 1 "
                                  "ORDER BY created_at ASC, code ASC", (sid,)).fetchall():
                item = self._serialize_order(r, received.get(r["code"], 0))
                item["delayed_confirmation"] = self._delayed_confirmation(conn, r["code"])
                item["allocation_correction"] = self._allocation_correction(conn, r["code"])
                result.append(item)
            return result

    @staticmethod
    def _delayed_confirmation(conn: Any, code: str) -> dict[str, Any] | None:
        """Latest docs/42 delayed confirmation for an order (notification wording), or None."""
        row = conn.execute("SELECT chain_time, processed_at, outcome, amount_nano FROM delayed_confirmations "
                           "WHERE order_code = ? ORDER BY id DESC LIMIT 1", (code,)).fetchone()
        if row is None:
            return None
        return {"chain_time": row["chain_time"], "processed_at": row["processed_at"], "outcome": row["outcome"],
                "amount_nano": str(row["amount_nano"])}

    @staticmethod
    def _allocation_correction(conn: Any, code: str) -> dict[str, Any] | None:
        """The docs/43 audited allocation correction of an order (notification wording), or None."""
        row = conn.execute("SELECT chain_time, observed_at, corrected_at, amount_nano FROM allocation_corrections "
                           "WHERE order_code = ?", (code,)).fetchone()
        if row is None:
            return None
        return {"chain_time": row["chain_time"], "observed_at": row["observed_at"],
                "corrected_at": row["corrected_at"], "amount_nano": str(row["amount_nano"])}

    @_locked
    def allocation_corrections(self, seller_id: int) -> list[dict[str, Any]]:
        """Read-only audit list of applied allocation corrections (docs/43)."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            return allocation_correction.list_corrections(conn, sid)

    @_locked
    def plan_allocation_correction(self, payment_id: int) -> dict[str, Any]:
        """Read-only docs/43 plan (no write). The offline CLI uses a read-only connection instead."""
        with self._tx.transaction() as conn:
            return allocation_correction.build_plan(conn, payment_id)

    @_locked
    def apply_allocation_correction(self, approval: dict, *, plan_digest: str, approval_digest: str) -> dict[str, Any]:
        """Apply one owner-approved correction in ONE ``BEGIN IMMEDIATE`` transaction (docs/43).

        Exact replay of an applied approval is verified and returns ``status = "replay"``
        without any write or notification, also after its deadline or later watcher
        advancement. Any refusal, drift or post-check failure rolls back everything.
        """
        try:
            with self._tx.transaction() as conn:
                return allocation_correction.apply(
                    conn, approval, acknowledged_plan_digest=plan_digest,
                    acknowledged_approval_digest=approval_digest, now=self._now_ts(), fault=self._fault)
        except sqlite3.IntegrityError as exc:
            raise allocation_correction.CorrectionRefused("schema_guard", str(exc)) from None

    @_locked
    def delayed_confirmations(self, seller_id: int) -> list[dict[str, Any]]:
        """Read-only audit list of chain-time reconciliations (docs/42 §5)."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            return [{key: (str(r[key]) if key == "amount_nano" else r[key]) for key in r.keys()}
                    for r in conn.execute("SELECT * FROM delayed_confirmations WHERE seller_id = ? ORDER BY id",
                                          (sid,))]

    # -- M7C read-only merchant views (docs/49 §2 (b)-(d), docs/52) --------------

    @_locked
    def customer_roster(self, seller_id: int, limit: int = ROSTER_LIMIT) -> list[dict[str, Any]]:
        """The seller's registered customers that have a current username, ordered by username.

        Only ``customer_id`` and ``username``: no chat id, name or any other personal field.
        """
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            rows = conn.execute(
                "SELECT c.telegram_id AS customer_id, c.username FROM seller_customers sc "
                "JOIN customers c ON c.telegram_id = sc.customer_id "
                "WHERE sc.seller_id = ? AND c.username IS NOT NULL "
                "ORDER BY c.username ASC LIMIT ?", (sid, limit)).fetchall()
            return [{"customer_id": r["customer_id"], "username": r["username"]} for r in rows]

    @_locked
    def roster_customer(self, seller_id: int, customer_id: int) -> dict[str, Any] | None:
        """One registered customer of this seller with a current username, else ``None``."""
        sid = self._seller_id(seller_id)
        with self._tx.transaction() as conn:
            row = conn.execute(
                "SELECT c.telegram_id AS customer_id, c.username FROM seller_customers sc "
                "JOIN customers c ON c.telegram_id = sc.customer_id "
                "WHERE sc.seller_id = ? AND sc.customer_id = ? AND c.username IS NOT NULL",
                (sid, customer_id)).fetchone()
            return None if row is None else {"customer_id": row["customer_id"], "username": row["username"]}

    def _history_order(self, row: Any, received: int, ref: str) -> dict[str, Any]:
        """``_serialize_order`` without the Telegram chat and message ids."""
        item = self._serialize_order(row, received, ref)
        del item["telegram_chat_id"], item["telegram_message_id"]
        return item

    @_locked
    def list_orders_page(self, seller_id: int, before: tuple[str, str] | None = None,
                         limit: int = HISTORY_PAGE_DEFAULT) -> dict[str, Any]:
        """Seller-scoped order history across business days, newest first.

        Ordered by ``(created_at DESC, code DESC)``; ``before`` is the decoded cursor of
        the last row of the previous page. ``next_before`` is ``None`` on the last page.
        Due expiries are applied first, exactly as :meth:`snapshot` and :meth:`get_order` do.
        """
        sid = self._seller_id(seller_id)
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= HISTORY_PAGE_MAX:
            raise DomainError("Invalid page request")
        with self._tx.transaction() as conn:
            self._require_seller(conn, sid)
            self._expire_due(conn, self._now_ts(), seller_id=sid)
            if before is None:
                rows = conn.execute("SELECT * FROM orders WHERE seller_id = ? "
                                    "ORDER BY created_at DESC, code DESC LIMIT ?", (sid, limit + 1)).fetchall()
            else:
                created, code = before
                rows = conn.execute(
                    "SELECT * FROM orders WHERE seller_id = ? AND "
                    "(created_at < ? OR (created_at = ? AND code < ?)) "
                    "ORDER BY created_at DESC, code DESC LIMIT ?",
                    (sid, created, created, code, limit + 1)).fetchall()
            more = len(rows) > limit
            rows = rows[:limit]
            received = self._received_map(conn, sid)
            refs = display_refs(r["code"] for r in rows)
            orders = [self._history_order(r, received.get(r["code"], 0), refs[r["code"]]) for r in rows]
            last = rows[-1] if (more and rows) else None
            return {"orders": orders,
                    "next_before": None if last is None else (last["created_at"], last["code"])}

    @_locked
    def order_detail(self, seller_id: int, code: object) -> dict[str, Any] | None:
        """One order of this seller plus its read-only reconciliation provenance, else ``None``.

        ``reconciliation`` is ``{"kind": "allocation_correction", ...}`` when a docs/43
        audited correction settled it (it takes precedence: it is what made the order
        paid), else ``{"kind": "delayed_confirmation", ...}`` for the latest docs/42
        chain-time reconciliation, else ``{"kind": "standard"}``. Display only.

        M12 (docs/88 §2.1): ``exceptions`` adds the requested/applied/extra amounts, the late and
        after-paid totals and the order's payments (see :meth:`_order_exceptions`). Read-only apart from
        the existing ``_expire_due`` of this one order.
        """
        sid = self._seller_id(seller_id)
        if not isinstance(code, str) or not CODE_RE.match(code):
            return None
        with self._tx.transaction() as conn:
            row = conn.execute("SELECT seller_id FROM orders WHERE code = ?", (code,)).fetchone()
            if row is None or row["seller_id"] != sid:
                return None
            self._expire_due(conn, self._now_ts(), code=code)
            row = conn.execute("SELECT * FROM orders WHERE code = ?", (code,)).fetchone()
            order = self._history_order(row, self._received(conn, code), default_ref(code))
            correction = self._allocation_correction(conn, code)
            delayed = self._delayed_confirmation(conn, code)
            if correction is not None:
                reconciliation = {"kind": "allocation_correction", "chain_time": correction["chain_time"],
                                  "observed_at": correction["observed_at"],
                                  "corrected_at": correction["corrected_at"]}
            elif delayed is not None:
                reconciliation = {"kind": "delayed_confirmation", "chain_time": delayed["chain_time"],
                                  "processed_at": delayed["processed_at"]}
            else:
                reconciliation = {"kind": "standard"}
            return {"order": order, "reconciliation": reconciliation,
                    "exceptions": self._order_exceptions(conn, row)}

    #: docs/88 §2.1: at most this many payments are listed; ``truncated`` says more exist.
    EXCEPTION_PAYMENTS_MAX = 20
    EXCEPTION_KINDS = ("allocated", "late", "after_paid")

    def _order_exceptions(self, conn: Any, order: Any) -> dict[str, Any]:
        """docs/88 §2.1 ``exceptions`` of one order (read-only; the caller already scoped the merchant).

        Only ledger rows of the order's own merchant whose ``referenced_code`` is this order and whose
        classification is ``allocated``, ``late`` or ``after_paid`` are considered. ``applied_nano`` equals
        the order's ``received_nano`` (allocated rows, plus a docs/43 audited correction if one settled it).
        Sums are exact Python integers; the list is oldest first by ``(chain_time, tx_lt)``.
        """
        code = order["code"]
        rows = conn.execute(
            "SELECT tx_hash, tx_lt, chain_time, observed_at, amount_nano, classification FROM payments "
            "WHERE referenced_code = ? AND seller_id = ? AND classification IN ('allocated', 'late', 'after_paid')",
            (code, order["seller_id"])).fetchall()
        rows = sorted(rows, key=lambda r: (r["chain_time"], int(r["tx_lt"])))
        totals = {kind: [0, 0] for kind in self.EXCEPTION_KINDS}
        for r in rows:
            totals[r["classification"]][0] += r["amount_nano"]
            totals[r["classification"]][1] += 1
        received = self._received(conn, code)
        return {
            "requested_nano": str(order["amount_nano"]),
            "applied_nano": str(received),
            "extra_nano": str(max(received - order["amount_nano"], 0)),
            "late_nano": str(totals["late"][0]),
            "late_count": totals["late"][1],
            "after_paid_nano": str(totals["after_paid"][0]),
            "after_paid_count": totals["after_paid"][1],
            "payments": [{"kind": r["classification"], "amount_nano": str(r["amount_nano"]),
                          "chain_time": r["chain_time"], "observed_at": r["observed_at"],
                          "tx_ref": r["tx_hash"][-8:]} for r in rows[:self.EXCEPTION_PAYMENTS_MAX]],
            "truncated": len(rows) > self.EXCEPTION_PAYMENTS_MAX,
        }

    @_locked
    def ack_notification(self, code: str, chat_id: int, message_id: int, status: str,
                         received_nano: str) -> None:
        """Persist delivery identity; clear pending/error only if the sent state is current."""
        code = self._require_code(code)
        cid = _domain(lambda: db.require_int64(chat_id, "chat_id", nonzero=True))
        mid = _domain(lambda: db.require_int64(message_id, "message_id", positive=True))
        if status not in STATUSES:
            raise DomainError("Invalid status")
        # An order's exact allocated sum can exceed int64 when the settling transfer
        # overpays. Each ledger row is int64, but its notification fingerprint is not
        # stored as a SQLite integer. At most two int64 maxima can contribute before
        # settlement, so uint64 safely covers this aggregate without float coercion.
        sent_received = _domain(lambda: db.parse_lt(received_nano, field="received_nano"))
        with self._tx.transaction() as conn:
            if conn.execute("SELECT 1 FROM orders WHERE code = ?", (code,)).fetchone() is None:
                raise DomainError("Unknown order")
            self._expire_due(conn, self._now_ts(), code=code)
            row = conn.execute("SELECT status FROM orders WHERE code = ?", (code,)).fetchone()
            current = (row["status"], self._received(conn, code))
            if current == (status, sent_received):
                conn.execute("UPDATE orders SET telegram_chat_id = ?, telegram_message_id = ?, "
                             "telegram_sync_pending = 0, telegram_error = NULL WHERE code = ?",
                             (cid, mid, code))
            else:
                conn.execute("UPDATE orders SET telegram_chat_id = ?, telegram_message_id = ?, "
                             "telegram_sync_pending = 1 WHERE code = ?", (cid, mid, code))

    @_locked
    def fail_notification(self, code: str, error: str) -> None:
        code = self._require_code(code)
        with self._tx.transaction() as conn:
            if conn.execute("SELECT 1 FROM orders WHERE code = ?", (code,)).fetchone() is None:
                raise DomainError("Unknown order")
            conn.execute("UPDATE orders SET telegram_error = ?, telegram_sync_pending = 1 WHERE code = ?",
                         (redact_error(error), code))
