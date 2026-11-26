"""Explicit provisioning: synthetic demo seller, and the audited one-time testnet boundary (M6D).

Mock provisioning (``python -m app.cli provision``) is unchanged for the user: it
creates the synthetic seller and an empty initial boundary, now recorded as an
immutable ``simulation_empty`` provisioning boundary (no wallets, credentials or
service calls; nothing is excluded).

Testnet provisioning (docs/39 §3.3) is two-phase and never touches an existing
database: :func:`plan_testnet` is read-only and creates no file;
:func:`provision_testnet_database` recaptures, refuses any difference from the
acknowledged ``<head_lt>:<plan_digest>``, and builds the database in a temporary
file next to the target, publishing it with ``os.link`` only after it is
committed, integrity-checked, cleanly closed, re-verified read-only and the head
has been independently re-read. The final path never holds a partial database:

1. refuse if the final path or any SQLite sidecar exists;
2. take an exclusive lock (``flock`` on ``.<name>.provision.lock`` in the target
   directory; a concurrent provisioner is refused);
3. remove a stale temporary file left by a killed earlier run (only under the
   lock), then create the temporary database with ``O_CREAT | O_EXCL``;
4. recapture the complete history and require the acknowledged head and digest;
5. one ``BEGIN IMMEDIATE`` transaction: seller, boundary, evidence, checkpoint;
6. ``PRAGMA integrity_check``; ``wal_checkpoint(TRUNCATE)``; rollback-journal
   mode; clean close (no ``-wal``/``-shm`` may remain);
7. reopen read-only and recompute every digest (:func:`app.boundary.verify_database`);
8. independent head re-read: must equal the boundary head;
9. ``fsync`` the file; ``os.link`` to the final path (fails if it exists, so
   nothing is ever overwritten); ``fsync`` the directory; unlink the temporary
   name; ``fsync`` the directory again.

Any failure removes the temporary file (and, if the link was already made, the
final name that points at the same inode) and the lock. A ``SIGKILL`` can leave
only the temporary/lock files, never a partial final database; after a kill
between link and cleanup the final path holds the complete verified database.
"""
from __future__ import annotations

import errno
import fcntl
import os
from pathlib import Path
import sqlite3
from typing import Any, Callable

from . import boundary
from .contracts import Checkpoint, DomainError
from .orders import SYNTHETIC_RECEIVER

SIDECARS = ("-wal", "-shm", "-journal")
TESTNET_SELLER_NAME = "Till TESTNET DEMO"


def provision_mock(engine):
    seller = engine.provision_seller("Sam's Coffee (SIMULATION)", SYNTHETIC_RECEIVER)
    engine.upsert_customer(1, 1001, 1001, "alex")
    if engine.get_checkpoint(1) is None:
        engine.initialize_checkpoint(1, Checkpoint(None, None))  # records simulation_empty
    return seller


def require_mock_seller(engine):
    try:
        seller = engine.get_seller(1)
    except DomainError as exc:
        raise RuntimeError("Provision first: python -m app.cli provision") from exc
    if seller["wallet_address"] != SYNTHETIC_RECEIVER or engine.get_checkpoint(1) is None:
        raise RuntimeError("Mock mode requires its explicitly provisioned synthetic receiver/checkpoint")


#: Mock-only demo roster (docs/52): synthetic Telegram ids/chat ids, never real accounts.
DEMO_CUSTOMERS = (
    (1002, "maria_coffee_roasters"),
    (1003, "bob"),
    (1004, "merchant_vip_customer_dubai_2026"),  # 32 characters: longest Telegram username
)


def _readonly_mock_precheck(database) -> None:
    """Refuse before any write unless the file is an existing provisioned mock database."""
    path = Path(database)
    if not path.is_file():
        raise RuntimeError("Refusing fixtures: database file not found (fixtures never create one)")
    try:
        # ``immutable=1``: read the main file without locks or creating -wal/-shm sidecars, so
        # a refused database is left byte-identical. Seller 1's receiver and its checkpoint are
        # written once at provisioning; an unreadable or uncheckpointed state only refuses.
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro&immutable=1", uri=True)
    except sqlite3.Error:
        raise RuntimeError("Refusing fixtures: database cannot be opened read-only") from None
    try:
        seller = conn.execute("SELECT wallet_address FROM sellers WHERE id = 1").fetchone()
        checkpoint = conn.execute("SELECT 1 FROM watcher_checkpoints WHERE seller_id = 1").fetchone()
    except sqlite3.Error:
        raise RuntimeError("Refusing fixtures: not a provisioned Till database") from None
    finally:
        conn.close()
    if seller is None or seller[0] != SYNTHETIC_RECEIVER or checkpoint is None:
        raise RuntimeError("Refusing fixtures: mock-only; the database is not the provisioned synthetic mock seller")


def add_demo_customers(database, engine_factory=None) -> list[dict[str, Any]]:
    """Mock-only, idempotent: register the demo roster to seller 1 (``python -m app.demo_fixtures``).

    Refuses (before any write) unless ``database`` is the provisioned mock seller: the
    synthetic unowned receiver and its checkpoint. A testnet-demo database always has a
    real receiver, so it is refused. Creates no order, payment or other record.
    """
    _readonly_mock_precheck(database)
    from .orders import OrderEngine
    with (engine_factory or OrderEngine)(database) as engine:
        require_mock_seller(engine)
        for telegram_id, username in DEMO_CUSTOMERS:
            engine.upsert_customer(1, telegram_id, telegram_id, username)
        return engine.customer_roster(1)


def _require_testnet(config):
    from .config import AppConfig, TESTNET_DEMO
    if not isinstance(config, AppConfig) or config.mode != TESTNET_DEMO:
        raise ValueError("Testnet provisioning requires a validated testnet-demo configuration")


def provision_testnet(engine, config, capture, acknowledged_plan_digest=None):
    """Record the audited boundary of ``capture`` in an open (pristine) engine database.

    ``capture`` must be a complete :class:`app.boundary.BoundaryCapture`; a bare
    checkpoint is refused (no evidence-free non-empty boundary exists). Prefer
    :func:`provision_testnet_database`, which also guarantees file atomicity.
    """
    _require_testnet(config)
    if not isinstance(capture, boundary.BoundaryCapture):
        raise ValueError("Testnet provisioning requires a complete audited boundary capture")
    if capture.receiver != config.canonical_receiver:
        raise ValueError("Captured history belongs to a different receiver")
    digest = capture.plan_digest if acknowledged_plan_digest is None else acknowledged_plan_digest
    try:
        return engine.provision_boundary(TESTNET_SELLER_NAME, capture, digest)
    except DomainError as exc:
        raise ValueError(f"Receiver is already provisioned or provisioning was refused: {exc}") from None


def existing_paths(target: Path) -> list[Path]:
    return [p for p in [target] + [Path(str(target) + s) for s in SIDECARS] if os.path.lexists(p)]


def plan_testnet(config, client, *, clock, **bounds) -> boundary.BoundaryCapture:
    """Read-only plan: refuses an existing database path/sidecar; creates no file."""
    _require_testnet(config)
    target = Path(config.database_path)
    if existing_paths(target):
        raise boundary.CaptureRefused("database_exists", "Provisioning requires a new database path; preserve "
                                      "existing databases and checkpoints")
    client = boundary.paced(client)
    return boundary.capture_boundary(client, config.canonical_receiver, clock=clock, **bounds)


def _fsync_dir(directory: Path) -> None:
    fd = os.open(directory, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _fsync_file(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _unlink_quiet(path: Path) -> None:
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


class _Lock:
    """Exclusive provisioning lock in the target directory (flock; stale-safe)."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.fd: int | None = None

    def acquire(self) -> None:
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            os.close(fd)
            if exc.errno in (errno.EAGAIN, errno.EACCES, errno.EWOULDBLOCK):
                raise boundary.CaptureRefused("concurrent_provisioning",
                                              "another provisioning run holds the lock") from None
            raise
        try:
            if (os.fstat(fd).st_dev, os.fstat(fd).st_ino) != (os.stat(self.path).st_dev, os.stat(self.path).st_ino):
                raise boundary.CaptureRefused("concurrent_provisioning", "provisioning lock was replaced")
        except (OSError, boundary.CaptureRefused):
            os.close(fd)
            raise boundary.CaptureRefused("concurrent_provisioning", "provisioning lock was replaced") from None
        self.fd = fd

    def release(self) -> None:
        if self.fd is None:
            return
        try:
            _unlink_quiet(self.path)  # unlinked while still held: no orphaned-lock race
        finally:
            os.close(self.fd)
            self.fd = None


def _close_cleanly(path: Path) -> None:
    conn = sqlite3.connect(path, isolation_level=None)
    try:
        if conn.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
            raise boundary.CaptureRefused("integrity_check_failed", "temporary database failed integrity_check")
        busy = conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
        if busy is None or busy[0] != 0:
            raise boundary.CaptureRefused("wal_checkpoint_failed", "WAL checkpoint did not complete")
        if conn.execute("PRAGMA journal_mode = DELETE").fetchone()[0].lower() != "delete":
            raise boundary.CaptureRefused("wal_checkpoint_failed", "could not leave WAL mode cleanly")
    finally:
        conn.close()
    leftovers = [s for s in SIDECARS if os.path.lexists(str(path) + s)]
    if leftovers:
        raise boundary.CaptureRefused("unclean_close", "temporary database left SQLite sidecar files")


def _reverify_readonly(path: Path, capture: boundary.BoundaryCapture) -> dict:
    from . import db
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True, isolation_level=None)
    try:
        conn.row_factory = sqlite3.Row
        if conn.execute("PRAGMA user_version").fetchone()[0] != db.SCHEMA_VERSION:
            raise boundary.CaptureRefused("reverify_failed", "temporary database has the wrong schema version")
        db.verify_current(conn)
        row = conn.execute("SELECT * FROM provisioning_boundary").fetchall()
        if len(row) != 1 or row[0]["plan_digest"] != capture.plan_digest or row[0]["kind"] != capture.kind \
                or (row[0]["head_tx_hash"], row[0]["head_tx_lt"]) != (capture.head or (None, None)):
            raise boundary.CaptureRefused("reverify_failed", "re-read boundary differs from the acknowledged plan")
        evidence = conn.execute("SELECT position, raw_json, raw_sha256 FROM pre_boundary_evidence "
                                "ORDER BY position").fetchall()
        if [(e["position"], e["raw_json"], e["raw_sha256"]) for e in evidence] != \
                [(r.position, r.raw_text, r.raw_sha256) for r in capture.rows]:
            raise boundary.CaptureRefused("reverify_failed", "re-read evidence differs from the captured rows")
        checkpoint = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints WHERE seller_id = 1").fetchone()
        if checkpoint is None or (checkpoint["tx_hash"], checkpoint["tx_lt"]) != (capture.head or (None, None)):
            raise boundary.CaptureRefused("reverify_failed", "re-read checkpoint differs from the boundary head")
        for table in ("payments", "orders", "history_evidence", "history_assessments", "history_dispositions",
                      "history_batches"):
            if conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]:
                raise boundary.CaptureRefused("reverify_failed", f"new database unexpectedly has {table} rows")
        return boundary.summary(conn, 1)
    except db.SchemaError as exc:
        raise boundary.CaptureRefused("reverify_failed", f"re-verification failed: {exc}") from None
    finally:
        conn.close()


def provision_testnet_database(config, client, confirm: str, *, clock, engine_factory=None,
                               fault: Callable[[str], None] | None = None, **bounds) -> dict:
    """Two-phase commit of the audited boundary into a NEW database file (atomic publish).

    ``confirm`` is ``<head_lt>:<plan_digest>`` exactly as printed by the plan
    (``empty:<digest>`` for an empty account). ``fault`` is a test-only seam called
    with each step name. Returns the redacted boundary summary.
    """
    from .orders import OrderEngine
    _require_testnet(config)
    want_lt, want_digest = boundary.parse_confirmation(confirm)
    # One paced reader for every provider read in this run (capture pages, both head re-reads).
    client = boundary.paced(client)
    hook = fault or (lambda step: None)
    target = Path(config.database_path)
    directory = target.parent
    if existing_paths(target):
        raise boundary.CaptureRefused("database_exists", "Provisioning requires a new database path; preserve "
                                      "existing databases and checkpoints")
    if not directory.is_dir():
        raise boundary.CaptureRefused("directory_missing", "the database directory does not exist")
    lock = _Lock(directory / f".{target.name}.provision.lock")
    temp = directory / f".{target.name}.provision-tmp"
    temp_paths = [temp] + [Path(str(temp) + s) for s in SIDECARS]
    temp_id = None  # (st_dev, st_ino) of our temporary database once created
    lock.acquire()
    try:
        hook("lock")
        if existing_paths(target):
            raise boundary.CaptureRefused("database_exists", "the database path appeared during provisioning")
        for stale in temp_paths:  # left by a killed earlier run; safe only under the lock
            _unlink_quiet(stale)
        fd = os.open(temp, os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0), 0o600)
        try:
            info = os.fstat(fd)
            temp_id = (info.st_dev, info.st_ino)
        finally:
            os.close(fd)
        hook("temp_create")
        capture = boundary.capture_boundary(client, config.canonical_receiver, clock=clock, **bounds)
        hook("recapture")
        head_lt = None if capture.head is None else capture.head[1]
        if head_lt != want_lt or capture.plan_digest != want_digest:
            raise boundary.CaptureRefused("plan_mismatch", "recaptured history differs from the acknowledged plan "
                                          "(head or evidence changed); run provision-plan again")
        engine = (engine_factory or (lambda p: OrderEngine(p, clock=clock)))(temp)
        try:
            previous_fault = engine._history_fault
            engine._history_fault = lambda stage: hook(stage)
            try:
                engine.provision_boundary(TESTNET_SELLER_NAME, capture, want_digest)
            finally:
                engine._history_fault = previous_fault
            hook("commit")
        finally:
            engine.close()
        _close_cleanly(temp)
        hook("integrity_check")
        summary = _reverify_readonly(temp, capture)
        hook("reopen_verify")
        if boundary.reread_head(client, config.canonical_receiver) != capture.head:
            raise boundary.CaptureRefused("head_moved", "account head changed before publishing; nothing was "
                                          "provisioned, run provision-plan again")
        hook("head_reread")
        _fsync_file(temp)
        hook("fsync")
        try:
            os.link(temp, target)
        except FileExistsError:
            raise boundary.CaptureRefused("database_exists", "the database path appeared; nothing was "
                                          "overwritten") from None
        hook("link")
        _fsync_dir(directory)
        hook("dir_fsync")
        os.unlink(temp)
        _fsync_dir(directory)
        hook("unlink_temp")
        return summary
    except BaseException:
        try:
            info = os.lstat(target)
            if temp_id is not None and (info.st_dev, info.st_ino) == temp_id:
                _unlink_quiet(target)  # our own link: never leave a published name on failure
        except OSError:
            pass
        for path in temp_paths:
            _unlink_quiet(path)
        try:
            _fsync_dir(directory)
        except OSError:
            pass
        raise
    finally:
        lock.release()
