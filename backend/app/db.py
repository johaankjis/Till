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

SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = 1
SCHEMA_PATH = Path(__file__).with_name("schema.sql")  # unchanged version-1 base
JOURNAL_SCHEMA_PATH = Path(__file__).with_name("schema_v2_journal.sql")
SOURCE_VERSION = "till-backend m6b audited-history journal v2"

#: Immutable provenance rows written with the v2 journal and verified on open.
SCHEMA_META = {
    "schema_version": "2",
    "journal": "till-audited-history.v1",
    "encoding": "till-cjson.v1",
    "projection": "till-projection.v1",
}

#: Objects whose absence means a damaged or foreign v2 database.
_V1_TABLES = frozenset({"sellers", "customers", "seller_customers", "orders", "payments",
                        "watcher_checkpoints", "pairing_codes", "sessions"})
_V2_TABLES = _V1_TABLES | {"till_schema_meta", "legacy_audit_boundary", "history_profile_approvals",
                           "history_evidence", "history_assessments", "history_window_observations",
                           "history_batches", "history_dispositions"}

INT64_MAX = 2**63 - 1
INT64_MIN = -(2**63)
UINT64_MAX = 2**64 - 1

TIMESTAMP_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
_TIMESTAMP_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
_DECIMAL_RE = re.compile(r"^(0|[1-9][0-9]*)$")


class SchemaError(RuntimeError):
    """The database file has an unknown or incompatible schema."""


def connect(database_path: str | Path, *, migrate_legacy: bool = False) -> sqlite3.Connection:
    """Open (and if new, initialise) the Till database.

    A schema-version-1 database is migrated to v2 only with ``migrate_legacy=True``
    (the explicit offline operator step, ``python -m app.cli migrate``, after an
    operator-owned backup); otherwise it is refused unchanged.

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
        _ensure_schema(conn, migrate_legacy=migrate_legacy)
    except BaseException:
        conn.close()
        raise
    return conn


def _statements(script: str) -> list[str]:
    """Split a schema script into complete statements (trigger bodies included)."""
    statements: list[str] = []
    buffer = ""
    for line in script.splitlines(keepends=True):
        if not buffer and (not line.strip() or line.lstrip().startswith("--")):
            continue
        buffer += line
        if sqlite3.complete_statement(buffer):
            statements.append(buffer.strip())
            buffer = ""
    if buffer.strip():
        raise SchemaError("schema script ends with an incomplete statement")
    return statements


def _objects(conn: sqlite3.Connection, kind: str) -> set[str]:
    return {row[0] for row in conn.execute(
        "SELECT name FROM sqlite_master WHERE type = ? AND name NOT LIKE 'sqlite_%'", (kind,))}


def _expected_objects(*scripts: Path) -> tuple[set[str], set[str]]:
    tables: set[str] = set()
    triggers: set[str] = set()
    for path in scripts:
        for statement in _statements(path.read_text(encoding="utf-8")):
            match = re.match(r"CREATE\s+(TABLE|TRIGGER)\s+(\w+)", statement, re.IGNORECASE)
            if match:
                (tables if match.group(1).upper() == "TABLE" else triggers).add(match.group(2))
    return tables, triggers


def _ledger_digest(conn: sqlite3.Connection) -> tuple[int, str, list]:
    """Reproducible digest of existing ledger identities/content and checkpoints."""
    import hashlib
    import json
    rows = [[r["id"], r["network"], r["seller_id"], r["receiving_account"], r["tx_hash"], r["tx_lt"],
             r["chain_time"], r["observed_at"], str(r["amount_nano"]), r["comment"], r["order_code"],
             r["referenced_code"], r["classification"]]
            for r in conn.execute("SELECT * FROM payments ORDER BY id")]
    checkpoints = [[r["seller_id"], r["tx_hash"], r["tx_lt"]]
                   for r in conn.execute("SELECT seller_id, tx_hash, tx_lt FROM watcher_checkpoints "
                                         "ORDER BY seller_id")]
    text = json.dumps(rows, ensure_ascii=False, separators=(",", ":"))
    return len(rows), hashlib.sha256(text.encode("utf-8")).hexdigest(), checkpoints


def _record_legacy_boundary(conn: sqlite3.Connection, from_version: int) -> None:
    """Immutable declared boundary: the journal guarantee starts after it (docs/34 §7)."""
    import hashlib
    import json
    count, ledger, checkpoints = _ledger_digest(conn)
    now = datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)
    origin = "migrated_v1" if from_version == LEGACY_SCHEMA_VERSION else "created_v2"
    checkpoints_json = json.dumps(checkpoints, separators=(",", ":"))
    boundary = hashlib.sha256(json.dumps(
        [origin, from_version, SCHEMA_VERSION, SOURCE_VERSION, now, checkpoints_json, count, ledger],
        separators=(",", ":")).encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO legacy_audit_boundary (id, origin, from_schema_version, to_schema_version, "
        "source_version, migrated_at, checkpoints_json, payment_count, ledger_digest, boundary_digest) "
        "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (origin, from_version, SCHEMA_VERSION, SOURCE_VERSION, now, checkpoints_json, count, ledger, boundary))


def _apply_journal(conn: sqlite3.Connection, from_version: int) -> None:
    for statement in _statements(JOURNAL_SCHEMA_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    for key, value in SCHEMA_META.items():
        conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
    _record_legacy_boundary(conn, from_version)


def _verify_v1(conn: sqlite3.Connection) -> None:
    tables, triggers = _expected_objects(SCHEMA_PATH)
    if not tables <= _objects(conn, "table") or not triggers <= _objects(conn, "trigger"):
        raise SchemaError("version-1 database is incomplete; refusing to migrate")
    if _objects(conn, "table") - tables:
        raise SchemaError("version-1 database has unexpected tables; refusing to migrate")


def _verify_v2(conn: sqlite3.Connection) -> None:
    tables, triggers = _expected_objects(SCHEMA_PATH, JOURNAL_SCHEMA_PATH)
    present_tables, present_triggers = _objects(conn, "table"), _objects(conn, "trigger")
    if tables != present_tables or not triggers <= present_triggers:
        raise SchemaError("schema version 2 objects are missing or unexpected; refusing to start")
    meta = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM till_schema_meta")}
    if meta != SCHEMA_META:
        raise SchemaError("schema provenance does not match this release; refusing to start")
    if conn.execute("SELECT count(*) FROM legacy_audit_boundary").fetchone()[0] != 1:
        raise SchemaError("legacy audit boundary missing; refusing to start")


def _ensure_schema(conn: sqlite3.Connection, *, migrate_legacy: bool = False) -> None:
    """Create v2, migrate v1 -> v2 atomically, or verify v2. Anything else is refused.

    The whole upgrade (base tables for a new file, journal tables/triggers,
    provenance, legacy boundary and ``user_version``) runs in one
    ``BEGIN IMMEDIATE`` transaction: an interruption leaves the previous valid
    schema. Older binaries refuse ``user_version = 2``; rollback means
    restoring a whole consistent backup, never dropping audit tables.
    """
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        _verify_v2(conn)
        return
    if version not in (0, LEGACY_SCHEMA_VERSION):
        raise SchemaError(f"unsupported schema version {version}")
    if version == LEGACY_SCHEMA_VERSION and migrate_legacy is not True:
        raise SchemaError("schema version 1 database requires the offline v1->v2 audited-history migration: "
                          "stop Till, back up the whole database, then run "
                          "'python -m app.cli migrate --backup-verified'")
    conn.execute("BEGIN IMMEDIATE")
    try:
        version = conn.execute("PRAGMA user_version").fetchone()[0]  # re-read under the write lock
        if version == 0:
            existing = conn.execute(
                "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_%'"
            ).fetchone()[0]
            if existing:
                raise SchemaError("database has tables but no Till schema version")
            for statement in _statements(SCHEMA_PATH.read_text(encoding="utf-8")):
                conn.execute(statement)
            _apply_journal(conn, 0)
        elif version == LEGACY_SCHEMA_VERSION:
            if migrate_legacy is not True:
                raise SchemaError("schema version 1 database requires the explicit offline migration")
            _verify_v1(conn)
            _apply_journal(conn, LEGACY_SCHEMA_VERSION)
        elif version != SCHEMA_VERSION:
            raise SchemaError(f"unsupported schema version {version}")
        if version != SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    _verify_v2(conn)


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
