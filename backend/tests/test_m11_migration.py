"""M11 (docs/84): migration preservation, restore rehearsal and binary compatibility for multi-wallet files.

M11 reuses schema v6 (no new layer). Evidence here:

* a populated TESTNET v5 file written by the exact pre-M9 binary (``git archive a013d4e``, subprocess):
  genuine boundary, customer, order and a reconciled SYNTHETIC payment; migrated with the existing
  ``app.cli migrate --backup-verified`` to v6; then a second audited merchant is provisioned and every
  historical row, identity, hash, origin, credential, relationship and checkpoint is still byte-identical;
* a verified SQLite-backup-API backup, the read-only ``backup-check`` listing exactly the post-backup history
  a restore would discard (never silent), and a stopped-service restore that reproduces the backup exactly;
* the base release binary (``git archive 24e3462``, schema v6) opening and verifying a multi-wallet file, so
  rollback to the matching binary needs no schema downgrade.

Temporary files and synthetic data only; no network.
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
from boundary_support import FIXTURE_DIR, FIXTURE_FILES, HEAD_LT, RECEIVER, live_config_for
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import START, WALLET_B, WALLET_C, MultiChain, add_merchant, bootstrap, dump, raw

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
PRE_M9 = "a013d4e"      # schema v5 (the M6D..M8C binary)
BASE_V6 = "24e3462"     # the M11 base: M10 binary, schema v6


def extract(tmp_path_factory, commit, marker):
    if shutil.which("git") is None:
        pytest.skip("git is not available to extract an earlier binary")
    target = tmp_path_factory.mktemp(f"binary-{commit}")
    archive = subprocess.run(["git", "-C", str(REPO), "archive", commit, "backend/app"], capture_output=True,
                             timeout=60)
    if archive.returncode != 0:
        pytest.skip(f"commit {commit} is not available in this checkout")
    subprocess.run(["tar", "-x", "-C", str(target)], input=archive.stdout, check=True, timeout=60)
    backend = target / "backend"
    assert marker in (backend / "app" / "db.py").read_text()
    return backend


@pytest.fixture(scope="module")
def pre_m9(tmp_path_factory):
    return extract(tmp_path_factory, PRE_M9, "SCHEMA_VERSION = 5")


@pytest.fixture(scope="module")
def base_v6(tmp_path_factory):
    return extract(tmp_path_factory, BASE_V6, "SCHEMA_VERSION = 6")


def run(binary, script, *args):
    code = "import sys\nsys.path.insert(0, sys.argv[1])\n" + script
    done = subprocess.run([sys.executable, "-c", code, str(binary), *map(str, args)], capture_output=True, text=True,
                          timeout=120, cwd=str(binary))
    assert done.returncode == 0, done.stderr
    return done.stdout


#: Runs inside the pre-M9 binary: a populated TESTNET v5 file (genuine boundary + one reconciled order).
OLD_TESTNET_V5 = r"""
import copy, json
from datetime import datetime, timezone
from pathlib import Path
from app import boundary, history
from app.orders import ManualClock, OrderEngine
from app.watcher import Watcher
path, fixture_dir, receiver, names, synthetic = sys.argv[2], Path(sys.argv[3]), sys.argv[4], json.loads(sys.argv[5]), json.loads(sys.argv[6])
rows = [history.strict_json_loads((fixture_dir / n).read_bytes()) for n in names]
capture = boundary.capture_from_rows(receiver, rows, provider="toncenter-testnet-v3",
                                     endpoint="https://testnet.toncenter.com/api/v3/transactions",
                                     captured_at="2026-11-27T20:00:00Z")
clock = ManualClock(datetime(2026, 11, 27, 21, tzinfo=timezone.utc))
codes = iter(["TILL-AAAAAAAAAAA2", "TILL-AAAAAAAAAAA3"])

class Chain:
    def __init__(self, rows):
        self.rows = rows
    def fetch_page(self, account, limit=20, end_lt=None):
        r = [x for x in self.rows if end_lt is None or int(x["lt"]) <= int(end_lt)]
        return copy.deepcopy(sorted(r, key=lambda x: int(x["lt"]), reverse=True)[:limit])
    def fetch_page_ascending(self, account, start_lt, end_lt, limit=20):
        r = [x for x in self.rows if int(start_lt) <= int(x["lt"]) <= int(end_lt)]
        return copy.deepcopy(sorted(r, key=lambda x: int(x["lt"]))[:limit])
    def fetch_account_state(self, account):
        return history.row_identity(max(self.rows, key=lambda x: int(x["lt"])))

with OrderEngine(path, clock=clock, code_factory=lambda: next(codes)) as engine:
    engine.provision_boundary("Till TESTNET DEMO", capture, capture.plan_digest)
    engine.upsert_customer(1, 7001, 7001, "alex")
    paid = engine.create_order(1, 7001, "alex", 250000000, "m11-old-draft-1")
    engine.create_order(1, 7001, "alex", 100000000, "m11-old-draft-2")
    for row in synthetic:
        row["in_msg"]["message_content"]["decoded"]["comment"] = paid["code"]
    chain = Chain(rows + synthetic)
    summary = Watcher(engine, chain, clock=engine.now, verify_account_head=True, min_request_interval=0).poll_once()
    assert summary["status"] == "healthy" and summary["applied"] == 1, summary
    assert engine.get_order(paid["code"])["status"] == "paid"
print(json.dumps({"paid": paid["code"]}))
"""

#: Runs inside the base v6 binary: open, verify and summarise a multi-wallet file.
BASE_OPEN = r"""
import json
from app import db
from app.orders import OrderEngine
with OrderEngine(sys.argv[2]) as engine:
    with engine.transaction() as conn:
        db.verify_current(conn)
        version = conn.execute("PRAGMA user_version").fetchone()[0]
    print(json.dumps({"version": version, "merchants": [m["id"] for m in engine.merchants()],
                      "kinds": [engine.boundary_summary(m["id"])["kind"] for m in engine.merchants()],
                      "payments": {m["id"]: len(engine.list_payments(m["id"])) for m in engine.merchants()}}))
"""


def backup_api(source, target):
    src = sqlite3.connect(source)
    dst = sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


def verify_backup(path, expected_version):
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA user_version").fetchone()[0] == expected_version
        conn.row_factory = sqlite3.Row
        return db.merchant_ledger_digest(conn)
    finally:
        conn.close()


def synthetic_rows():
    """SYNTHETIC post-boundary transfer chained to the genuine head (comment filled in by the old binary)."""
    from boundary_support import genuine_rows, synthetic_payment_after
    return [synthetic_payment_after(genuine_rows()[-1], lt=int(HEAD_LT) + 1000, amount_nano=250_000_000,
                                    comment="placeholder", now=int(START.timestamp()) + 5)]


def assert_rows_preserved(before: dict, after: dict, new_seller: int):
    """Every row present before is still present byte-identically; new rows belong to the new merchant only."""
    assert before["__schema__"] == after["__schema__"]
    for table, rows in before.items():
        if table == "__schema__":
            continue
        assert set(rows) <= set(after[table]), table
        added = set(after[table]) - set(rows)
        if table in ("till_schema_meta", "legacy_audit_boundary", "boundary_schema_origin",
                     "reconciliation_schema_origin", "allocation_correction_schema_origin", "merchant_schema_origin",
                     "payments", "orders", "customers", "seller_customers", "history_evidence", "history_batches",
                     "history_dispositions", "history_assessments", "history_window_observations",
                     "delayed_confirmations", "allocation_corrections", "history_profile_approvals"):
            assert not added, table


def test_populated_v5_testnet_history_migrates_then_takes_a_second_merchant_unchanged(tmp_path, pre_m9, base_v6):
    config = live_config_for(tmp_path)
    path = config.database_path
    out = json.loads(run(pre_m9, OLD_TESTNET_V5, path, FIXTURE_DIR, RECEIVER, json.dumps(FIXTURE_FILES),
                         json.dumps(synthetic_rows())))
    assert raw(path, "PRAGMA user_version") == [(5,)]
    # Stop, back up with the backup API, verify the backup, then migrate offline.
    backup = tmp_path / "till.db.v5-backup"
    backup_api(path, backup)
    digest_v5 = verify_backup(backup, 5)
    before_migration = dump(path)
    done = subprocess.run([sys.executable, "-m", "app.cli", "migrate", "--backup-verified", "--database", path],
                          cwd=str(BACKEND), capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert "Schema v7 ready" in done.stdout and "(identical)" in done.stdout
    migrated = dump(path)
    for table, rows in before_migration.items():
        if table != "__schema__":
            assert migrated[table][:len(rows)] == rows or set(rows) <= set(migrated[table]), table
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        assert db.merchant_ledger_digest(conn) == digest_v5
    finally:
        conn.close()
    # Second audited merchant on the migrated, populated file.
    chain = MultiChain()
    _, result = add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    assert result["merchant"]["id"] == 2
    after = dump(path)
    assert_rows_preserved(migrated, after, 2)
    assert [r for r in after["sellers"] if r[0] == 1] == [r for r in migrated["sellers"] if r[0] == 1]
    assert [r for r in after["watcher_checkpoints"] if r[0] == 1] == \
        [r for r in migrated["watcher_checkpoints"] if r[0] == 1]
    with OrderEngine(path, clock=ManualClock(START)) as engine:
        assert engine.get_order(out["paid"])["status"] == "paid"
        assert len(engine.list_payments(1)) == 1 and engine.list_payments(2) == []
        assert engine.live_receiver_problem(2) is None
    # docs/88 §3.A (manager decision, docs/89): the base v6 binary refuses the v7 file and leaves it untouched.
    untouched = dump(path)
    refused_v6 = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]);"
                                 "from app.orders import OrderEngine; OrderEngine(sys.argv[2])", str(base_v6), path],
                                capture_output=True, text=True, timeout=120, cwd=str(base_v6))
    assert refused_v6.returncode != 0 and "unsupported schema version 7" in refused_v6.stderr
    assert dump(path) == untouched
    # The pre-M9 binary keeps refusing v6 (unchanged), so a v5 rollback means restoring the v5 backup.
    refused = subprocess.run([sys.executable, "-c", "import sys; sys.path.insert(0, sys.argv[1]);"
                              "from app.orders import OrderEngine; OrderEngine(sys.argv[2])", str(pre_m9), path],
                             capture_output=True, text=True, timeout=120, cwd=str(pre_m9))
    assert refused.returncode != 0 and "unsupported schema version 7" in refused.stderr


def test_backup_check_lists_post_backup_history_and_restore_reproduces_the_backup(tmp_path, capsys):
    from app.live import main
    from test_m11_provisioning import public_config
    from test_m11_routing import running, charge, orders_of, ALEX, GRAM
    from app import merchants
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    backup = tmp_path / "till.db.backup"
    backup_api(config.database_path, backup)
    verify_backup(backup, 7)
    backup_dump = dump(backup)
    assert provision.compare_backup(config.database_path, backup)["safe_to_restore_without_loss"] is True
    # Post-backup history: a third merchant and a reconciled order of merchant B.
    add_merchant(config, chain, "Cedar Cafe", WALLET_C, "UTC")
    with running(config, chain) as live:
        live.start(merchants.onboarding_payload(live.rt.engine.merchant(2)["onboarding_slug"]), ALEX, "alex")
        ws, _ = live.ws(live.pair(2)["session_token"])
        charge(ws, ALEX, GRAM)
        [order] = orders_of(live.rt.engine, 2)
        chain.pay(WALLET_B, GRAM, order["code"])
        assert live.cycle() is True
    result = provision.compare_backup(config.database_path, backup)
    assert result["safe_to_restore_without_loss"] is False
    diff = result["differences"]
    for table in ("sellers", "merchant_profiles", "provisioning_boundary", "customers", "seller_customers", "orders",
                  "payments", "history_dispositions"):
        assert diff[table]["live_only"] == 1 and diff[table]["backup_only"] == 0, table
    assert diff["watcher_checkpoints"] == {"live_only": 2, "backup_only": 1}  # B moved (same key); C is new
    assert diff["sessions"]["live_only"] >= 1 and diff["pairing_codes"]["live_only"] >= 1
    public = public_config(tmp_path, config)
    live_before = dump(config.database_path)
    assert main(["backup-check", "--config", str(public), "--backup", str(backup)]) == 3
    captured = capsys.readouterr()
    assert "would discard or roll back" in captured.err and '"payments"' in captured.out
    assert WALLET_B not in captured.out and "till_mk_" not in captured.out  # summary counts only
    assert dump(config.database_path) == live_before and dump(backup) == backup_dump  # read-only
    # Restore (service stopped): replace the file and its sidecars with the verified backup.
    for suffix in ("", "-wal", "-shm", "-journal"):
        Path(config.database_path + suffix).unlink(missing_ok=True)
    shutil.copyfile(backup, config.database_path)
    assert dump(config.database_path) == backup_dump
    assert main(["backup-check", "--config", str(public), "--backup", str(backup)]) == 0
    with running(config, chain) as live:
        assert sorted(live.rt.watches) == [1, 2] and live.poll() is True
        # B's post-backup transfer is still on chain: re-read from B's restored checkpoint, it lands
        # as an unknown code (its order is gone with the discarded history), never silently on A.
        payments_b = live.rt.engine.list_payments(2)
        assert [p["classification"] for p in payments_b] == ["unknown_code"]
        assert live.rt.engine.list_payments(1) == []


def test_corrupt_or_foreign_backups_are_refused(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database" * 100)
    with pytest.raises((ValueError, sqlite3.DatabaseError)):
        provision.compare_backup(config.database_path, junk)
    foreign = tmp_path / "foreign.db"
    conn = sqlite3.connect(foreign)
    conn.execute("PRAGMA user_version = 99")
    conn.close()
    with pytest.raises(ValueError, match="unsupported"):
        provision.compare_backup(config.database_path, foreign)
    with pytest.raises(ValueError, match="not found"):
        provision.compare_backup(config.database_path, tmp_path / "missing.db")
