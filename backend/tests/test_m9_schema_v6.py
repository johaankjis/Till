"""M9 schema v6, the multi-merchant layer (docs/72 §3): creation, migration from synthetic v1..v5
databases with an identical ledger digest, the old binary refusing v6, backup/restore rollback,
atomicity and the startup checks. Synthetic data and temporary files only; no network.

The "old binary" is the exact pre-M9 application code (commit a013d4e, schema v5) extracted with
``git archive`` into a temporary directory and run in a subprocess.
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest

from app import db, merchants
from app import merchant_contracts as mc
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
OLD_COMMIT = "a013d4e"
TS = "2026-11-25T16:00:00Z"
START = datetime(2026, 11, 25, 16, tzinfo=timezone.utc)  # 20:00 Asia/Dubai


# --------------------------------------------------------------------------- helpers

def raw_conn(path):
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    return conn


def user_version(path):
    conn = raw_conn(path)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def ledger_digest(path):
    conn = raw_conn(path)
    try:
        return db.merchant_ledger_digest(conn)
    finally:
        conn.close()


def rows(path, sql, params=()):
    conn = raw_conn(path)
    try:
        return [tuple(r) for r in conn.execute(sql, params)]
    finally:
        conn.close()


def _data(conn, *, payments=True, second_seller=False):
    conn.execute("INSERT INTO sellers VALUES (1, 'Sam''s Coffee (SIMULATION)', 'testnet', ?, ?)", (SYNTHETIC_RECEIVER, TS))
    conn.execute("INSERT INTO customers VALUES (1001, 'alex', 1001, ?)", (TS,))
    conn.execute("INSERT INTO seller_customers VALUES (1, 1001, ?)", (TS,))
    if second_seller:
        conn.execute("INSERT INTO sellers VALUES (2, 'Other', 'testnet', ?, ?)", ("0:" + "3" * 64, TS))
        conn.execute("INSERT INTO seller_customers VALUES (2, 1001, ?)", (TS,))
    conn.execute("INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, amount_nano, status, "
                 "created_at, expires_at, telegram_sync_pending) VALUES ('TILL-AAAAAAAAAAAA', 'd1', 1, 1001, 'alex', "
                 "10, 'pending', ?, '2026-11-25T16:10:00Z', 1)", (TS,))
    if payments:
        conn.execute("INSERT INTO watcher_checkpoints VALUES (1, 'legacyhead', '43', ?)", (TS,))
        conn.execute("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                     "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                     "('testnet', 1, ?, 'legacyhash1', '41', ?, ?, 4, 'TILL-AAAAAAAAAAAA', 'TILL-AAAAAAAAAAAA', "
                     "'TILL-AAAAAAAAAAAA', 'allocated')", (SYNTHETIC_RECEIVER, TS, TS))
        conn.execute("UPDATE orders SET status = 'underpaid' WHERE code = 'TILL-AAAAAAAAAAAA'")


def build_legacy(path: Path, version: int, *, second_seller=False) -> Path:
    """A synthetic v1..v4 file built from the unchanged layer scripts (as created at that version)."""
    conn = raw_conn(path)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("BEGIN IMMEDIATE")
    for statement in db._statements(db.SCHEMA_PATH.read_text()):
        conn.execute(statement)
    if version == 1:
        _data(conn, second_seller=second_seller)
    if version >= 2:
        db._apply_journal(conn, 0)
    if version == 2:
        _data(conn, second_seller=second_seller)
    if version >= 3:
        db._apply_boundary_layer(conn, 0)
    if version >= 4:
        db._apply_reconciliation_layer(conn, 0)
    if version >= 3:
        _data(conn, payments=False, second_seller=second_seller)
    conn.execute(f"PRAGMA user_version = {version}")
    conn.execute("COMMIT")
    conn.close()
    return path


@pytest.fixture(scope="module")
def old_backend(tmp_path_factory):
    """The pre-M9 (v5) application code at a013d4e, extracted from git."""
    if shutil.which("git") is None:
        pytest.skip("git is not available to extract the old binary")
    target = tmp_path_factory.mktemp("old-binary")
    archive = subprocess.run(["git", "-C", str(REPO), "archive", OLD_COMMIT, "backend/app"], capture_output=True,
                             timeout=60)
    if archive.returncode != 0:
        pytest.skip("the pre-M9 commit is not available in this checkout")
    subprocess.run(["tar", "-x", "-C", str(target)], input=archive.stdout, check=True, timeout=60)
    backend = target / "backend"
    assert "SCHEMA_VERSION = 5" in (backend / "app" / "db.py").read_text()
    return backend


def run_old(old_backend, script, *args):
    code = "import sys\nsys.path.insert(0, sys.argv[1])\n" + script
    return subprocess.run([sys.executable, "-c", code, str(old_backend), *map(str, args)], capture_output=True,
                          text=True, timeout=120, cwd=str(old_backend))


OLD_V5_SCRIPT = """
import json
from datetime import datetime, timezone
from app.contracts import PaymentObservation
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.provision import provision_mock
clock = ManualClock(datetime(2026, 11, 25, 16, tzinfo=timezone.utc))
codes = iter(["TILL-AAAAAAAAAAA" + c for c in "23456789"])
with OrderEngine(sys.argv[2], clock=clock, code_factory=lambda: next(codes)) as engine:
    provision_mock(engine)
    engine.upsert_customer(1, 1003, 1003, "bob")
    paid = engine.create_order(1, 1001, "alex", 3_000_000_000, "d-paid")
    engine.process_batch(1, [PaymentObservation(SYNTHETIC_RECEIVER, "h1", "101", "2026-11-25T16:00:00Z",
                                                3_000_000_000, paid["code"], "testnet")])
    under = engine.create_order(1, 1003, "bob", 2_000_000_000, "d-under")
    engine.process_batch(1, [PaymentObservation(SYNTHETIC_RECEIVER, "h2", "102", "2026-11-25T16:00:00Z",
                                                500_000_000, under["code"], "testnet")])
    engine.create_order(1, 1001, "alex", 250_000_000, "d-open")
    if len(sys.argv) > 3:
        engine.provision_seller("Second (SIMULATION)", "0:" + "3" * 64, seller_id=2)
    snap = engine.snapshot(1)
    print(json.dumps({"today": engine.today(1), "business_date": snap["business_date"], "timezone": snap["timezone"],
                      "today_snapshot": snap["today"], "open": [o["code"] for o in snap["open_orders"]]}))
"""


def build_v5_with_old_binary(old_backend, path, *, second_seller=False):
    args = [path] + (["two"] if second_seller else [])
    done = run_old(old_backend, OLD_V5_SCRIPT, *args)
    assert done.returncode == 0, done.stderr
    assert user_version(path) == 5
    return json.loads(done.stdout.strip().splitlines()[-1])


def quiet_migrate(path, capsys=None):
    from app import cli
    cli.migrate(str(path), True)
    return capsys.readouterr().out if capsys is not None else None


def assert_migrated(path, from_version, before, sellers):
    assert user_version(path) == db.SCHEMA_VERSION == 7 and mc.MERCHANT_SCHEMA_VERSION == 6
    assert ledger_digest(path) == before  # docs/72 §3: no existing row rewritten
    profiles = rows(path, "SELECT seller_id, timezone, status, onboarding_slug, created_at = updated_at "
                          "FROM merchant_profiles ORDER BY seller_id")
    assert [p[0] for p in profiles] == sellers
    assert all(p[1] == mc.DEFAULT_MIGRATED_TIMEZONE and p[2] == "active" and merchants.is_slug(p[3]) and p[4]
               for p in profiles)
    assert len({p[3] for p in profiles}) == len(profiles)
    assert rows(path, "SELECT count(*) FROM merchant_credentials") == [(0,)]  # no credential is created
    [origin] = rows(path, "SELECT origin, from_schema_version, profiles_created, ledger_digest, rule_version "
                          "FROM merchant_schema_origin")
    assert origin == (f"migrated_v{from_version}", from_version, len(sellers), before, mc.MERCHANT_RULE_VERSION)
    meta = dict(rows(path, "SELECT key, value FROM till_schema_meta"))
    assert meta == db.SCHEMA_META and meta["merchants"] == mc.MERCHANT_RULE_VERSION


# --------------------------------------------------------------------------- creation

def test_fresh_database_is_created_at_v6_with_the_exact_object_set(tmp_path):
    with OrderEngine(tmp_path / "fresh.db") as engine, engine.transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
        assert conn.execute("SELECT origin, from_schema_version, profiles_created FROM merchant_schema_origin"
                            ).fetchone()[:] == ("created_v6", 0, 0)
        tables, triggers = db._expected_objects(*db.CURRENT_SCRIPTS)
        assert {"merchant_profiles", "merchant_credentials", "merchant_schema_origin"} <= tables
        assert tables == db._objects(conn, "table") and triggers == db._objects(conn, "trigger")
    assert db.MIGRATABLE_VERSIONS == (1, 2, 3, 4, 5, 6)


def test_new_sellers_always_get_their_profile(tmp_path):
    with OrderEngine(tmp_path / "x.db") as engine:
        engine.provision_seller("One", SYNTHETIC_RECEIVER)
        engine.provision_seller("Two", "0:" + "4" * 64, seller_id=2)
        assert [(m["id"], m["timezone"], m["status"]) for m in engine.merchants()] == \
            [(1, "Asia/Dubai", "active"), (2, "Asia/Dubai", "active")]


# --------------------------------------------------------------------------- migration v1..v4 (synthetic)

@pytest.mark.parametrize("version", [1, 2, 3, 4])
@pytest.mark.parametrize("second_seller", [False, True], ids=["one-seller", "two-sellers"])
def test_synthetic_legacy_database_migrates_with_identical_ledger_digest(tmp_path, version, second_seller):
    path = build_legacy(tmp_path / f"v{version}.db", version, second_seller=second_seller)
    before = ledger_digest(path)
    with pytest.raises(db.SchemaError, match="offline audited migration to v7"):
        OrderEngine(path)  # never implicit
    assert user_version(path) == version and ledger_digest(path) == before
    with OrderEngine(path, migrate_legacy=True):
        pass
    assert_migrated(path, version, before, [1, 2] if second_seller else [1])
    with OrderEngine(path) as engine:  # a verified v6 database opens without the flag
        assert engine.merchant(1)["timezone"] == "Asia/Dubai"


# --------------------------------------------------------------------------- migration v5 (old binary)

def test_v5_single_merchant_database_from_the_old_binary_migrates_unchanged(tmp_path, old_backend, capsys):
    path = tmp_path / "v5.db"
    old = build_v5_with_old_binary(old_backend, path)
    before = ledger_digest(path)
    with pytest.raises(db.SchemaError, match="migrate --backup-verified"):
        OrderEngine(path)
    assert user_version(path) == 5 and ledger_digest(path) == before
    out = quiet_migrate(path, capsys)
    assert out.startswith("Schema v7 ready") and "merchant layer migrated_v5" in out
    assert "1 merchant profile(s) created (Asia/Dubai, active, no console key)" in out and "(identical)" in out
    assert_migrated(path, 5, before, [1])
    # Seller 1 behaviour is unchanged: same business day, time zone, totals and open orders.
    with OrderEngine(path, clock=ManualClock(START)) as engine:
        snap = engine.snapshot(1)
        assert engine.today(1) == old["today"]
        assert (snap["business_date"], snap["timezone"], snap["today"]) == \
            (old["business_date"], old["timezone"], old["today_snapshot"])
        assert [o["code"] for o in snap["open_orders"]] == old["open"]


def test_v5_database_with_two_sellers_gets_a_profile_for_every_seller(tmp_path, old_backend):
    path = tmp_path / "v5two.db"
    build_v5_with_old_binary(old_backend, path, second_seller=True)
    before = ledger_digest(path)
    quiet_migrate(path)
    assert_migrated(path, 5, before, [1, 2])


def test_the_old_binary_refuses_a_v6_database_and_leaves_it_unchanged(tmp_path, old_backend):
    path = tmp_path / "v5.db"
    build_v5_with_old_binary(old_backend, path)
    quiet_migrate(path)
    before = ledger_digest(path)
    done = run_old(old_backend, "from app.orders import OrderEngine\nOrderEngine(sys.argv[2])\n", path)
    assert done.returncode != 0 and "SchemaError: unsupported schema version 7" in done.stderr
    migrate = run_old(old_backend, "from app import cli\ncli.migrate(sys.argv[2], True)\n", path)
    assert migrate.returncode != 0 and "unsupported schema version 7" in migrate.stderr
    assert user_version(path) == 7 and ledger_digest(path) == before


def test_rollback_is_restoring_the_verified_backup(tmp_path, old_backend):
    """The documented procedure (docs/73 §3): stop, back up, verify the backup, migrate; to roll back,
    stop, put the verified backup back (with no sidecars) and start the old binary."""
    path = tmp_path / "till.db"
    build_v5_with_old_binary(old_backend, path)
    before = ledger_digest(path)
    backup = tmp_path / "till.db.v5-backup"
    src, dst = sqlite3.connect(path), sqlite3.connect(backup)
    src.backup(dst)
    src.close(), dst.close()
    # Verify the backup: integrity, version and the same ledger digest as the live file.
    assert rows(backup, "PRAGMA integrity_check") == [("ok",)]
    assert user_version(backup) == 5 and ledger_digest(backup) == before
    quiet_migrate(path)
    assert user_version(path) == 7
    # Roll back.
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    shutil.copy2(backup, path)
    assert user_version(path) == 5 and ledger_digest(path) == before
    done = run_old(old_backend, "from app.orders import OrderEngine\nwith OrderEngine(sys.argv[2]) as e:\n"
                                "    print(e.today(1)['timezone'], len(e.list_payments(1)))\n", path)
    assert done.returncode == 0, done.stderr
    assert done.stdout.split() == ["Asia/Dubai", "2"]
    with pytest.raises(db.SchemaError, match="requires the offline audited migration"):
        OrderEngine(path)  # the new binary needs the explicit migration again


def test_interrupted_v5_migration_leaves_the_previous_schema(tmp_path, old_backend):
    path = tmp_path / "v5.db"
    build_v5_with_old_binary(old_backend, path)
    before = ledger_digest(path)
    original = db._apply_merchant_layer

    def interrupted(conn, version):
        original(conn, version)
        raise RuntimeError("simulated crash after the v6 layer")
    with patch.object(db, "_apply_merchant_layer", interrupted), pytest.raises(RuntimeError):
        quiet_migrate(path)
    assert user_version(path) == 5 and ledger_digest(path) == before
    assert rows(path, "SELECT name FROM sqlite_master WHERE name LIKE 'merchant_%'") == []
    quiet_migrate(path)
    assert user_version(path) == 7


def test_hard_crash_mid_migration_then_reopen(tmp_path, old_backend):
    path = tmp_path / "v5.db"
    build_v5_with_old_binary(old_backend, path)
    before = ledger_digest(path)
    script = ("import os, sys\nsys.path.insert(0, sys.argv[2])\nfrom app import cli, db\n"
              "original = db._apply_merchant_layer\n"
              "def crash(conn, version):\n    original(conn, version)\n    os._exit(9)\n"
              "db._apply_merchant_layer = crash\ncli.migrate(sys.argv[1], True)\n")
    done = subprocess.run([sys.executable, "-c", script, str(path), str(BACKEND)], capture_output=True, timeout=60)
    assert done.returncode == 9
    assert user_version(path) == 5 and ledger_digest(path) == before
    quiet_migrate(path)
    assert user_version(path) == 7 and ledger_digest(path) == before


def test_a_ledger_change_during_the_layer_aborts_the_migration(tmp_path):
    path = build_legacy(tmp_path / "v1.db", 1)
    before = ledger_digest(path)
    real = db.merchant_ledger_digest
    calls = []

    def drifting(conn):
        calls.append(1)
        return real(conn) if len(calls) == 1 else "0" * 64
    with patch.object(db, "merchant_ledger_digest", drifting), pytest.raises(db.SchemaError, match="ledger"):
        OrderEngine(path, migrate_legacy=True)
    assert user_version(path) == 1 and ledger_digest(path) == before


# --------------------------------------------------------------------------- guards and startup checks

def test_schema_guards(tmp_path):
    path = tmp_path / "g.db"
    with OrderEngine(path) as engine:
        engine.provision_seller("One", SYNTHETIC_RECEIVER)
        engine.set_merchant_key(1, merchants.key_hash(merchants.new_key()))
    conn = raw_conn(path)
    try:
        for sql in ("DELETE FROM merchant_profiles", "UPDATE merchant_profiles SET onboarding_slug = 'aaaaaaaaaaaa'",
                    "UPDATE merchant_profiles SET seller_id = 9", "UPDATE merchant_profiles SET created_at = "
                    "'2020-01-01T00:00:00Z'", "DELETE FROM merchant_credentials",
                    "UPDATE merchant_credentials SET key_hash = '" + "a" * 64 + "'",
                    "UPDATE merchant_schema_origin SET migrated_at = '2020-01-01T00:00:00Z'",
                    "DELETE FROM merchant_schema_origin",
                    "UPDATE merchant_profiles SET status = 'gone'",
                    "INSERT INTO merchant_profiles VALUES (1, 'UTC', 'bbbbbbbbbbbb', 'active', '" + TS + "', '" + TS + "')",
                    "UPDATE merchant_profiles SET onboarding_slug = 'ABC'"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(sql)
        conn.execute("UPDATE merchant_profiles SET timezone = 'UTC', status = 'suspended'")  # editable fields
    finally:
        conn.close()


def _seller_without_profile(path):
    conn = raw_conn(path)
    conn.execute("INSERT INTO sellers VALUES (5, 'Bypass', 'testnet', ?, ?)", ("0:" + "5" * 64, TS))
    conn.close()


def test_startup_refuses_a_seller_without_a_profile(tmp_path):
    path = tmp_path / "s.db"
    OrderEngine(path).close()
    _seller_without_profile(path)
    with pytest.raises(db.SchemaError, match="exactly one merchant profile"):
        OrderEngine(path)


def test_startup_refuses_an_unknown_time_zone_or_tampered_origin(tmp_path):
    path = tmp_path / "t.db"
    with OrderEngine(path) as engine:
        engine.provision_seller("One", SYNTHETIC_RECEIVER)
    conn = raw_conn(path)
    conn.execute("UPDATE merchant_profiles SET timezone = 'Mars/Olympus'")
    conn.close()
    with pytest.raises(db.SchemaError, match="unknown time zone"):
        OrderEngine(path)
    path2 = tmp_path / "o.db"
    OrderEngine(path2).close()
    conn = raw_conn(path2)
    conn.execute("DROP TRIGGER merchant_schema_origin_no_update")
    conn.execute("UPDATE merchant_schema_origin SET profiles_created = 3")
    conn.execute("CREATE TRIGGER merchant_schema_origin_no_update BEFORE UPDATE ON merchant_schema_origin "
                 "BEGIN SELECT RAISE(ABORT, 'merchant schema origin is immutable'); END")
    conn.close()
    with pytest.raises(db.SchemaError, match="merchant schema origin"):
        OrderEngine(path2)


def test_ledger_digest_covers_every_ledger_table(tmp_path):
    path = build_legacy(tmp_path / "v1.db", 1)
    base = ledger_digest(path)
    for sql in ("UPDATE sellers SET display_name = 'Renamed'", "UPDATE customers SET chat_id = 7",
                "UPDATE orders SET telegram_sync_pending = 0", "UPDATE watcher_checkpoints SET updated_at = 'x'"):
        copy = tmp_path / "copy.db"
        shutil.copy2(path, copy)
        conn = raw_conn(copy)
        conn.execute(sql)
        conn.close()
        assert ledger_digest(copy) != base, sql
        copy.unlink()


def test_no_credential_or_key_material_in_the_database_dump(tmp_path):
    key = merchants.new_key()
    with OrderEngine(tmp_path / "k.db") as engine:
        engine.provision_seller("One", SYNTHETIC_RECEIVER)
        engine.set_merchant_key(1, merchants.key_hash(key))
        dump = "\n".join(engine._conn.iterdump())
    assert key not in dump and key[len(mc.MERCHANT_KEY_PREFIX):] not in dump
    assert merchants.key_hash(key) in dump
    assert os.path.exists(tmp_path / "k.db")


def test_hosts_without_a_time_zone_database_still_accept_the_migrated_zone():
    import zoneinfo
    merchants._zones.cache_clear()
    try:
        with patch.object(zoneinfo, "available_timezones", return_value=set()):
            merchants._zones.cache_clear()
            assert merchants.is_valid_timezone("Asia/Dubai") and merchants.is_valid_timezone("UTC")
            assert not merchants.is_valid_timezone("Europe/London")
        with patch.object(zoneinfo, "ZoneInfo", side_effect=zoneinfo.ZoneInfoNotFoundError("none")):
            assert merchants.zone("Asia/Dubai").utcoffset(None).total_seconds() == 4 * 3600
    finally:
        merchants._zones.cache_clear()
