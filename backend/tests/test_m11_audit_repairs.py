"""M11 manager-audit repairs (docs/84): fail-closed restore comparison, credentials durable before commit,
and truthful per-merchant receiver facts (readiness and the operator listing).

Temporary SQLite files, the genuine merchant-A rows and SYNTHETIC chains only; offline (socket guard).
"""
from __future__ import annotations

import json
import os
import shutil
import sqlite3
import sys
from pathlib import Path
from unittest.mock import patch

import pytest

from app import db, merchants, provision
from app.auth import Auth
from app.orders import ManualClock, OrderEngine
from boundary_support import HEAD_HASH, HEAD_LT, live_config_for
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import (START, WALLET_A, WALLET_B, WALLET_C, MultiChain, add_merchant, bootstrap, clock, dump,
                              raw)
from test_m11_provisioning import public_config

TS = "2026-11-27T21:00:00Z"


def backup_api(source, target):
    src, dst = sqlite3.connect(source), sqlite3.connect(target)
    try:
        src.backup(dst)
    finally:
        dst.close()
        src.close()


# =========================================================================== (1) restore comparison

@pytest.fixture
def base(tmp_path):
    """A multi-wallet testnet database with a console key, a session, a customer and an open order."""
    chain = MultiChain()
    (tmp_path / "base").mkdir()
    config = bootstrap(tmp_path / "base", chain)
    key_file = tmp_path / "base" / "b.key"
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London", key_file=str(key_file))
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        engine.upsert_customer(2, 7001, 7001, "alex")
        order = engine.create_order(2, 7001, "alex", 1_000_000_000, "audit-draft-1")
        Auth(engine).pair(Auth(engine).issue_pairing_code(2))
    return config, chain, order


def case_files(tmp_path, config, name):
    """A fresh copy of the base database as 'live' and a backup-API backup of it."""
    directory = tmp_path / name
    directory.mkdir()
    live = directory / "live.db"
    backup_api(config.database_path, live)
    backup = directory / "live.db.backup"
    backup_api(live, backup)
    return live, backup


def mutate_rotate_key(engine, order):
    engine.set_merchant_key(2, merchants.key_hash(merchants.new_key()))


def mutate_revoke_sessions(engine, order):
    assert Auth(engine).revoke_all(2) >= 1


def mutate_suspend(engine, order):
    engine.set_merchant_status(2, "suspended")


def mutate_timezone(engine, order):
    engine.update_merchant(2, timezone_name="Asia/Tokyo")


def mutate_display_name(engine, order):
    engine.update_merchant(2, display_name="Noor Bakehouse")


def mutate_notification(engine, order):
    engine.fail_notification(order["code"], "synthetic delivery failure")


def mutate_cancel(engine, order):
    engine.cancel_order(2, order["code"])


SAME_KEY_CHANGES = [
    (mutate_rotate_key, "merchant_credentials"), (mutate_revoke_sessions, "sessions"),
    (mutate_suspend, "merchant_profiles"), (mutate_timezone, "merchant_profiles"), (mutate_display_name, "sellers"),
    (mutate_notification, "orders"), (mutate_cancel, "orders"),
]


@pytest.mark.parametrize("mutate,table", SAME_KEY_CHANGES, ids=[m.__name__ for m, _ in SAME_KEY_CHANGES])
def test_same_key_changes_are_never_rolled_back_silently(base, tmp_path, capsys, mutate, table):
    from app.live import main
    config, _, order = base
    live, backup = case_files(tmp_path, config, mutate.__name__)
    assert provision.compare_backup(live, backup)["safe_to_restore_without_loss"] is True
    with OrderEngine(live, clock=ManualClock(START)) as engine:
        mutate(engine, order)
    result = provision.compare_backup(live, backup)
    assert result["safe_to_restore_without_loss"] is False
    assert result["differences"][table]["live_only"] >= 1 and result["differences"][table]["backup_only"] >= 1
    from dataclasses import replace
    public = public_config(tmp_path / mutate.__name__, replace(config, database_path=str(live)))
    assert main(["backup-check", "--config", str(public), "--backup", str(backup)]) == 3
    out = capsys.readouterr().out
    assert "till_mk_" not in out and WALLET_B not in out and "alex" not in out  # summary counts only


def test_allocation_payment_and_checkpoint_changes_are_detected(base, tmp_path):
    from app.watcher import Watcher
    config, chain, order = base
    live, backup = case_files(tmp_path, config, "allocation")
    chain.pay(WALLET_B, 1_000_000_000, order["code"])
    with OrderEngine(live, clock=ManualClock(START)) as engine:
        assert Watcher(engine, chain, seller_id=2, clock=engine.now).poll_once()["applied"] == 1
    diff = provision.compare_backup(live, backup)["differences"]
    assert diff["payments"] == {"live_only": 1, "backup_only": 0}
    assert diff["orders"] == {"live_only": 1, "backup_only": 1}            # same code, now paid
    assert diff["watcher_checkpoints"] == {"live_only": 1, "backup_only": 1}  # same seller, advanced


def test_a_backup_newer_than_the_live_file_is_not_equivalent(base, tmp_path):
    config, _, order = base
    live, backup = case_files(tmp_path, config, "newer")
    with OrderEngine(backup, clock=ManualClock(START)) as engine:
        engine.cancel_order(2, order["code"])
    result = provision.compare_backup(live, backup)
    assert result["safe_to_restore_without_loss"] is False and result["differences"]["orders"]["backup_only"] == 1


def test_comparison_reads_one_consistent_snapshot_per_file(base, tmp_path):
    config, _, order = base
    live, backup = case_files(tmp_path, config, "snapshot")
    real = provision._table_rows
    state = {"written": False}

    def write_during_read(conn, table):
        if not state["written"]:
            state["written"] = True
            writer = sqlite3.connect(live, timeout=5)
            writer.execute("PRAGMA journal_mode = WAL")
            writer.execute("UPDATE sessions SET revoked_at = ? WHERE revoked_at IS NULL", (TS,))
            writer.commit()
            writer.close()
        return real(conn, table)

    with patch.object(provision, "_table_rows", side_effect=write_during_read):
        during = provision.compare_backup(live, backup)
    assert state["written"] and during["safe_to_restore_without_loss"] is True  # snapshot predates the write
    after = provision.compare_backup(live, backup)
    assert after["safe_to_restore_without_loss"] is False and "sessions" in after["differences"]


def test_wrong_invalid_missing_or_tampered_backups_are_refused(base, tmp_path, capsys):
    from app.live import main
    from app.provision import provision_mock
    config, _, _ = base
    live, backup = case_files(tmp_path, config, "refusals")
    foreign = tmp_path / "foreign.db"
    with OrderEngine(foreign) as engine:
        provision_mock(engine)
    junk = tmp_path / "junk.db"
    junk.write_bytes(b"not a database" * 100)
    empty = tmp_path / "empty.db"
    sqlite3.connect(empty).close()
    tampered = tmp_path / "tampered.db"
    shutil.copyfile(backup, tampered)
    conn = sqlite3.connect(tampered)
    conn.execute("DROP TRIGGER provisioning_boundary_pristine")
    conn.commit()
    conn.close()
    future = tmp_path / "future.db"
    shutil.copyfile(backup, future)
    conn = sqlite3.connect(future)
    conn.execute("PRAGMA user_version = 7")
    conn.close()
    cases = {foreign: "different database", junk: "not a readable", empty: "unsupported schema",
             tampered: "does not verify", future: "unsupported schema", tmp_path / "missing.db": "not found"}
    from dataclasses import replace
    public = public_config(tmp_path, replace(config, database_path=str(live)))
    for path, message in cases.items():
        with pytest.raises(ValueError, match=message):
            provision.compare_backup(live, path)
        assert main(["backup-check", "--config", str(public), "--backup", str(path)]) == 2
        assert "BLOCKED (backup_refused)" in capsys.readouterr().err
    assert main(["backup-check", "--config", str(public)]) == 2  # no --backup at all
    with pytest.raises(ValueError, match="this configuration"):
        provision.compare_backup(live, backup, expected_receiver=WALLET_C)
    with pytest.raises(ValueError, match="does not verify"):  # a damaged LIVE file is refused too
        provision.compare_backup(tampered, backup)


def test_historical_backups_are_verified_with_their_own_schema(tmp_path):
    from test_m9_schema_v6 import build_legacy
    v4 = build_legacy(tmp_path / "v4.db", 4)
    live = tmp_path / "live.db"
    shutil.copyfile(v4, live)
    with OrderEngine(live, migrate_legacy=True):
        pass
    result = provision.compare_backup(live, v4)
    assert result["backup_schema_version"] == 4 and result["database_schema_version"] == 6
    assert result["backup_verified"] is True and result["same_schema"] is False
    assert result["safe_to_restore_without_loss"] is False and "merchant_profiles" in result["differences"]
    conn = sqlite3.connect(v4)
    conn.execute("DROP TRIGGER delayed_confirmations_no_update")
    conn.commit()
    conn.close()
    with pytest.raises(ValueError, match="schema v4"):
        provision.compare_backup(live, v4)


# =========================================================================== (2) credentials before commit

@pytest.fixture
def live(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    return config, chain


def _fail_key_io(monkeypatch, key_file, what):
    real_open, real_write, real_fsync = os.open, os.write, os.fsync
    state = {"key_fd": None}

    def fake_open(path, flags, *args, **kwargs):
        if str(path) == str(key_file):
            if what == "open":
                raise OSError(28, "No space left on device (synthetic)")
            state["key_fd"] = real_open(path, flags, *args, **kwargs)
            return state["key_fd"]
        return real_open(path, flags, *args, **kwargs)

    def fake_write(fd, data):
        if fd == state["key_fd"]:
            if what == "write":
                raise OSError(5, "I/O error (synthetic)")
            if what == "stall":
                return 0
            if what == "short":
                return real_write(fd, bytes(data[:3]))
        return real_write(fd, data)

    def fake_fsync(fd):
        if fd == state["key_fd"] and what == "fsync":
            raise OSError(5, "fsync failed (synthetic)")
        return real_fsync(fd)

    monkeypatch.setattr(os, "open", fake_open)
    monkeypatch.setattr(os, "write", fake_write)
    monkeypatch.setattr(os, "fsync", fake_fsync)


@pytest.mark.parametrize("what", ["open", "write", "stall", "fsync"])
def test_provision_merchant_commits_nothing_when_the_key_file_cannot_be_made_durable(live, tmp_path, monkeypatch,
                                                                                      what):
    config, chain = live
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", clock=clock)
    key_file = tmp_path / "noor.key"
    before = dump(config.database_path)
    _fail_key_io(monkeypatch, key_file, what)
    with pytest.raises(OSError):
        provision.provision_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", plan["confirmation"], clock=clock,
                                     key_file=str(key_file))
    monkeypatch.undo()
    assert dump(config.database_path) == before and not key_file.exists()
    assert not any(p.name.endswith(".lock") for p in tmp_path.iterdir())
    result = provision.provision_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", plan["confirmation"],
                                          clock=clock, key_file=str(key_file))  # the approved retry succeeds
    assert result["merchant"]["id"] == 2 and key_file.exists()


def test_short_writes_are_completed_and_the_key_is_usable(live, tmp_path, monkeypatch):
    config, chain = live
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", clock=clock)
    key_file = tmp_path / "noor.key"
    _fail_key_io(monkeypatch, key_file, "short")
    provision.provision_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", plan["confirmation"], clock=clock,
                                 key_file=str(key_file))
    monkeypatch.undo()
    key = key_file.read_text().strip()
    with OrderEngine(config.database_path) as engine:
        assert merchants.is_key_shape(key) and engine.merchant_for_key_hash(merchants.key_hash(key)) == (2, "active")


@pytest.mark.parametrize("step", ["key_file", "after_merchant_seller", "before_merchant_commit"])
def test_a_failure_after_the_key_file_removes_it_and_commits_nothing(live, tmp_path, step):
    config, chain = live
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", clock=clock)
    key_file = tmp_path / "noor.key"
    before = dump(config.database_path)
    seen = []

    def hook(name):
        seen.append((name, key_file.exists()))
        if name == step:
            raise RuntimeError(step)

    with pytest.raises(RuntimeError):
        provision.provision_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", plan["confirmation"], clock=clock,
                                     key_file=str(key_file), fault=hook)
    assert (step, True) in seen  # the key was durable before the failing step ...
    assert not key_file.exists() and dump(config.database_path) == before  # ... and removed with the rollback


@pytest.mark.parametrize("what", ["open", "write", "fsync"])
def test_live_merchant_key_rotation_keeps_the_old_key_when_the_new_file_fails(live, tmp_path, monkeypatch, capsys,
                                                                             what):
    from app.live import main
    config, chain = live
    old_file = tmp_path / "old.key"
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", key_file=str(old_file))
    old = old_file.read_text().strip()
    public = public_config(tmp_path, config)
    new_file = tmp_path / "new.key"
    _fail_key_io(monkeypatch, new_file, what)
    assert main(["merchant-key", "--config", str(public), "--merchant", "2", "--key-file", str(new_file)]) == 2
    monkeypatch.undo()
    assert not new_file.exists()
    with OrderEngine(config.database_path) as engine:
        assert engine.merchant_for_key_hash(merchants.key_hash(old)) == (2, "active")  # nothing rotated
    assert main(["merchant-key", "--config", str(public), "--merchant", "2", "--key-file", str(new_file)]) == 0
    new = new_file.read_text().strip()
    with OrderEngine(config.database_path) as engine:
        assert engine.merchant_for_key_hash(merchants.key_hash(new)) == (2, "active")
        assert engine.merchant_for_key_hash(merchants.key_hash(old)) is None


def _mock_cli(monkeypatch, *args):
    from app import cli
    monkeypatch.setattr(sys, "argv", ["app.cli", *args])
    return cli.main()


@pytest.mark.parametrize("what", ["write", "fsync"])
def test_mock_cli_register_and_rotate_commit_nothing_when_the_key_file_fails(tmp_path, monkeypatch, what):
    from app.provision import provision_mock
    database = tmp_path / "mock.db"
    with OrderEngine(database) as engine:
        provision_mock(engine)
    key_file = tmp_path / "m.key"
    before = dump(database)
    _fail_key_io(monkeypatch, key_file, what)
    with pytest.raises(OSError):
        _mock_cli(monkeypatch, "register-merchant", "--database", str(database), "--name", "Noor",
                  "--wallet", "0:" + "6" * 64, "--timezone", "UTC", "--key-file", str(key_file))
    with pytest.raises(OSError):
        _mock_cli(monkeypatch, "merchant-key", "--database", str(database), "--merchant", "1",
                  "--key-file", str(key_file))
    monkeypatch.undo()
    assert not key_file.exists() and dump(database) == before


# =========================================================================== (3) truthful receiver facts

def build_legacy_testnet(tmp_path):
    """A v2 TESTNET file (M6C era: receiver + checkpoint, no captured boundary), migrated offline to v6:
    seller 1 carries the legacy unattested disclosure."""
    config = live_config_for(tmp_path)
    conn = sqlite3.connect(config.database_path, isolation_level=None)
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("BEGIN IMMEDIATE")
    for statement in db._statements(db.SCHEMA_PATH.read_text()):
        conn.execute(statement)
    db._apply_journal(conn, 0)
    conn.execute("INSERT INTO sellers VALUES (1, 'Till TESTNET DEMO', 'testnet', ?, ?)", (WALLET_A, TS))
    conn.execute("INSERT INTO watcher_checkpoints VALUES (1, ?, ?, ?)", (HEAD_HASH, HEAD_LT, TS))
    conn.execute("PRAGMA user_version = 2")
    conn.execute("COMMIT")
    conn.close()
    with OrderEngine(config.database_path, migrate_legacy=True) as engine:
        assert engine.boundary_summary(1)["kind"] == "legacy_unattested_boundary"
    return config


def test_legacy_seller_one_is_labelled_legacy_unattested_never_audited(tmp_path, capsys):
    from app.live import main
    config = build_legacy_testnet(tmp_path)
    chain = MultiChain()
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC")  # the legacy bootstrap may take audited merchants
    with OrderEngine(config.database_path) as engine:
        assert engine.receiver_audit_state(1) == "legacy_unattested"
        assert engine.receiver_audit_state(2) == "audited"
    public = public_config(tmp_path, config)
    assert main(["merchants", "--config", str(public)]) == 0
    lines = dict(line.split("\t", 1) for line in capsys.readouterr().out.splitlines())
    assert "\tlegacy-unattested\t" in lines["1"] and "\taudited\t" not in lines["1"]
    assert "\taudited\t" in lines["2"]


def test_simulated_merchant_is_listed_unverified(tmp_path, capsys):
    from app.live import main
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    with OrderEngine(config.database_path) as engine:
        engine.register_merchant("Sim Shop", WALLET_C, "UTC")
        assert engine.receiver_audit_state(2) == "unverified" and engine.receiver_audit_state(1) == "audited"
    assert main(["merchants", "--config", str(public_config(tmp_path, config))]) == 0
    out = capsys.readouterr().out
    assert "\tUNVERIFIED\t" in out.splitlines()[1] and "\taudited\t" in out.splitlines()[0]


def _shape(value):
    if isinstance(value, dict):
        return {k: _shape(v) for k, v in value.items()}
    if isinstance(value, list):
        return ["list"]
    return "leaf"


def test_readiness_receiver_facts_belong_to_the_session_merchant(tmp_path):
    from test_m11_routing import running
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC")
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        engine.register_merchant("Sim Shop", WALLET_C, "UTC")
    with running(config, chain) as live:
        reports = {}
        for sid in (1, 2, 3):
            token = live.pair(sid)["session_token"]
            reports[sid] = live.client.get("/seller/readiness", headers={"Authorization": f"Bearer {token}"}).json()
        a, b, sim = (reports[i]["providers"]["payments"] for i in (1, 2, 3))
        assert a["receiver"] == {"configured": True, "synthetic": False, "owned_acknowledged": True,
                                 "ownership_verified": False}
        assert b["receiver"] == {"configured": True, "synthetic": False, "owned_acknowledged": False,
                                 "ownership_verified": False}
        assert a["configured"] is True and b["configured"] is True and sim["configured"] is False
        assert sim["receiver"]["owned_acknowledged"] is False
        assert _shape(reports[1]) == _shape(reports[2])  # unchanged interface: same keys
        assert {k: type(v) for k, v in a["receiver"].items()} == {k: type(v) for k, v in b["receiver"].items()}
        for report in reports.values():
            text = json.dumps(report)
            assert WALLET_A not in text and WALLET_B not in text and WALLET_C not in text
            assert WALLET_B.split(":")[1] not in text


def test_legacy_seller_one_readiness_is_not_reported_as_audited(tmp_path):
    from test_m11_routing import running
    config = build_legacy_testnet(tmp_path)
    chain = MultiChain()
    with running(config, chain) as live:
        token = live.pair(1)["session_token"]
        report = live.client.get("/seller/readiness", headers={"Authorization": f"Bearer {token}"}).json()
    assert report["provisioning_boundary"]["kind"] == "legacy_unattested_boundary"
    assert report["providers"]["payments"]["receiver"]["owned_acknowledged"] is True  # the configured receiver
    assert report["providers"]["payments"]["receiver"]["ownership_verified"] is False


def test_mock_readiness_marks_only_synthetic_receivers_synthetic(tmp_path):
    from fastapi.testclient import TestClient
    from app.config import AppConfig
    from app.main import create_app
    from app.provision import add_two_merchants, provision_mock
    database = tmp_path / "till.db"
    with OrderEngine(database, clock=ManualClock(START)) as engine:
        provision_mock(engine)
    add_two_merchants(database, key_file=tmp_path / "m2.key")
    with OrderEngine(database, clock=ManualClock(START)) as engine:
        engine.register_merchant("Real Looking", "0:" + "7" * 64, "UTC")
    app = create_app(config=AppConfig(database_path=str(database), poll_interval=3600), clock=ManualClock(START))
    with TestClient(app) as client:
        rt = app.state.runtime
        facts = {}
        for sid in (1, 2, 3):
            token = client.post("/pair", json={"pairing_code": Auth(rt.engine).issue_pairing_code(sid)}).json()
            report = client.get("/seller/readiness", headers={"Authorization": f"Bearer {token['session_token']}"})
            facts[sid] = report.json()["providers"]["payments"]
    assert [facts[i]["receiver"]["synthetic"] for i in (1, 2, 3)] == [True, True, False]
    assert all(facts[i]["receiver"]["owned_acknowledged"] is False for i in (1, 2, 3))
    assert all(facts[i]["simulation"] is True and facts[i]["configured"] is True for i in (1, 2, 3))
