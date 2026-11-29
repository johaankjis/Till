"""M12 (docs/88 §3.D): migration and rollback rehearsal for the v7 provisioning audit layer.

Synthetic copies only:

* a populated M10/M11-like v6 kit database (two merchants, demo roster, exact / excess / partial / late /
  after-paid payments) written by the exact M11 binary (``git archive 7726711``, subprocess), migrated with
  ``python -m app.cli migrate --backup-verified`` to v7: identical merchant ledger digest, every
  pre-existing row byte-identical, same totals;
* a populated pre-M9 v5 TESTNET file (``git archive a013d4e``) taken v5 -> v6 by the M11 binary's own
  ``migrate`` and then v6 -> v7 by this one, and v5 -> v7 directly: identical ledger digest on every path;
* the M11 binary refuses v7 (open and migrate) without touching it; restoring the verified v6 backup is
  exact and the M11 binary runs on it again; ``backup-check`` verifies v7 and v6 files;
* an interrupted or hard-killed v6 -> v7 migration leaves the v6 file unchanged.

No network, keys or transfers.
"""
from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from app import db, provision
from app.orders import ManualClock, OrderEngine
from boundary_support import FIXTURE_DIR, FIXTURE_FILES, RECEIVER, live_config_for
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import START, dump
from test_m11_migration import (BACKEND, OLD_TESTNET_V5, PRE_M9, backup_api, extract, run, synthetic_rows,
                                verify_backup)
from test_m11_provisioning import public_config

M11 = "7726711"  # the accepted M11 application (docs/87): schema v6
ORIGIN_TABLES = ("till_schema_meta",)  # the only pre-existing table a layer appends to (its provenance rows)
V7_TABLES = {"provisioning_audit", "provisioning_audit_schema_origin"}


@pytest.fixture(scope="module")
def m11(tmp_path_factory):
    return extract(tmp_path_factory, M11, "SCHEMA_VERSION = 6")


@pytest.fixture(scope="module")
def pre_m9(tmp_path_factory):
    return extract(tmp_path_factory, PRE_M9, "SCHEMA_VERSION = 5")


#: Runs inside the M11 binary: a populated two-merchant mock kit database (M10/M11 demo shape).
M11_KIT = r"""
import json
from datetime import datetime, timedelta, timezone
from app.contracts import PaymentObservation
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.provision import SYNTHETIC_RECEIVER_2, add_two_merchants, provision_mock
path = sys.argv[2]
clock = ManualClock(datetime(2026, 11, 28, 6, tzinfo=timezone.utc))
codes = iter(["TILL-KKKKKKKKKKK" + c for c in "23456789"] + ["TILL-MMMMMMMMMMM" + c for c in "23456789"])
factory = lambda p: OrderEngine(p, clock=clock, code_factory=lambda: next(codes))
with factory(path) as engine:
    provision_mock(engine)
add_two_merchants(path, engine_factory=factory)
def ts():
    return clock().strftime("%Y-%m-%dT%H:%M:%SZ")
G = 1_000_000_000
with factory(path) as engine:
    exact = engine.create_order(1, 1003, "bob", 2 * G, "kit-exact")
    excess = engine.create_order(1, 1002, "maria_coffee_roasters", 4 * G, "kit-excess")
    partial = engine.create_order(1, 1001, "alex", 3 * G, "kit-partial")
    late = engine.create_order(1, 1003, "bob", 1 * G, "kit-late")
    m2 = engine.create_order(2, 1009, "lina_k", 3 * G, "kit-m2")
    clock.advance(seconds=30)
    engine.process_batch(1, [
        PaymentObservation(SYNTHETIC_RECEIVER, "a1" * 32, "1001", ts(), 2 * G, exact["code"]),
        PaymentObservation(SYNTHETIC_RECEIVER, "a2" * 32, "1002", ts(), 5 * G, excess["code"]),
        PaymentObservation(SYNTHETIC_RECEIVER, "a3" * 32, "1003", ts(), 1 * G, partial["code"])])
    engine.process_batch(2, [PaymentObservation(SYNTHETIC_RECEIVER_2, "b1" * 32, "2001", ts(), 3 * G, m2["code"])])
    clock.advance(seconds=700)
    engine.expire_orders()
    engine.process_batch(1, [
        PaymentObservation(SYNTHETIC_RECEIVER, "a4" * 32, "1004", ts(), 1 * G, late["code"]),
        PaymentObservation(SYNTHETIC_RECEIVER, "a5" * 32, "1005", ts(), 1 * G, late["code"]),
        PaymentObservation(SYNTHETIC_RECEIVER, "a6" * 32, "1006", ts(), 1 * G, exact["code"])])
print(json.dumps({"exact": exact["code"], "excess": excess["code"], "late": late["code"], "m2": m2["code"]}))
"""

#: Runs inside any binary: a summary of what a merchant sees (totals, statuses, ledger classifications).
SUMMARY = r"""
import json
from datetime import datetime, timezone
from app.orders import ManualClock, OrderEngine
clock = ManualClock(datetime(2026, 11, 28, 6, 20, tzinfo=timezone.utc))
with OrderEngine(sys.argv[2], clock=clock) as engine:
    out = {}
    for m in engine.merchants():
        sid = m["id"]
        page = engine.list_orders_page(sid, None, 20)["orders"]
        out[str(sid)] = {"today": engine.today(sid),
                         "orders": sorted((o["code"], o["status"], o["received_nano"]) for o in page),
                         "payments": [(p["tx_hash"], p["classification"], p["amount_nano"])
                                      for p in engine.list_payments(sid)]}
    print(json.dumps(out, sort_keys=True))
"""


def migrate_current(path):
    done = subprocess.run([sys.executable, "-m", "app.cli", "migrate", "--backup-verified", "--database", str(path)],
                          cwd=str(BACKEND), capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    return done.stdout


def summary_current(path):
    """The summary as this binary sees it, read from a backup-API copy (a due expiry may write)."""
    copy = Path(str(path) + ".summary-copy")
    copy.unlink(missing_ok=True)
    backup_api(path, copy)
    done = subprocess.run([sys.executable, "-c", "import sys\n" + SUMMARY, "-", str(copy)], cwd=str(BACKEND),
                          capture_output=True, text=True, timeout=120)
    copy.unlink()
    assert done.returncode == 0, done.stderr
    return json.loads(done.stdout)


def assert_preserved(before: dict, after: dict):
    """Every pre-existing table is byte-identical (provenance only grows); v7 adds exactly its tables."""
    for table, rows in before.items():
        if table == "__schema__":
            continue
        if table in ORIGIN_TABLES:
            assert list(after[table][:len(rows)]) == list(rows), table
        else:
            assert after[table] == rows, table
    assert set(after) - set(before) == V7_TABLES
    assert set(before["__schema__"]) <= set(after["__schema__"])


def ledger(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return db.merchant_ledger_digest(conn)
    finally:
        conn.close()


def user_version(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def m11_fails(m11_binary, script, path):
    code = "import sys\nsys.path.insert(0, sys.argv[1])\n" + script
    return subprocess.run([sys.executable, "-c", code, str(m11_binary), str(path)], capture_output=True, text=True,
                          timeout=120, cwd=str(m11_binary))


@pytest.fixture
def kit_v6(tmp_path, m11):
    path = tmp_path / "kit.db"
    codes = json.loads(run(m11, M11_KIT, path).strip().splitlines()[-1])
    assert user_version(path) == 6
    return path, codes


def test_populated_v6_kit_database_migrates_to_v7_unchanged_and_the_m11_binary_refuses_v7(tmp_path, m11, kit_v6):
    path, codes = kit_v6
    first = tmp_path / "kit-copy.db"
    backup_api(path, first)
    summary_v6 = json.loads(run(m11, SUMMARY, first))
    assert [c for _, c, _ in summary_v6["1"]["payments"]] == ["allocated", "allocated", "allocated", "late", "late",
                                                              "after_paid"]
    # Stop, back up with the backup API, verify the backup (integrity, version, ledger digest).
    backup = tmp_path / "kit.db.v6-backup"
    backup_api(path, backup)
    digest = verify_backup(backup, 6)
    assert digest == ledger(path)
    backup_dump = dump(backup)
    before = dump(path)
    with pytest.raises(db.SchemaError, match="offline audited migration to v7"):
        OrderEngine(path)  # never implicit
    assert dump(path) == before
    out = migrate_current(path)
    assert out.startswith("Schema v7 ready") and "provisioning audit layer migrated_v6" in out
    assert out.rstrip().endswith("now (identical).") and "0 audit record(s)" in out
    after = dump(path)
    assert_preserved(before, after)
    assert ledger(path) == digest and user_version(path) == 7
    assert [tuple(r) for r in after["provisioning_audit"]] == []
    origin = after["provisioning_audit_schema_origin"][0]
    assert (origin[1], origin[2], origin[3], origin[5]) == ("migrated_v6", 6, 7, digest)
    # Same totals, statuses and ledger as seen by the M11 binary.
    assert summary_current(path) == summary_v6
    assert dump(path) == after
    # The M11 binary refuses v7 (open and migrate) and leaves it untouched.
    for script in ("from app.orders import OrderEngine\nOrderEngine(sys.argv[2])\n",
                   "from app import cli\ncli.migrate(sys.argv[2], True)\n"):
        refused = m11_fails(m11, script, path)
        assert refused.returncode != 0 and "unsupported schema version 7" in refused.stderr
    assert dump(path) == after
    # backup-check verifies both files with their own schema and reports the layer difference only.
    result = provision.compare_backup(path, backup)
    assert (result["database_schema_version"], result["backup_schema_version"]) == (7, 6)
    assert result["backup_verified"] is True and result["same_schema"] is False
    assert result["safe_to_restore_without_loss"] is False
    assert set(result["differences"]) == V7_TABLES | {"till_schema_meta"}
    copy = tmp_path / "kit.db.v7-backup"
    backup_api(path, copy)
    assert provision.compare_backup(path, copy)["safe_to_restore_without_loss"] is True
    # Rollback = restore the verified v6 backup while stopped; the M11 binary runs on it again.
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    shutil.copyfile(backup, path)
    assert dump(path) == backup_dump == before
    restored = tmp_path / "restored-copy.db"
    backup_api(path, restored)
    assert json.loads(run(m11, SUMMARY, restored)) == summary_v6
    with pytest.raises(db.SchemaError, match="offline audited migration to v7"):
        OrderEngine(path)


def test_backup_check_refuses_a_damaged_v6_backup_or_a_mislabelled_v7_file(tmp_path, kit_v6):
    path, _ = kit_v6
    backup = tmp_path / "kit.db.v6-backup"
    backup_api(path, backup)
    migrate_current(path)
    damaged = tmp_path / "damaged-v6.db"
    shutil.copyfile(backup, damaged)
    conn = sqlite3.connect(damaged)
    conn.execute("DROP TRIGGER merchant_credentials_no_delete")
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="schema v6"):
        provision.compare_backup(path, damaged)
    mislabelled = tmp_path / "mislabelled.db"
    backup_api(path, mislabelled)
    conn = sqlite3.connect(mislabelled)
    conn.execute("PRAGMA user_version = 6")  # v7 objects claiming v6
    conn.close()
    with pytest.raises(ValueError, match="does not verify"):
        provision.compare_backup(path, mislabelled)
    forged = tmp_path / "forged-v7.db"
    backup_api(path, forged)
    conn = sqlite3.connect(forged, isolation_level=None)
    conn.execute("DROP TRIGGER provisioning_audit_schema_origin_no_update")
    conn.execute("UPDATE provisioning_audit_schema_origin SET migrated_at = '2020-01-01T00:00:00Z'")
    conn.close()
    with pytest.raises(ValueError, match="does not verify"):
        provision.compare_backup(path, forged)


def test_pre_m9_v5_testnet_file_to_v6_to_v7_and_directly_to_v7_keeps_the_ledger(tmp_path, pre_m9, m11, capsys):
    from app.live import main
    config = live_config_for(tmp_path)
    path = Path(config.database_path)
    run(pre_m9, OLD_TESTNET_V5, path, FIXTURE_DIR, RECEIVER, json.dumps(FIXTURE_FILES), json.dumps(synthetic_rows()))
    assert user_version(path) == 5
    v5_backup = tmp_path / "till.db.v5-backup"
    backup_api(path, v5_backup)
    digest = verify_backup(v5_backup, 5)
    direct = tmp_path / "direct.db"
    backup_api(path, direct)
    v5_dump = dump(path)
    # Stepwise: the M11 binary's own migrate (v5 -> v6), then this binary (v6 -> v7).
    run(m11, "from app import cli\ncli.migrate(sys.argv[2], True)\n", path)
    assert user_version(path) == 6 and ledger(path) == digest
    v6_backup = tmp_path / "till.db.v6-backup"
    backup_api(path, v6_backup)
    assert verify_backup(v6_backup, 6) == digest
    v6_dump = dump(path)
    out = migrate_current(path)
    assert "provisioning audit layer migrated_v6" in out and out.rstrip().endswith("now (identical).")
    assert user_version(path) == 7 and ledger(path) == digest
    assert_preserved(v6_dump, dump(path))
    # Directly: this binary takes v5 to v7 in one transaction.
    out = migrate_current(direct)
    assert "merchant layer migrated_v5" in out and "provisioning audit layer migrated_v5" in out
    assert out.count("(identical)") == 2  # both layers recorded the same, unchanged ledger
    assert user_version(direct) == 7 and ledger(direct) == digest
    for table, rows in v5_dump.items():
        if table not in ("__schema__",) + ORIGIN_TABLES:
            assert dump(direct)[table] == rows, table
    assert summary_current(direct) == summary_current(path)
    # backup-check (operator CLI) against the v6 backup: verified, but a restore would roll the layer back.
    public = public_config(tmp_path, config)
    assert main(["backup-check", "--config", str(public), "--backup", str(v6_backup)]) == 3
    report = json.loads(capsys.readouterr().out)
    assert report["backup_verified"] is True and report["backup_schema_version"] == 6
    assert set(report["differences"]) == V7_TABLES | {"till_schema_meta"}
    # Restore the v6 backup: exact; backup-check now reports equivalence; the M11 binary serves it.
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(str(path) + suffix).unlink(missing_ok=True)
    shutil.copyfile(v6_backup, path)
    assert dump(path) == v6_dump
    assert main(["backup-check", "--config", str(public), "--backup", str(v6_backup)]) == 0
    capsys.readouterr()
    restored = tmp_path / "restored-copy.db"
    backup_api(path, restored)
    assert json.loads(run(m11, SUMMARY, restored)) == summary_current(direct)


def test_interrupted_or_killed_v6_to_v7_migration_leaves_v6(tmp_path, kit_v6):
    path, _ = kit_v6
    before = dump(path)
    original = db._apply_audit_layer

    def interrupted(conn, version):
        original(conn, version)
        raise RuntimeError("simulated crash after the v7 layer")
    from app import cli
    with patch.object(db, "_apply_audit_layer", interrupted), pytest.raises(RuntimeError):
        cli.migrate(str(path), True)
    assert dump(path) == before and user_version(path) == 6
    script = ("import os, sys\nsys.path.insert(0, sys.argv[2])\nfrom app import cli, db\n"
              "original = db._apply_audit_layer\n"
              "def crash(conn, version):\n    original(conn, version)\n    os._exit(9)\n"
              "db._apply_audit_layer = crash\ncli.migrate(sys.argv[1], True)\n")
    done = subprocess.run([sys.executable, "-c", script, str(path), str(BACKEND)], capture_output=True, timeout=60)
    assert done.returncode == 9
    assert dump(path) == before and user_version(path) == 6
    migrate_current(path)
    assert user_version(path) == 7


def test_a_ledger_change_during_the_v7_layer_aborts_the_migration(tmp_path, kit_v6):
    path, _ = kit_v6
    before = dump(path)
    original = db._statements

    def tampering(script):
        statements = original(script)
        if "provisioning_audit_schema_origin" in script:
            statements = statements + ["UPDATE orders SET telegram_error = 'x' WHERE rowid = 1"]
        return statements
    from app import cli
    with patch.object(db, "_statements", tampering), pytest.raises(db.SchemaError, match="would change the ledger"):
        cli.migrate(str(path), True)
    assert dump(path) == before


def test_a_fresh_database_is_created_at_v7_with_an_empty_audit(tmp_path):
    with OrderEngine(tmp_path / "fresh.db", clock=ManualClock(START)) as engine, engine.transaction() as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
        assert tuple(conn.execute("SELECT origin, from_schema_version, to_schema_version FROM "
                                  "provisioning_audit_schema_origin").fetchone()) == ("created_v7", 0, 7)
        assert conn.execute("SELECT count(*) FROM provisioning_audit").fetchone()[0] == 0
        assert dict(conn.execute("SELECT key, value FROM till_schema_meta").fetchall()) == db.SCHEMA_META
        tables, triggers = db._expected_objects(*db.CURRENT_SCRIPTS)
        assert V7_TABLES <= tables and tables == db._objects(conn, "table")
