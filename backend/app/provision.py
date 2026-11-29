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


def require_mock_database(database) -> None:
    """Public read-only precheck for the M9 mock-only operator commands (no write before it)."""
    _readonly_mock_precheck(database)


#: M9 two-merchant fixture (docs/72 §9): synthetic, unowned second receiver.
SYNTHETIC_RECEIVER_2 = "0:" + "2" * 64
#: Synthetic Telegram ids (never real accounts) for the shared and merchant-2-only customers.
FIXTURE_TELEGRAM_IDS = {"alex": 1001, "maria_santos": 1006, "lina_k": 1009}


def write_key_file(path, key: str) -> None:
    """Write a merchant key DURABLY to a NEW file with mode 0600 (refuses an existing path).

    Every byte is written (short writes are continued), the file and its directory are fsynced and the
    file is closed before this returns. On any failure the partial file is removed and the error is
    re-raised, so a caller that writes the key BEFORE committing its hash never commits a credential
    whose only copy was lost (M11 audit repair)."""
    data = (key + "\n").encode("ascii")
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), 0o600)
    created = True
    try:
        try:
            os.fchmod(fd, 0o600)
            view = memoryview(data)
            while view:
                written = os.write(fd, view)
                if not isinstance(written, int) or written <= 0:
                    raise OSError(errno.EIO, "key file write made no progress")
                view = view[written:]
            os.fsync(fd)
        finally:
            os.close(fd)
        _fsync_dir(Path(path).resolve().parent)
        created = False
    finally:
        if created:
            _unlink_quiet(Path(path))


def commit_with_key_file(key_file, key: str, commit: Callable[[], Any]) -> Any:
    """Recoverable credential protocol: the key file (if any) is made durable FIRST, then ``commit`` stores
    the key's hash. A failed write commits nothing; a failed commit removes the key file. A crash between
    the two leaves only a key file whose hash is unknown to Till (harmless; rerun or rotate)."""
    if key_file is not None:
        write_key_file(key_file, key)
    try:
        return commit()
    except BaseException:
        if key_file is not None:
            _unlink_quiet(Path(key_file))
        raise


def telegram_start(engine, payload: str, telegram_id: int, username: str | None) -> dict:
    """Run the REAL ``BotAdapter.handle_update`` with a synthetic private-chat ``/start <payload>``
    update (mock databases only; the caller checks). No message is sent."""
    import asyncio
    from .telegram import BotAdapter, MockTelegramTransport
    sender = {"id": telegram_id, "is_bot": False, "first_name": "Synthetic"}
    if username:
        sender["username"] = username
    update = {"update_id": 1, "message": {"message_id": 1, "text": f"/start {payload}", "from": sender,
                                          "chat": {"id": telegram_id, "type": "private"}}}
    return asyncio.run(BotAdapter(MockTelegramTransport(), "http://127.0.0.1:8000").handle_update(engine, update))


def add_two_merchants(database, *, key_file=None, engine_factory=None) -> dict[str, Any]:
    """Mock-only, idempotent ``python -m app.demo_fixtures --two-merchants`` (docs/72 §9).

    Keeps merchant 1 and its roster (adds the demo roster as ``add_demo_customers`` does, plus
    ``maria_santos`` through the legacy ``s_1`` start), and adds merchant 2, "Noor Bakery
    (SIMULATION)", Europe/London, receiver ``SYNTHETIC_RECEIVER_2``, created with its profile,
    console key, ``simulation_empty`` boundary and checkpoint in one transaction. Merchant 2's
    members join through the real ``telegram-start`` path with merchant 2's slug: the shared
    ``alex`` and ``maria_santos`` and the merchant-2-only ``lina_k``. The key is returned only when
    merchant 2 is created by this call (or written 0600 to ``key_file``); a re-run creates nothing.
    """
    from . import merchant_contracts as mc
    from . import merchants
    from .orders import OrderEngine
    _readonly_mock_precheck(database)
    key = None
    with (engine_factory or OrderEngine)(database) as engine:
        require_mock_seller(engine)
        for telegram_id, username in DEMO_CUSTOMERS:
            engine.upsert_customer(1, telegram_id, telegram_id, username)
        ids = FIXTURE_TELEGRAM_IDS
        telegram_start(engine, mc.LEGACY_ONBOARDING_PAYLOAD, ids["maria_santos"], "maria_santos")
        existing = [m for m in engine.merchants() if m["wallet_address"] == SYNTHETIC_RECEIVER_2]
        if existing:
            merchant = existing[0]
        else:
            if key_file is not None and os.path.lexists(key_file):
                raise RuntimeError("Refusing fixtures: the key file already exists; choose a new path")
            key = merchants.new_key()
            merchant = commit_with_key_file(key_file, key, lambda: engine.register_merchant(
                mc.FIXTURE_MERCHANT_2_NAME, SYNTHETIC_RECEIVER_2, mc.FIXTURE_MERCHANT_2_TIMEZONE,
                key_hash=merchants.key_hash(key)))
        payload = merchants.onboarding_payload(merchant["onboarding_slug"])
        for username in mc.FIXTURE_SHARED_CUSTOMERS + mc.FIXTURE_MERCHANT_2_ONLY:
            result = telegram_start(engine, payload, ids[username], username)
            if result["action"] != "upserted" or result["seller_id"] != merchant["id"]:
                raise RuntimeError("Refusing fixtures: merchant 2 onboarding did not resolve")
        return {"merchant": merchant, "merchant_key": None if key_file is not None else key,
                "key_file": None if key is None else key_file,
                "rosters": {1: engine.customer_roster(1), merchant["id"]: engine.customer_roster(merchant["id"])}}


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
                               fault: Callable[[str], None] | None = None, audit=None, **bounds) -> dict:
    """Two-phase commit of the audited boundary into a NEW database file (atomic publish).

    ``confirm`` is ``<head_lt>:<plan_digest>`` exactly as printed by the plan
    (``empty:<digest>`` for an empty account). ``fault`` is a test-only seam called
    with each step name. ``audit`` (M12, a ``provisioning_audit.OperatorContext`` with action
    ``provision``) commits the provisioning audit row in the boundary's own transaction.
    Returns the redacted boundary summary.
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
                engine.provision_boundary(TESTNET_SELLER_NAME, capture, want_digest, audit=audit)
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


# ---------------------------------------------------------------------------
# M11 (docs/84): operator-approved additional testnet merchants
# ---------------------------------------------------------------------------
#
# Two phases, like the bootstrap: ``plan_merchant`` is read-only (database opened read-only, one
# paced capture of the NEW receiver, nothing written) and prints a ``<head_lt>:<approval_digest>``
# value; ``provision_merchant`` re-validates, recaptures, recomputes the approval and refuses any
# difference (plan_mismatch), re-reads the head (head_moved), then commits the merchant, its immutable
# boundary, evidence, checkpoint and console-key hash in ONE engine transaction. Every input check,
# including secret-like text and duplicate wallets, runs before any credential is read or any service is
# contacted. There is no HTTP route for this and no spending authority is ever accepted.

MERCHANT_APPROVAL_VERSION = "till-merchant-approval.v1"


def _merchant_inputs(name, wallet, timezone_name):
    """Validated ``(display_name, canonical_receiver, timezone)``; key material refused first, never echoed."""
    from . import merchants
    for value in (wallet, name, timezone_name):
        merchants.refuse_secret_like(value)
    receiver = merchants.validate_wallet(wallet)  # seed phrase / private key / mainnet tags refused
    display = merchants.validate_display_name(name)
    zone = merchants.validate_timezone(timezone_name)
    return display, receiver, zone


def _readonly_live_state(config, receiver) -> str:
    """Verify (read-only) that ``config`` names an existing verified testnet database that can take
    ``receiver``; return the merchant-state digest the approval binds to. Writes nothing."""
    from . import db, merchants
    from .orders import OrderEngine
    path = Path(config.database_path)
    if not path.is_file():
        raise boundary.CaptureRefused("database_missing", "provision the bootstrap testnet database first")
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    except sqlite3.Error:
        raise boundary.CaptureRefused("database_unreadable", "the database cannot be opened read-only") from None
    try:
        conn.row_factory = sqlite3.Row
        if conn.execute("PRAGMA user_version").fetchone()[0] != db.SCHEMA_VERSION:
            raise boundary.CaptureRefused("database_schema", "the database is not at the current schema; "
                                          "migrate it offline first")
        db.verify_current(conn)
        seller = conn.execute("SELECT wallet_address, network FROM sellers WHERE id = 1").fetchone()
        if seller is None or seller["wallet_address"] != config.canonical_receiver \
                or seller["network"] != config.network:
            raise boundary.CaptureRefused("database_mismatch", "the database does not belong to this configuration")
        if receiver == config.canonical_receiver:
            raise merchants.MerchantError("wallet_in_use", merchants.MSG_WALLET_IN_USE, 409)
        problem = OrderEngine.additional_merchant_problem(conn, receiver)
        if problem is not None:
            if problem[0] == "wallet_in_use":
                raise merchants.MerchantError("wallet_in_use", merchants.MSG_WALLET_IN_USE, 409)
            raise boundary.CaptureRefused(problem[0], problem[1])
        return OrderEngine.merchant_state_digest(conn)
    except db.SchemaError:
        raise boundary.CaptureRefused("database_unverified", "the database does not verify") from None
    finally:
        conn.close()


def merchant_preflight(config, name, wallet, timezone_name):
    """All local checks of both phases; no credential read, no service contact, no write."""
    _require_testnet(config)
    display, receiver, zone = _merchant_inputs(name, wallet, timezone_name)
    state = _readonly_live_state(config, receiver)
    return display, receiver, zone, state


def merchant_approval(capture, display_name, timezone_name, state) -> dict:
    """The approval record: receiver, kind, head and plan digest of the capture, the merchant's name and
    IANA zone, and the database state it was planned against."""
    return {"approval_version": MERCHANT_APPROVAL_VERSION, "network": boundary.NETWORK,
            "receiver": capture.receiver, "kind": capture.kind,
            "head": None if capture.head is None else {"tx_hash": capture.head[0], "tx_lt": capture.head[1]},
            "plan_digest": capture.plan_digest, "display_name": display_name, "timezone": timezone_name,
            "database_state": state}


def approval_digest(approval: dict) -> str:
    from . import history
    return history.digest_of(approval)


def merchant_confirmation(capture, digest: str) -> str:
    return f"{'empty' if capture.head is None else capture.head[1]}:{digest}"


def parse_merchant_confirmation(value) -> tuple[str | None, str]:
    try:
        return boundary.parse_confirmation(value)
    except boundary.CaptureRefused:
        raise boundary.CaptureRefused("confirmation_invalid", "--confirm-merchant must be "
                                      "<head_lt>:<approval_digest> exactly as printed by merchant-plan") from None


def plan_merchant(config, client, name, wallet, timezone_name, *, clock, **bounds) -> dict:
    """Read-only plan for an additional merchant: preflight, one paced capture. Creates nothing."""
    display, receiver, zone, state = merchant_preflight(config, name, wallet, timezone_name)
    capture = boundary.capture_boundary(boundary.paced(client), receiver, clock=clock, **bounds)
    approval = merchant_approval(capture, display, zone, state)
    digest = approval_digest(approval)
    return {"capture": capture, "approval": approval, "approval_digest": digest,
            "confirmation": merchant_confirmation(capture, digest)}


def provision_merchant(config, client, name, wallet, timezone_name, confirm, *, clock, key_file=None,
                       engine_factory=None, fault=None, audit=None, **bounds) -> dict:
    """Commit the approved merchant (all or nothing). Returns ``{"merchant", "boundary", "merchant_key",
    "key_file"}``; the key is returned only when no ``key_file`` was given (print it once).

    ``audit`` (M12, an ``OperatorContext`` with action ``merchant-provision``) commits the provisioning
    audit row, bound to the recomputed approval digest, in the merchant's own transaction."""
    from . import merchants
    from .orders import OrderEngine
    _require_testnet(config)
    want_lt, want_digest = parse_merchant_confirmation(confirm)
    display, receiver, zone, state = merchant_preflight(config, name, wallet, timezone_name)
    if key_file is not None and os.path.lexists(key_file):
        raise boundary.CaptureRefused("key_file_exists", "the key file already exists; choose a new path")
    hook = fault or (lambda step: None)
    client = boundary.paced(client)
    target = Path(config.database_path)
    lock = _Lock(target.parent / f".{target.name}.merchant.lock")
    lock.acquire()
    key_written = committed = False
    try:
        hook("lock")
        capture = boundary.capture_boundary(client, receiver, clock=clock, **bounds)
        hook("recapture")
        digest = approval_digest(merchant_approval(capture, display, zone, state))
        head_lt = None if capture.head is None else capture.head[1]
        if head_lt != want_lt or digest != want_digest:
            raise boundary.CaptureRefused("plan_mismatch", "the recaptured history, merchant details or database "
                                          "state differ from the approved plan; run merchant-plan again")
        if boundary.reread_head(client, receiver) != capture.head:
            raise boundary.CaptureRefused("head_moved", "account head changed before commit; run merchant-plan again")
        hook("head_reread")
        key = merchants.new_key()
        if key_file is not None:
            write_key_file(key_file, key)  # durable BEFORE the hash is committed; removed on any failure
            key_written = True
        hook("key_file")
        engine = (engine_factory or (lambda p: OrderEngine(p, clock=clock)))(target)
        try:
            previous = engine._history_fault
            engine._history_fault = hook
            try:
                result = engine.provision_additional_merchant(
                    display, zone, capture, capture.plan_digest, expected_state=state,
                    key_hash=merchants.key_hash(key), audit=None if audit is None else audit.with_approval(digest))
            finally:
                engine._history_fault = previous
        except DomainError as exc:
            if isinstance(exc, merchants.MerchantError):
                raise
            text = str(exc)
            code = text[text.find("(") + 1:text.find(")")] if text.startswith("Provisioning refused (") else "refused"
            raise boundary.CaptureRefused(code, text) from None
        finally:
            engine.close()
        committed = True
        hook("commit")
        return {**result, "merchant_key": None if key_file is not None else key, "key_file": key_file}
    except BaseException:
        if key_written and not committed:
            _unlink_quiet(Path(key_file))  # never leave a key for a merchant that was not committed
        raise
    finally:
        lock.release()


_BACKUP_VERIFIERS = {}  # filled lazily: schema version -> exact verifier of that released schema


def _verify_schema(conn, label: str) -> int:
    """Exact verification of a current (v7) or historical (v1..v6) Till schema; refuse anything else."""
    from . import db
    if not _BACKUP_VERIFIERS:
        _BACKUP_VERIFIERS.update({db.LEGACY_SCHEMA_VERSION: db._verify_v1, db.JOURNAL_SCHEMA_VERSION: db._verify_v2,
                                  db.BOUNDARY_SCHEMA_VERSION: db._verify_v3,
                                  db.RECONCILIATION_SCHEMA_VERSION: db._verify_v4,
                                  db.CORRECTION_SCHEMA_VERSION: db._verify_v5,
                                  db.MERCHANT_SCHEMA_VERSION: db._verify_v6, db.SCHEMA_VERSION: db.verify_current})
    if [tuple(r) for r in conn.execute("PRAGMA integrity_check").fetchall()] != [("ok",)]:
        raise ValueError(f"{label} failed integrity_check")
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    verifier = _BACKUP_VERIFIERS.get(version)
    if verifier is None:
        raise ValueError(f"{label} has an unsupported schema version")
    try:
        verifier(conn)
    except db.SchemaError:
        raise ValueError(f"{label} does not verify as a Till schema v{version} database") from None
    return version


def _table_rows(conn, table: str) -> dict:
    """Multiset of complete rows (every column, typed) of one table."""
    from collections import Counter
    rows = Counter()
    for row in conn.execute(f'SELECT * FROM "{table}"'):
        rows[tuple((type(v).__name__, v.hex() if isinstance(v, bytes) else v) for v in tuple(row))] += 1
    return rows


def compare_backup(live_path, backup_path, *, expected_receiver: str | None = None) -> dict:
    """Read-only restore rehearsal (docs/84; M11 audit repair: fail closed).

    Each file is read inside ONE read transaction (a consistent snapshot even while Till writes in WAL
    mode). Both must pass ``integrity_check`` and the exact verifier of their schema version (v1..v7);
    both must be the same database (seller 1 identity, network, receiver and creation time; and, when
    given, the configured receiver). Then EVERY table present in either file is compared row by row over
    every column, so a same-key change (a rotated key hash, a revoked or expired session, a suspended
    merchant, an edited order or notification state, an allocation, a moved checkpoint) counts exactly
    like a lost row. ``safe_to_restore_without_loss`` is True only when the live data is fully
    contained in the backup with no difference at all. Only per-table summary counts are reported:
    ``live_only`` rows (lost by a restore) and ``backup_only`` rows (a same-key change appears in both).
    Neither file is written; restoring stays a manual, stopped-service step with the matching binary."""
    if not live_path or not backup_path:
        raise ValueError("give both the database and the backup file")
    paths = {"database": Path(live_path), "backup": Path(backup_path)}
    for label, path in paths.items():
        if not path.is_file():
            raise ValueError(f"{label} file not found")
    conns = {}
    try:
        for label, path in paths.items():
            try:
                conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
                conn.row_factory = sqlite3.Row
                conns[label] = conn
                conn.execute("BEGIN")  # deferred: the first read below pins this file's snapshot
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            except sqlite3.Error:
                raise ValueError(f"{label} is not a readable SQLite database") from None
        try:
            versions = {label: _verify_schema(conn, label) for label, conn in conns.items()}
            identity = {}
            for label, conn in conns.items():
                row = conn.execute("SELECT id, network, wallet_address, created_at FROM sellers WHERE id = 1").fetchone()
                identity[label] = None if row is None else tuple(row)
            if identity["database"] is None or identity["database"] != identity["backup"]:
                raise ValueError("the backup belongs to a different database (bootstrap merchant differs)")
            if expected_receiver is not None and identity["database"][2] != expected_receiver:
                raise ValueError("the database does not belong to this configuration")
            tables = {}
            for label, conn in conns.items():
                tables[label] = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type = 'table' AND name NOT LIKE 'sqlite_stat%'")}
            differences: dict[str, dict] = {}
            for table in sorted(tables["database"] | tables["backup"]):
                live_rows = _table_rows(conns["database"], table) if table in tables["database"] else {}
                kept_rows = _table_rows(conns["backup"], table) if table in tables["backup"] else {}
                from collections import Counter
                live_only = sum((Counter(live_rows) - Counter(kept_rows)).values())
                backup_only = sum((Counter(kept_rows) - Counter(live_rows)).values())
                if live_only or backup_only or (table in tables["database"]) != (table in tables["backup"]):
                    differences[table] = {"live_only": live_only, "backup_only": backup_only}
            schema = {label: [tuple(r) for r in conn.execute(
                "SELECT type, name, sql FROM sqlite_master ORDER BY type, name")] for label, conn in conns.items()}
        except sqlite3.Error:
            raise ValueError("database or backup could not be read consistently") from None
        same_schema = versions["database"] == versions["backup"] and schema["database"] == schema["backup"]
        return {"database_schema_version": versions["database"], "backup_schema_version": versions["backup"],
                "backup_verified": True, "same_schema": same_schema, "differences": differences,
                "safe_to_restore_without_loss": same_schema and not differences}
    finally:
        for conn in conns.values():
            try:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
            finally:
                conn.close()
