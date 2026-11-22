"""SQLite connection, schema bootstrap and canonical value helpers.

Standard library only. The engine (``app.orders.OrderEngine``) owns one connection
from :func:`connect` and serialises every access through one ``threading.RLock``.
:class:`TransactionManager` provides explicit ``BEGIN IMMEDIATE`` transactions with
SAVEPOINT nesting so engine helpers and manager-owned auth code can compose.
"""
from __future__ import annotations

import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_VERSION = 1
SCHEMA_PATH = Path(__file__).with_name("schema.sql")

INT64_MAX = 2**63 - 1
INT64_MIN = -(2**63)
UINT64_MAX = 2**64 - 1

TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_DECIMAL_RE = re.compile(r"^(0|[1-9][0-9]*)$")


class SchemaError(RuntimeError):
    """The database file has an unknown or incompatible schema."""


def connect(database_path: str | Path) -> sqlite3.Connection:
    """Open (and if new, initialise) the Till database.

    ``isolation_level=None`` disables implicit transactions: every write goes through
    explicit ``BEGIN IMMEDIATE`` in :class:`TransactionManager`.
    """
    path = str(database_path)
    conn = sqlite3.connect(path, isolation_level=None, check_same_thread=False, timeout=10.0)
    try:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("PRAGMA busy_timeout = 10000")
        if path != ":memory:" and not path.startswith("file::memory:"):
            conn.execute("PRAGMA journal_mode = WAL")
            conn.execute("PRAGMA synchronous = FULL")
        if conn.execute("PRAGMA foreign_keys").fetchone()[0] != 1:
            raise SchemaError("SQLite foreign key enforcement unavailable")
        _ensure_schema(conn)
    except BaseException:
        conn.close()
        raise
    return conn


def _ensure_schema(conn: sqlite3.Connection) -> None:
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        return
    if version != 0:
        raise SchemaError(f"unsupported schema version {version}")
    existing = conn.execute(
        "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
    ).fetchone()[0]
    if existing:
        raise SchemaError("database has tables but no Till schema version")
    script = SCHEMA_PATH.read_text(encoding="utf-8")
    conn.executescript(
        "BEGIN IMMEDIATE;\n" + script + f"\nPRAGMA user_version = {SCHEMA_VERSION};\nCOMMIT;"
    )


class TransactionManager:
    """Reentrant explicit transactions over one connection guarded by one RLock.

    The outermost ``transaction()`` issues ``BEGIN IMMEDIATE`` and commits on success or
    rolls back on any exception. Nested calls (same thread, lock already held) use a
    SAVEPOINT so an inner failure that is caught does not leave partial writes.
    """

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock) -> None:
        self.conn = conn
        self.lock = lock
        self._depth = 0

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self.lock:
            conn = self.conn
            if self._depth == 0:
                conn.execute("BEGIN IMMEDIATE")
                self._depth = 1
                try:
                    yield conn
                except BaseException:
                    self._depth = 0
                    if conn.in_transaction:
                        conn.execute("ROLLBACK")
                    raise
                else:
                    self._depth = 0
                    try:
                        conn.execute("COMMIT")
                    except BaseException:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise
            else:
                name = f"till_sp_{self._depth}"
                conn.execute(f"SAVEPOINT {name}")
                self._depth += 1
                try:
                    yield conn
                except BaseException:
                    self._depth -= 1
                    conn.execute(f"ROLLBACK TO {name}")
                    conn.execute(f"RELEASE {name}")
                    raise
                else:
                    self._depth -= 1
                    conn.execute(f"RELEASE {name}")


# ---------------------------------------------------------------------------
# Canonical value helpers
# ---------------------------------------------------------------------------

def require_aware(value: datetime) -> datetime:
    if not isinstance(value, datetime):
        raise TypeError("clock must return a datetime")
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("clock must return a timezone-aware datetime")
    return value.astimezone(timezone.utc)


def format_ts(value: datetime) -> str:
    """Canonical UTC second-precision RFC 3339 (fractional seconds truncated)."""
    return require_aware(value).strftime(TIMESTAMP_FORMAT)


def parse_ts(value: str) -> datetime:
    """Parse a stored canonical timestamp."""
    if not isinstance(value, str) or not _TIMESTAMP_RE.match(value):
        raise ValueError("not a canonical timestamp")
    return datetime.strptime(value, TIMESTAMP_FORMAT).replace(tzinfo=timezone.utc)


def parse_external_ts(value: object) -> datetime:
    """Parse an RFC 3339/ISO 8601 timestamp that must carry an explicit offset."""
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise ValueError("timestamp must be a string")
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ValueError("invalid timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("timestamp must include a UTC offset")
    return parsed.astimezone(timezone.utc)


def add_seconds(value: str, seconds: int) -> str:
    return format_ts(parse_ts(value) + timedelta(seconds=seconds))


def parse_nano(value: object, *, allow_zero: bool = False, field: str = "amount_nano") -> int:
    """Exact nano parsing: non-bool int or canonical decimal string, signed 64-bit bound.

    Floats, bools, signs, whitespace, leading zeros and exponents are rejected.
    """
    if isinstance(value, bool):
        raise ValueError(f"{field} must not be a boolean")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str):
        if not _DECIMAL_RE.match(value) or len(value) > 19:
            raise ValueError(f"{field} must be a decimal integer string")
        number = int(value)
    else:
        raise ValueError(f"{field} must be an integer")
    if number < 0 or (number == 0 and not allow_zero):
        raise ValueError(f"{field} must be positive")
    if number > INT64_MAX:
        raise ValueError(f"{field} exceeds signed 64-bit range")
    return number


def parse_lt(value: object, field: str = "tx_lt") -> int:
    """Logical time: canonical unsigned decimal string within uint64."""
    if not isinstance(value, str) or not _DECIMAL_RE.match(value) or len(value) > 20:
        raise ValueError(f"{field} must be an unsigned decimal string")
    number = int(value)
    if number > UINT64_MAX:
        raise ValueError(f"{field} exceeds uint64 range")
    return number


def require_int64(value: object, field: str, *, positive: bool = False, nonzero: bool = False) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"{field} must be an integer")
    if not INT64_MIN <= value <= INT64_MAX:
        raise ValueError(f"{field} exceeds signed 64-bit range")
    if positive and value <= 0:
        raise ValueError(f"{field} must be positive")
    if nonzero and value == 0:
        raise ValueError(f"{field} must be non-zero")
    return value
