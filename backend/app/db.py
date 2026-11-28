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

SCHEMA_VERSION = 7
AUDIT_SCHEMA_VERSION = 7  # the v7 provisioning audit layer (M12, docs/88 §3.A)
MERCHANT_SCHEMA_VERSION = 6  # the v6 multi-merchant layer (M9, docs/72 §3)
CORRECTION_SCHEMA_VERSION = 5  # the v5 audited late-allocation correction layer (docs/43)
RECONCILIATION_SCHEMA_VERSION = 4  # the v4 chain-time reconciliation layer (M6D-R2)
BOUNDARY_SCHEMA_VERSION = 3  # the v3 provisioning-boundary layer (boundary_schema_origin.to_schema_version)
JOURNAL_SCHEMA_VERSION = 2   # the v2 audited-history journal layer (legacy_audit_boundary.to_schema_version)
LEGACY_SCHEMA_VERSION = 1
MIGRATABLE_VERSIONS = (LEGACY_SCHEMA_VERSION, JOURNAL_SCHEMA_VERSION, BOUNDARY_SCHEMA_VERSION,
                       RECONCILIATION_SCHEMA_VERSION, CORRECTION_SCHEMA_VERSION, MERCHANT_SCHEMA_VERSION)
SCHEMA_PATH = Path(__file__).with_name("schema.sql")  # unchanged version-1 base
JOURNAL_SCHEMA_PATH = Path(__file__).with_name("schema_v2_journal.sql")  # unchanged v2 journal
BOUNDARY_SCHEMA_PATH = Path(__file__).with_name("schema_v3_boundary.sql")  # unchanged v3 boundary
RECONCILIATION_SCHEMA_PATH = Path(__file__).with_name("schema_v4_reconciliation.sql")  # unchanged v4 layer
CORRECTION_SCHEMA_PATH = Path(__file__).with_name("schema_v5_allocation_correction.sql")
MERCHANT_SCHEMA_PATH = Path(__file__).with_name("schema_v6_merchants.sql")
AUDIT_SCHEMA_PATH = Path(__file__).with_name("schema_v7_provisioning_audit.sql")
SOURCE_VERSION = "till-backend m12 provisioning-audit v7"
#: Chain-time reconciliation rule recorded by the v4 layer (docs/42 §5).
RECONCILIATION_RULE_VERSION = "till-chain-time-grace.v1"
RECONCILIATION_GRACE_SECONDS = 86_400
#: Audited allocation correction rule recorded by the v5 layer (docs/43).
CORRECTION_RULE_VERSION = "till-late-allocation-correction.v1"
#: Multi-merchant rule recorded by the v6 layer (docs/72; ``merchant_contracts.MERCHANT_RULE_VERSION``).
MERCHANT_RULE_VERSION = "till-multi-merchant.v1"
#: Provisioning audit rule recorded by the v7 layer (``provisioning_audit.RULE_VERSION``).
AUDIT_RULE_VERSION = "till-provisioning-audit.v1"
#: The pre-M9 fixed business time zone, given to every migrated seller (docs/72 §3).
MERCHANT_DEFAULT_TIMEZONE = "Asia/Dubai"

#: Immutable provenance rows written with the v2 journal (unchanged; ``schema_version``
#: here names the journal layer and can never be updated) ...
JOURNAL_SCHEMA_META = {
    "schema_version": "2",
    "journal": "till-audited-history.v1",
    "encoding": "till-cjson.v1",
    "projection": "till-projection.v1",
}
#: ... plus the rows added by the v3 layer. Startup requires exactly this union.
BOUNDARY_SCHEMA_META = {
    "boundary_schema_version": "3",
    "boundary": "till-provisioning-boundary.v1",
    "provision_plan": "till-provision-plan.v1",
    "disclosure": "till-pre-boundary-disclosure.v1",
}
#: ... plus the rows added by the v4 layer. Startup requires exactly this union.
RECONCILIATION_SCHEMA_META = {
    "reconciliation_schema_version": "4",
    "reconciliation": RECONCILIATION_RULE_VERSION,
}
#: ... plus the rows added by the v5 layer. Startup requires exactly this union.
CORRECTION_SCHEMA_META = {
    "correction_schema_version": "5",
    "allocation_correction": CORRECTION_RULE_VERSION,
}
#: ... plus the rows added by the v6 layer. Startup requires exactly this union.
MERCHANT_SCHEMA_META = {
    "merchant_schema_version": "6",
    "merchants": MERCHANT_RULE_VERSION,
}
#: ... plus the rows added by the v7 layer. Startup requires exactly this union.
AUDIT_SCHEMA_META = {
    "audit_schema_version": "7",
    "provisioning_audit": AUDIT_RULE_VERSION,
}
V3_SCHEMA_META = {**JOURNAL_SCHEMA_META, **BOUNDARY_SCHEMA_META}
V4_SCHEMA_META = {**V3_SCHEMA_META, **RECONCILIATION_SCHEMA_META}
V5_SCHEMA_META = {**V4_SCHEMA_META, **CORRECTION_SCHEMA_META}
V6_SCHEMA_META = {**V5_SCHEMA_META, **MERCHANT_SCHEMA_META}
SCHEMA_META = {**V6_SCHEMA_META, **AUDIT_SCHEMA_META}

#: Objects whose absence means a damaged or foreign database.
_V1_TABLES = frozenset({"sellers", "customers", "seller_customers", "orders", "payments",
                        "watcher_checkpoints", "pairing_codes", "sessions"})
_V2_TABLES = _V1_TABLES | {"till_schema_meta", "legacy_audit_boundary", "history_profile_approvals",
                           "history_evidence", "history_assessments", "history_window_observations",
                           "history_batches", "history_dispositions"}
_V3_TABLES = _V2_TABLES | {"boundary_schema_origin", "legacy_unattested_boundary", "provisioning_boundary",
                           "pre_boundary_evidence"}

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

    A schema-version-1, -2, -3, -4, -5 or -6 database is migrated to v7 only with
    ``migrate_legacy=True`` (the explicit offline operator step,
    ``python -m app.cli migrate``, after an operator-owned backup); otherwise it
    is refused unchanged.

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
    """Tables/triggers after applying ``scripts`` in order (a later ``DROP TRIGGER`` removes one)."""
    tables: set[str] = set()
    triggers: set[str] = set()
    for path in scripts:
        for statement in _statements(path.read_text(encoding="utf-8")):
            match = re.match(r"CREATE\s+(TABLE|TRIGGER)\s+(\w+)", statement, re.IGNORECASE)
            if match:
                (tables if match.group(1).upper() == "TABLE" else triggers).add(match.group(2))
                continue
            dropped = re.match(r"DROP\s+TRIGGER\s+(\w+)", statement, re.IGNORECASE)
            if dropped:
                if dropped.group(1) not in triggers:
                    raise SchemaError("schema script drops an unknown trigger")
                triggers.discard(dropped.group(1))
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
    """Immutable declared journal boundary: the journal guarantee starts after it (docs/34 §7).

    Unchanged M6B semantics: ``to_schema_version`` is the journal layer (2), as its
    immutable v2 CHECK requires. A new v3 file records ``created_v2`` from version 0
    (the journal was created together with the file, with no checkpoints yet); the
    v3 layer and the real initial boundary are recorded separately
    (``boundary_schema_origin`` / ``provisioning_boundary``), never by editing this row.
    """
    import hashlib
    import json
    count, ledger, checkpoints = _ledger_digest(conn)
    now = datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)
    origin = "migrated_v1" if from_version == LEGACY_SCHEMA_VERSION else "created_v2"
    checkpoints_json = json.dumps(checkpoints, separators=(",", ":"))
    boundary = hashlib.sha256(json.dumps(
        [origin, from_version, JOURNAL_SCHEMA_VERSION, SOURCE_VERSION, now, checkpoints_json, count, ledger],
        separators=(",", ":")).encode("utf-8")).hexdigest()
    conn.execute(
        "INSERT INTO legacy_audit_boundary (id, origin, from_schema_version, to_schema_version, "
        "source_version, migrated_at, checkpoints_json, payment_count, ledger_digest, boundary_digest) "
        "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (origin, from_version, JOURNAL_SCHEMA_VERSION, SOURCE_VERSION, now, checkpoints_json, count, ledger,
         boundary))


def _apply_journal(conn: sqlite3.Connection, from_version: int) -> None:
    for statement in _statements(JOURNAL_SCHEMA_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    for key, value in JOURNAL_SCHEMA_META.items():
        conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
    _record_legacy_boundary(conn, from_version)


def _record_unattested(conn: sqlite3.Connection, from_version: int, now: str) -> int:
    """Disclose each pre-v3 checkpoint as ``legacy_unattested_boundary`` (nothing fabricated)."""
    from . import boundary
    count, ledger, _ = _ledger_digest(conn)
    legacy = conn.execute("SELECT boundary_digest FROM legacy_audit_boundary WHERE id = 1").fetchone()[0]
    rows = conn.execute("SELECT c.seller_id, c.tx_hash, c.tx_lt, s.network, s.wallet_address "
                        "FROM watcher_checkpoints c JOIN sellers s ON s.id = c.seller_id "
                        "ORDER BY c.seller_id").fetchall()
    for row in rows:
        record = {"seller_id": row["seller_id"], "network": row["network"],
                  "receiving_account": row["wallet_address"], "checkpoint_tx_hash": row["tx_hash"],
                  "checkpoint_tx_lt": row["tx_lt"], "from_schema_version": from_version,
                  "legacy_boundary_digest": legacy, "payment_count": count, "ledger_digest": ledger,
                  "source_version": SOURCE_VERSION, "migrated_at": now,
                  "disclosure": boundary.LEGACY_DISCLOSURE}
        names = list(record) + ["unattested_digest"]
        conn.execute(f"INSERT INTO legacy_unattested_boundary ({', '.join(names)}) "
                     f"VALUES ({', '.join('?' * len(names))})",
                     tuple(record.values()) + (boundary.unattested_digest(record),))
    return len(rows)


def _apply_boundary_layer(conn: sqlite3.Connection, from_version: int) -> None:
    """Additive v3 layer: DDL, provenance, unattested disclosures and the origin record."""
    from . import boundary
    for statement in _statements(BOUNDARY_SCHEMA_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    for key, value in BOUNDARY_SCHEMA_META.items():
        conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
    now = datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)
    unattested = _record_unattested(conn, from_version, now) if from_version else 0
    origin = {0: "created_v3", 1: "migrated_v1", 2: "migrated_v2"}[from_version]
    record = {"origin": origin, "from_schema_version": from_version, "to_schema_version": BOUNDARY_SCHEMA_VERSION,
              "source_version": SOURCE_VERSION, "migrated_at": now, "unattested_count": unattested}
    conn.execute("INSERT INTO boundary_schema_origin (id, origin, from_schema_version, to_schema_version, "
                 "source_version, migrated_at, unattested_count, origin_digest) VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                 tuple(record.values()) + (boundary.origin_digest(record),))


RECONCILIATION_ORIGIN_COLUMNS = ("origin", "from_schema_version", "to_schema_version", "rule_version",
                                 "grace_seconds", "source_version", "migrated_at")


def reconciliation_origin_digest(record: dict) -> str:
    """SHA-256 of the ``till-cjson.v1`` encoding of the v4 origin record (columns above)."""
    from . import history
    return history.digest_of({key: record[key] for key in RECONCILIATION_ORIGIN_COLUMNS})


def _apply_reconciliation_layer(conn: sqlite3.Connection, from_version: int) -> None:
    """Additive v4 layer (M6D-R2): DDL (two v1 guards replaced by narrower variants),
    provenance and the immutable origin record. No existing row is touched."""
    for statement in _statements(RECONCILIATION_SCHEMA_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    for key, value in RECONCILIATION_SCHEMA_META.items():
        conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
    now = datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)
    origin = {0: "created_v4", 1: "migrated_v1", 2: "migrated_v2", 3: "migrated_v3"}[from_version]
    record = {"origin": origin, "from_schema_version": from_version,
              "to_schema_version": RECONCILIATION_SCHEMA_VERSION,
              "rule_version": RECONCILIATION_RULE_VERSION, "grace_seconds": RECONCILIATION_GRACE_SECONDS,
              "source_version": SOURCE_VERSION, "migrated_at": now}
    conn.execute("INSERT INTO reconciliation_schema_origin (id, origin, from_schema_version, to_schema_version, "
                 "rule_version, grace_seconds, source_version, migrated_at, origin_digest) "
                 "VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?)",
                 tuple(record.values()) + (reconciliation_origin_digest(record),))


CORRECTION_ORIGIN_COLUMNS = ("origin", "from_schema_version", "to_schema_version", "rule_version",
                             "source_version", "migrated_at")


def correction_origin_digest(record: dict) -> str:
    """SHA-256 of the ``till-cjson.v1`` encoding of the v5 origin record (columns above)."""
    from . import history
    return history.digest_of({key: record[key] for key in CORRECTION_ORIGIN_COLUMNS})


def _apply_correction_layer(conn: sqlite3.Connection, from_version: int) -> None:
    """Additive v5 layer (docs/43): DDL (two guards replaced by narrower variants),
    provenance and the immutable origin record. No existing row is touched and nothing
    is settled: a correction exists only through the separate approved apply step."""
    for statement in _statements(CORRECTION_SCHEMA_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    for key, value in CORRECTION_SCHEMA_META.items():
        conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
    now = datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)
    origin = {0: "created_v5", 1: "migrated_v1", 2: "migrated_v2", 3: "migrated_v3", 4: "migrated_v4"}[from_version]
    record = {"origin": origin, "from_schema_version": from_version, "to_schema_version": CORRECTION_SCHEMA_VERSION,
              "rule_version": CORRECTION_RULE_VERSION, "source_version": SOURCE_VERSION, "migrated_at": now}
    conn.execute("INSERT INTO allocation_correction_schema_origin (id, origin, from_schema_version, "
                 "to_schema_version, rule_version, source_version, migrated_at, origin_digest) "
                 "VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                 tuple(record.values()) + (correction_origin_digest(record),))


#: Tables whose every row the v6 migration must leave byte-identical (docs/72 §3).
MERCHANT_LEDGER_TABLES = (("sellers", "id"), ("customers", "telegram_id"), ("seller_customers", "seller_id, customer_id"),
                          ("orders", "code"), ("payments", "id"), ("watcher_checkpoints", "seller_id"))


def merchant_ledger_digest(conn: sqlite3.Connection) -> str:
    """SHA-256 over every column of every row of sellers, customers, seller_customers, orders,
    payments and watcher checkpoints, in primary-key order (docs/72 §3: identical before/after)."""
    import hashlib
    import json
    h = hashlib.sha256()
    for table, order in MERCHANT_LEDGER_TABLES:
        cursor = conn.execute(f"SELECT * FROM {table} ORDER BY {order}")
        columns = [d[0] for d in cursor.description]
        h.update(json.dumps([table, columns], separators=(",", ":")).encode("utf-8"))
        for row in cursor:
            values = [[type(v).__name__, v if not isinstance(v, bytes) else v.hex()] for v in tuple(row)]
            h.update(json.dumps(values, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
            h.update(b"\n")
    return h.hexdigest()


MERCHANT_ORIGIN_COLUMNS = ("origin", "from_schema_version", "to_schema_version", "rule_version", "default_timezone",
                           "profiles_created", "ledger_digest", "source_version", "migrated_at")


def merchant_origin_digest(record: dict) -> str:
    """SHA-256 of the ``till-cjson.v1`` encoding of the v6 origin record (columns above)."""
    from . import history
    return history.digest_of({key: record[key] for key in MERCHANT_ORIGIN_COLUMNS})


def _apply_merchant_layer(conn: sqlite3.Connection, from_version: int) -> None:
    """Additive v6 layer (docs/72 §3): DDL, provenance, one profile per existing seller
    (Asia/Dubai, active, random slug; no credential) and the immutable origin record. No
    existing row is rewritten: the ledger digest is recomputed and must be identical."""
    from . import merchants
    before = merchant_ledger_digest(conn)
    for statement in _statements(MERCHANT_SCHEMA_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    for key, value in MERCHANT_SCHEMA_META.items():
        conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
    now = datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)
    sellers = [row[0] for row in conn.execute("SELECT id FROM sellers ORDER BY id")]
    for sid in sellers:
        conn.execute("INSERT INTO merchant_profiles (seller_id, timezone, onboarding_slug, status, created_at, "
                     "updated_at) VALUES (?, ?, ?, 'active', ?, ?)",
                     (sid, MERCHANT_DEFAULT_TIMEZONE, merchants.unused_slug(conn), now, now))
    if merchant_ledger_digest(conn) != before:
        raise SchemaError("merchant migration would change the ledger; refusing")
    origin = {0: "created_v6", 1: "migrated_v1", 2: "migrated_v2", 3: "migrated_v3", 4: "migrated_v4",
              5: "migrated_v5"}[from_version]
    record = {"origin": origin, "from_schema_version": from_version, "to_schema_version": MERCHANT_SCHEMA_VERSION,
              "rule_version": MERCHANT_RULE_VERSION, "default_timezone": MERCHANT_DEFAULT_TIMEZONE,
              "profiles_created": len(sellers), "ledger_digest": before, "source_version": SOURCE_VERSION,
              "migrated_at": now}
    conn.execute(f"INSERT INTO merchant_schema_origin (id, {', '.join(MERCHANT_ORIGIN_COLUMNS)}, origin_digest) "
                 f"VALUES (1, {', '.join('?' * len(MERCHANT_ORIGIN_COLUMNS))}, ?)",
                 tuple(record[k] for k in MERCHANT_ORIGIN_COLUMNS) + (merchant_origin_digest(record),))


AUDIT_ORIGIN_COLUMNS = ("origin", "from_schema_version", "to_schema_version", "rule_version", "ledger_digest",
                        "source_version", "migrated_at")


def audit_origin_digest(record: dict) -> str:
    """SHA-256 of the ``till-cjson.v1`` encoding of the v7 origin record (columns above)."""
    from . import history
    return history.digest_of({key: record[key] for key in AUDIT_ORIGIN_COLUMNS})


def _apply_audit_layer(conn: sqlite3.Connection, from_version: int) -> None:
    """Additive v7 layer (docs/88 §3.A): DDL, provenance and the immutable origin record. No existing
    row is rewritten: the merchant ledger digest is recomputed and must be identical."""
    before = merchant_ledger_digest(conn)
    for statement in _statements(AUDIT_SCHEMA_PATH.read_text(encoding="utf-8")):
        conn.execute(statement)
    for key, value in AUDIT_SCHEMA_META.items():
        conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
    if merchant_ledger_digest(conn) != before:
        raise SchemaError("provisioning audit migration would change the ledger; refusing")
    now = datetime.now(timezone.utc).strftime(TIMESTAMP_FORMAT)
    origin = "created_v7" if from_version == 0 else f"migrated_v{from_version}"
    record = {"origin": origin, "from_schema_version": from_version, "to_schema_version": AUDIT_SCHEMA_VERSION,
              "rule_version": AUDIT_RULE_VERSION, "ledger_digest": before, "source_version": SOURCE_VERSION,
              "migrated_at": now}
    conn.execute(f"INSERT INTO provisioning_audit_schema_origin (id, {', '.join(AUDIT_ORIGIN_COLUMNS)}, "
                 f"origin_digest) VALUES (1, {', '.join('?' * len(AUDIT_ORIGIN_COLUMNS))}, ?)",
                 tuple(record[k] for k in AUDIT_ORIGIN_COLUMNS) + (audit_origin_digest(record),))


def _verify_v1(conn: sqlite3.Connection) -> None:
    tables, triggers = _expected_objects(SCHEMA_PATH)
    if not tables <= _objects(conn, "table") or not triggers <= _objects(conn, "trigger"):
        raise SchemaError("version-1 database is incomplete; refusing to migrate")
    if _objects(conn, "table") - tables:
        raise SchemaError("version-1 database has unexpected tables; refusing to migrate")


def _verify_v2(conn: sqlite3.Connection) -> None:
    """The exact M6B v2 schema (verified before a v2 -> v3 migration)."""
    tables, triggers = _expected_objects(SCHEMA_PATH, JOURNAL_SCHEMA_PATH)
    present_tables, present_triggers = _objects(conn, "table"), _objects(conn, "trigger")
    if tables != present_tables or triggers != present_triggers:
        raise SchemaError("schema version 2 objects are missing or unexpected; refusing to migrate")
    meta = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM till_schema_meta")}
    if meta != JOURNAL_SCHEMA_META:
        raise SchemaError("schema version 2 provenance does not match; refusing to migrate")
    if conn.execute("SELECT count(*) FROM legacy_audit_boundary").fetchone()[0] != 1:
        raise SchemaError("legacy audit boundary missing; refusing to migrate")


def _verify_v3(conn: sqlite3.Connection) -> None:
    """The exact M6D v3 schema (verified before a v3 -> v4 migration)."""
    from . import boundary
    tables, triggers = _expected_objects(SCHEMA_PATH, JOURNAL_SCHEMA_PATH, BOUNDARY_SCHEMA_PATH)
    present_tables, present_triggers = _objects(conn, "table"), _objects(conn, "trigger")
    if tables != present_tables or triggers != present_triggers:
        raise SchemaError("schema version 3 objects are missing or unexpected; refusing to migrate")
    meta = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM till_schema_meta")}
    if meta != V3_SCHEMA_META:
        raise SchemaError("schema version 3 provenance does not match; refusing to migrate")
    if conn.execute("SELECT count(*) FROM legacy_audit_boundary").fetchone()[0] != 1:
        raise SchemaError("legacy audit boundary missing; refusing to migrate")
    try:
        boundary.verify_database(conn)
    except boundary.BoundaryIntegrityError as exc:
        raise SchemaError(f"provisioning boundary metadata does not verify ({exc}); refusing to migrate") from None


def _verify_reconciliation_origin(conn: sqlite3.Connection, action: str) -> None:
    origins = conn.execute("SELECT * FROM reconciliation_schema_origin").fetchall()
    if len(origins) != 1:
        raise SchemaError(f"reconciliation schema origin missing; refusing to {action}")
    origin = origins[0]
    record = {key: origin[key] for key in RECONCILIATION_ORIGIN_COLUMNS}
    if reconciliation_origin_digest(record) != origin["origin_digest"] \
            or origin["rule_version"] != RECONCILIATION_RULE_VERSION \
            or origin["grace_seconds"] != RECONCILIATION_GRACE_SECONDS \
            or origin["to_schema_version"] != RECONCILIATION_SCHEMA_VERSION:
        raise SchemaError(f"reconciliation schema origin does not verify; refusing to {action}")


def _verify_layers(conn: sqlite3.Connection, version: int, scripts: tuple[Path, ...], meta_expected: dict,
                   action: str) -> None:
    """Exact objects/provenance of one supported version plus boundary/origin recomputation."""
    from . import boundary
    tables, triggers = _expected_objects(*scripts)
    present_tables, present_triggers = _objects(conn, "table"), _objects(conn, "trigger")
    if tables != present_tables or triggers != present_triggers:
        raise SchemaError(f"schema version {version} objects are missing or unexpected; refusing to {action}")
    meta = {row[0]: row[1] for row in conn.execute("SELECT key, value FROM till_schema_meta")}
    if meta != meta_expected:
        raise SchemaError(f"schema version {version} provenance does not match; refusing to {action}")
    if conn.execute("SELECT count(*) FROM legacy_audit_boundary").fetchone()[0] != 1:
        raise SchemaError(f"legacy audit boundary missing; refusing to {action}")
    try:
        boundary.verify_database(conn)
    except boundary.BoundaryIntegrityError as exc:
        raise SchemaError(f"provisioning boundary metadata does not verify ({exc}); refusing to {action}") from None
    if version >= RECONCILIATION_SCHEMA_VERSION:
        _verify_reconciliation_origin(conn, action)


V4_SCRIPTS = (SCHEMA_PATH, JOURNAL_SCHEMA_PATH, BOUNDARY_SCHEMA_PATH, RECONCILIATION_SCHEMA_PATH)
V5_SCRIPTS = V4_SCRIPTS + (CORRECTION_SCHEMA_PATH,)
V6_SCRIPTS = V5_SCRIPTS + (MERCHANT_SCHEMA_PATH,)
CURRENT_SCRIPTS = V6_SCRIPTS + (AUDIT_SCHEMA_PATH,)


def _verify_v4(conn: sqlite3.Connection) -> None:
    """The exact M6D-R2 v4 schema (verified before a v4 -> v5 migration)."""
    _verify_layers(conn, RECONCILIATION_SCHEMA_VERSION, V4_SCRIPTS, V4_SCHEMA_META, "migrate")


def _verify_correction(conn: sqlite3.Connection, action: str) -> None:
    """The v5 correction origin record and coherence of every allocation correction."""
    from . import allocation_correction
    origins = conn.execute("SELECT * FROM allocation_correction_schema_origin").fetchall()
    if len(origins) != 1:
        raise SchemaError(f"allocation correction schema origin missing; refusing to {action}")
    origin = origins[0]
    record = {key: origin[key] for key in CORRECTION_ORIGIN_COLUMNS}
    if correction_origin_digest(record) != origin["origin_digest"] \
            or origin["rule_version"] != CORRECTION_RULE_VERSION \
            or origin["to_schema_version"] != CORRECTION_SCHEMA_VERSION:
        raise SchemaError(f"allocation correction schema origin does not verify; refusing to {action}")
    try:
        allocation_correction.verify_database(conn)
    except allocation_correction.CorrectionIntegrityError as exc:
        raise SchemaError(f"allocation correction does not verify ({exc}); refusing to {action}") from None


def _verify_v5(conn: sqlite3.Connection) -> None:
    """The exact docs/43 v5 schema (verified before a v5 -> v6 migration)."""
    _verify_layers(conn, CORRECTION_SCHEMA_VERSION, V5_SCRIPTS, V5_SCHEMA_META, "migrate")
    _verify_correction(conn, "migrate")


def _verify_merchants(conn: sqlite3.Connection, action: str) -> None:
    """The v6 origin record, and exactly one profile per seller (docs/72 §3)."""
    from . import merchants
    origins = conn.execute("SELECT * FROM merchant_schema_origin").fetchall()
    if len(origins) != 1:
        raise SchemaError(f"merchant schema origin missing; refusing to {action}")
    origin = origins[0]
    record = {key: origin[key] for key in MERCHANT_ORIGIN_COLUMNS}
    if merchant_origin_digest(record) != origin["origin_digest"] \
            or origin["rule_version"] != MERCHANT_RULE_VERSION \
            or origin["to_schema_version"] != MERCHANT_SCHEMA_VERSION:
        raise SchemaError(f"merchant schema origin does not verify; refusing to {action}")
    sellers = conn.execute("SELECT count(*) FROM sellers").fetchone()[0]
    profiles = conn.execute("SELECT count(*) FROM merchant_profiles").fetchone()[0]
    joined = conn.execute("SELECT count(*) FROM sellers s JOIN merchant_profiles p ON p.seller_id = s.id").fetchone()[0]
    if not sellers == profiles == joined:
        raise SchemaError(f"every seller needs exactly one merchant profile; refusing to {action}")
    for (name,) in conn.execute("SELECT timezone FROM merchant_profiles"):
        if not merchants.is_valid_timezone(name):
            raise SchemaError(f"a merchant profile has an unknown time zone; refusing to {action}")


def _verify_v6(conn: sqlite3.Connection) -> None:
    """The exact M9..M11 v6 schema (verified before a v6 -> v7 migration, and by backup-check)."""
    action = "migrate"
    _verify_layers(conn, MERCHANT_SCHEMA_VERSION, V6_SCRIPTS, V6_SCHEMA_META, action)
    _verify_correction(conn, action)
    _verify_merchants(conn, action)


def _verify_audit(conn: sqlite3.Connection, action: str) -> None:
    """The v7 origin record and the complete provisioning audit hash chain (docs/88 §3.A)."""
    from . import provisioning_audit
    origins = conn.execute("SELECT * FROM provisioning_audit_schema_origin").fetchall()
    if len(origins) != 1:
        raise SchemaError(f"provisioning audit schema origin missing; refusing to {action}")
    origin = origins[0]
    record = {key: origin[key] for key in AUDIT_ORIGIN_COLUMNS}
    if audit_origin_digest(record) != origin["origin_digest"] \
            or origin["rule_version"] != AUDIT_RULE_VERSION \
            or origin["to_schema_version"] != AUDIT_SCHEMA_VERSION:
        raise SchemaError(f"provisioning audit schema origin does not verify; refusing to {action}")
    try:
        provisioning_audit.verify_database(conn)
    except provisioning_audit.AuditIntegrityError as exc:
        raise SchemaError(f"provisioning audit does not verify ({exc}); refusing to {action}") from None


def verify_current(conn: sqlite3.Connection) -> None:
    """Exact v7 objects/provenance, recomputation of every boundary and origin record,
    coherence of every allocation correction with its approval, receipt and settled order,
    one valid merchant profile per seller, and the provisioning audit hash chain."""
    action = "start"
    _verify_layers(conn, SCHEMA_VERSION, CURRENT_SCRIPTS, SCHEMA_META, action)
    _verify_correction(conn, action)
    _verify_merchants(conn, action)
    _verify_audit(conn, action)


def _ensure_schema(conn: sqlite3.Connection, *, migrate_legacy: bool = False) -> None:
    """Create v7, migrate v1/v2/v3/v4/v5/v6 -> v7 atomically, or verify v7. Anything else is refused.

    The whole upgrade (base tables for a new file, journal tables/triggers, v3
    boundary tables/triggers, the v4 reconciliation layer, the v5 allocation-correction
    layer, the v6 merchant layer, the v7 provisioning audit layer, provenance, legacy journal
    boundary, unattested checkpoint disclosures, the origin records, one profile per existing
    seller and ``user_version``) runs in one ``BEGIN IMMEDIATE`` transaction: an interruption
    leaves the previous valid schema. Older binaries refuse ``user_version = 7``; rollback means
    restoring a whole consistent backup, never dropping audit, boundary, reconciliation,
    correction, merchant or provisioning audit tables. The migration itself settles nothing and
    rewrites no row.
    """
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    if version == SCHEMA_VERSION:
        verify_current(conn)
        return
    if version not in (0,) + MIGRATABLE_VERSIONS:
        raise SchemaError(f"unsupported schema version {version}")
    if version in MIGRATABLE_VERSIONS and migrate_legacy is not True:
        raise SchemaError(f"schema version {version} database requires the offline audited migration to "
                          f"v{SCHEMA_VERSION}: "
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
            _apply_boundary_layer(conn, 0)
            _apply_reconciliation_layer(conn, 0)
            _apply_correction_layer(conn, 0)
            _apply_merchant_layer(conn, 0)
            _apply_audit_layer(conn, 0)
        elif version == LEGACY_SCHEMA_VERSION:
            if migrate_legacy is not True:
                raise SchemaError("schema version 1 database requires the explicit offline migration")
            _verify_v1(conn)
            _apply_journal(conn, LEGACY_SCHEMA_VERSION)
            _apply_boundary_layer(conn, LEGACY_SCHEMA_VERSION)
            _apply_reconciliation_layer(conn, LEGACY_SCHEMA_VERSION)
            _apply_correction_layer(conn, LEGACY_SCHEMA_VERSION)
            _apply_merchant_layer(conn, LEGACY_SCHEMA_VERSION)
            _apply_audit_layer(conn, LEGACY_SCHEMA_VERSION)
        elif version == JOURNAL_SCHEMA_VERSION:
            if migrate_legacy is not True:
                raise SchemaError("schema version 2 database requires the explicit offline migration")
            _verify_v2(conn)
            _apply_boundary_layer(conn, JOURNAL_SCHEMA_VERSION)
            _apply_reconciliation_layer(conn, JOURNAL_SCHEMA_VERSION)
            _apply_correction_layer(conn, JOURNAL_SCHEMA_VERSION)
            _apply_merchant_layer(conn, JOURNAL_SCHEMA_VERSION)
            _apply_audit_layer(conn, JOURNAL_SCHEMA_VERSION)
        elif version == BOUNDARY_SCHEMA_VERSION:
            if migrate_legacy is not True:
                raise SchemaError("schema version 3 database requires the explicit offline migration")
            _verify_v3(conn)
            _apply_reconciliation_layer(conn, BOUNDARY_SCHEMA_VERSION)
            _apply_correction_layer(conn, BOUNDARY_SCHEMA_VERSION)
            _apply_merchant_layer(conn, BOUNDARY_SCHEMA_VERSION)
            _apply_audit_layer(conn, BOUNDARY_SCHEMA_VERSION)
        elif version == RECONCILIATION_SCHEMA_VERSION:
            if migrate_legacy is not True:
                raise SchemaError("schema version 4 database requires the explicit offline migration")
            _verify_v4(conn)
            _apply_correction_layer(conn, RECONCILIATION_SCHEMA_VERSION)
            _apply_merchant_layer(conn, RECONCILIATION_SCHEMA_VERSION)
            _apply_audit_layer(conn, RECONCILIATION_SCHEMA_VERSION)
        elif version == CORRECTION_SCHEMA_VERSION:
            if migrate_legacy is not True:
                raise SchemaError("schema version 5 database requires the explicit offline migration")
            _verify_v5(conn)
            _apply_merchant_layer(conn, CORRECTION_SCHEMA_VERSION)
            _apply_audit_layer(conn, CORRECTION_SCHEMA_VERSION)
        elif version == MERCHANT_SCHEMA_VERSION:
            if migrate_legacy is not True:
                raise SchemaError("schema version 6 database requires the explicit offline migration")
            _verify_v6(conn)
            _apply_audit_layer(conn, MERCHANT_SCHEMA_VERSION)
        elif version != SCHEMA_VERSION:
            raise SchemaError(f"unsupported schema version {version}")
        if version != SCHEMA_VERSION:
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        conn.execute("COMMIT")
    except BaseException:
        if conn.in_transaction:
            conn.execute("ROLLBACK")
        raise
    verify_current(conn)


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
