"""Milestone 6D: audited initial provisioning boundary (docs/39 §4 acceptance matrix, docs/40).

Real durable SQLite throughout. The four GENUINE testnet fixtures
(docs/references/f1-testnet-records-2026-11-25/) are served by an offline fake
client; there are no network calls, credentials, wallets or live services. Rows
appended after the boundary head are SYNTHETIC and marked as such.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import inspect
import json
import os
from pathlib import Path
import signal
import sqlite3
import subprocess
import sys
import threading
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import boundary, db, history, journal, provision
from app.auth import Auth
from app.boundary import CaptureRefused
from app.config import AppConfig
from app.contracts import Checkpoint, DomainError, PaymentObservation
from app.history import HistoryBlocked, HistoryIntegrityError, HistoryWindow, HistorySource
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.watcher import Watcher
from boundary_support import (ACTIVATION_LT, FIXTURE_DIR, FIXTURE_FILES, HEAD_HASH, HEAD_LT, MANIFEST,
                              POSITIVE_NANO, POSITIVE_ROWS, RECEIVER, FixtureClient, fixture_bytes, genuine_rows,
                              synthetic_payment_after, live_config_for)

BACKEND = Path(__file__).resolve().parents[1]
TESTS = Path(__file__).resolve().parent
START = datetime(2026, 11, 25, 16, 0, 0, tzinfo=timezone.utc)
CHAIN_NOW = int(START.timestamp())
#: Reproducible plan digest of the genuine 2026-11-25 window (till-provision-plan.v1).
GENUINE_PLAN_DIGEST = "df7bdd79982634cc237caa515c0545c7d278c2809f8e7af623eb15278075a9c5"
FIXTURE_TEXT_MARKERS = ("w5_external_signed_request", "message_content", "trace_id")


def clock():
    return START


def plan(client=None, **bounds):
    return boundary.capture_boundary(client or FixtureClient(), RECEIVER, clock=clock, **bounds)


def provision_genuine(tmp_path, client=None, **kwargs):
    config = live_config_for(tmp_path)
    confirm = plan().confirmation
    summary = provision.provision_testnet_database(config, client or FixtureClient(), confirm, clock=clock, **kwargs)
    return config, summary


def raw(path, sql, params=()):
    conn = sqlite3.connect(path)
    try:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def engine_raw(engine, sql, params=()):
    with engine.transaction() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def table_dump(path):
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                             "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}
    finally:
        conn.close()


def listing(directory):
    return sorted(p.name for p in Path(directory).iterdir())


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def assert_no_leftovers(tmp_path, *, final_present=False):
    names = listing(tmp_path)
    assert names == (["live.db"] if final_present else []), names


# ---------------------------------------------------------------------------
# 1. Genuine replay
# ---------------------------------------------------------------------------

class TestGenuineReplay:
    def test_fixtures_are_byte_exact_canonical_rows_matching_manifest(self):
        for entry in MANIFEST["fixtures"]:
            data = fixture_bytes(entry["file"])
            assert hashlib.sha256(data).hexdigest() == entry["sha256"]
            assert history.canonical_bytes(history.strict_json_loads(data)) + b"\n" == data

    def test_plan_digest_is_reproducible_and_discloses_positive_credit(self):
        first, second = plan(), plan()
        assert first.plan_digest == second.plan_digest == GENUINE_PLAN_DIGEST
        rebuilt = boundary.capture_from_rows(RECEIVER, genuine_rows(), provider="other", endpoint="mock:other",
                                             captured_at="2030-01-01T00:00:00Z")
        assert rebuilt.plan_digest == GENUINE_PLAN_DIGEST  # time/provider are not part of the plan
        assert first.kind == "captured_head" and first.head == (HEAD_HASH, HEAD_LT)
        assert first.confirmation == f"{HEAD_LT}:{GENUINE_PLAN_DIGEST}"
        d = first.disclosure
        assert d["row_count"] == 4 and d["treatment"] == "pre_till_excluded"
        assert (d["positive_credit_rows"], d["positive_credit_nano"]) == (POSITIVE_ROWS, POSITIVE_NANO)
        assert d["categories"]["aborted"] == 2 and d["categories"]["external_in_marker"] == 1
        activation = next(r for r in d["rows"] if r["tx_lt"] == ACTIVATION_LT)
        assert activation["incoming_credit_nano"] is None
        assert "verified_non_credit" not in json.dumps(d)  # observed facts, never a verdict
        assert [r["incoming_credit_nano"] for r in d["rows"]] == ["2000000000", "1000000", None, "100000000"]

    def test_plan_digest_encoding_matches_documented_structure(self):
        capture = plan()
        assert sorted(capture.plan) == ["disclosure", "encoding", "head", "kind", "network", "plan_version",
                                        "predecessor_zero_verified", "receiver", "rows"]
        assert capture.plan["plan_version"] == "till-provision-plan.v1"
        assert capture.plan_digest == hashlib.sha256(history.canonical_bytes(capture.plan)).hexdigest()
        assert [r["raw_sha256"] for r in capture.plan["rows"]] == \
            [hashlib.sha256(fixture_bytes(n)[:-1]).hexdigest() for n in FIXTURE_FILES]
        assert capture.plan["rows"][0]["prev_tx_hash"] == "0" * 64 and capture.plan["rows"][0]["prev_tx_lt"] == "0"

    def test_provision_retains_rows_byte_exact_and_creates_nothing_financial(self, tmp_path):
        config, summary = provision_genuine(tmp_path)
        assert_no_leftovers(tmp_path, final_present=True)
        assert summary["kind"] == "captured_head" and summary["head_tx_lt"] == HEAD_LT
        assert (summary["pre_boundary_rows"], summary["positive_credit_rows"], summary["positive_credit_nano"]) == \
            (4, POSITIVE_ROWS, POSITIVE_NANO)
        assert summary["plan_digest"] == GENUINE_PLAN_DIGEST
        with OrderEngine(config.database_path, clock=clock) as engine:
            stored = engine_raw(engine, "SELECT raw_json FROM pre_boundary_evidence ORDER BY position")
            assert [r[0].encode() + b"\n" for r in stored] == [fixture_bytes(n) for n in FIXTURE_FILES]
            for table in ("history_evidence", "history_assessments", "history_dispositions", "payments",
                          "history_batches", "orders"):
                assert engine_raw(engine, f"SELECT count(*) FROM {table}") == [(0,)], table
            assert engine.get_checkpoint(1) == Checkpoint(HEAD_HASH, HEAD_LT)
            assert engine.boundary_summary(1) == summary
            assert engine.history_audit_summary(1)["provisioning_boundary"] == summary
            [(kind, lt, user_version)] = engine_raw(
                engine, "SELECT kind, head_tx_lt, (SELECT schema_version FROM provisioning_boundary) "
                        "FROM provisioning_boundary")
            assert (kind, lt, user_version) == ("captured_head", HEAD_LT, 3)

    def test_live_cli_plan_creates_no_file_then_confirmed_provision(self, tmp_path, capsys):
        config = live_config_for(tmp_path / "db")
        (tmp_path / "db").mkdir()
        public = tmp_path / "public.json"
        public.write_text(json.dumps({"TILL_MODE": "testnet-demo", "TON_NETWORK": "testnet",
                                      "DATABASE_PATH": config.database_path,
                                      "PUBLIC_BASE_URL": "https://checkout.example.org",
                                      "ALLOWED_ORIGINS": "https://app.example.org",
                                      "TILL_RECEIVER_ADDRESS": config.receiver_address,
                                      "TILL_RECEIVER_OWNED": "true", "TILL_POLL_INTERVAL": "2"}))
        from app.live import main
        client = FixtureClient()
        with patch("app.watcher.ToncenterClient", return_value=client), \
                patch("app.live.secret_file") as secret:
            assert main(["provision", "--config", str(public), "--authorize-live-services"]) == 2
            assert "confirm-boundary" in capsys.readouterr().err and client.calls == []
            assert main(["provision-plan", "--config", str(public)]) == 2  # authorization gate first
            assert client.calls == []
            assert main(["provision-plan", "--config", str(public), "--authorize-live-services"]) == 0
            out = capsys.readouterr().out
            assert listing(tmp_path / "db") == []  # read-only: no database, lock or temp file
            assert f"--confirm-boundary {HEAD_LT}:{GENUINE_PLAN_DIGEST}" in out
            assert "positive incoming credit: 3 row(s), 2101000000 nano" in out
            assert not any(marker in out for marker in FIXTURE_TEXT_MARKERS)  # no raw evidence printed
            wrong = f"{HEAD_LT}:{'0' * 64}"
            assert main(["provision", "--config", str(public), "--authorize-live-services",
                         "--confirm-boundary", wrong]) == 2
            assert "plan_mismatch" in capsys.readouterr().err and listing(tmp_path / "db") == []
            assert main(["provision", "--config", str(public), "--authorize-live-services",
                         "--confirm-boundary", "not-a-confirmation"]) == 2
            assert main(["provision", "--config", str(public), "--authorize-live-services",
                         "--confirm-boundary", f"{HEAD_LT}:{GENUINE_PLAN_DIGEST}"]) == 0
            assert "audited from LT 112006266000003" in capsys.readouterr().out
            secret.assert_not_called()
            assert listing(tmp_path / "db") == ["live.db"]
            before = sha(config.database_path)
            assert main(["provision", "--config", str(public), "--authorize-live-services",
                         "--confirm-boundary", f"{HEAD_LT}:{GENUINE_PLAN_DIGEST}"]) == 2
            assert main(["provision-plan", "--config", str(public), "--authorize-live-services"]) == 2
            assert sha(config.database_path) == before


# ---------------------------------------------------------------------------
# 2. No misclassification of pre-boundary history
# ---------------------------------------------------------------------------

@pytest.fixture
def provisioned(tmp_path):
    config, _ = provision_genuine(tmp_path)
    engine = OrderEngine(config.database_path, clock=ManualClock(START))
    yield config, engine
    engine.close()


PAYMENT_SQL = ("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, observed_at, "
               "amount_nano, comment, order_code, referenced_code, classification) VALUES ('testnet', 1, ?, ?, ?, "
               "'2026-11-25T16:00:00Z', '2026-11-25T16:00:00Z', 5, NULL, NULL, NULL, 'invalid_comment')")


def pre_identities():
    return [history.row_identity(r) for r in genuine_rows()]


class TestNoMisclassification:
    def test_raw_sql_payment_for_any_pre_boundary_identity_or_lt_is_rejected(self, provisioned):
        _, engine = provisioned
        receiver = engine.get_seller(1)["wallet_address"]
        attempts = [(h, lt) for h, lt in pre_identities()]
        attempts += [("ab" * 32, lt) for _, lt in pre_identities()]           # new hash, pre-boundary LT
        attempts += [(h, "999999999999999999") for h, _ in pre_identities()]  # pre-boundary hash, later LT
        attempts += [(h.upper(), "999999999999999998") for h, _ in pre_identities()]
        attempts += [("cd" * 32, "112006266000002"), ("cd" * 32, "1"), ("cd" * 32, "99999999999999")]
        for tx_hash, tx_lt in attempts:
            with pytest.raises(sqlite3.IntegrityError, match="pre-boundary"):
                engine_raw(engine, PAYMENT_SQL, (receiver, tx_hash, tx_lt))
        with pytest.raises(sqlite3.IntegrityError, match="canonical"):  # leading zeros cannot dodge the compare
            engine_raw(engine, PAYMENT_SQL, (receiver, "ef" * 32, "0112006266000004"))
        engine_raw(engine, PAYMENT_SQL, (receiver, "ef" * 32, "112006266000004"))  # strictly after: allowed
        assert engine_raw(engine, "SELECT count(*) FROM payments") == [(1,)]

    def test_raw_sql_journal_evidence_and_disposition_for_pre_boundary_are_rejected(self, provisioned):
        _, engine = provisioned
        receiver = engine.get_seller(1)["wallet_address"]
        evidence_sql = (
            "INSERT INTO history_evidence (network, seller_id, receiving_account, provider, endpoint, simulated, "
            "first_fetched_at, tx_hash, tx_lt, prev_tx_hash, prev_tx_lt, encoding_version, raw_json, raw_bytes, "
            "raw_sha256, projection_version, projection_json, projection_sha256, adapter_version, evidence_digest) "
            "VALUES ('testnet', 1, ?, 'p', 'mock:p', 0, '2026-11-25T16:00:00Z', ?, ?, NULL, NULL, 'till-cjson.v1', "
            "'{}', 2, ?, 'till-projection.v1', '[]', ?, 'a', ?)")
        for tx_hash, tx_lt in pre_identities():
            with pytest.raises(sqlite3.IntegrityError, match="pre-boundary"):
                engine_raw(engine, evidence_sql, (receiver, tx_hash, tx_lt, "a" * 64, "b" * 64,
                                                  hashlib.sha256(tx_hash.encode()).hexdigest()))
        disposition_sql = (
            "INSERT INTO history_dispositions (network, seller_id, receiving_account, tx_hash, tx_lt, prev_tx_hash, "
            "prev_tx_lt, evidence_id, assessment_id, batch_id, batch_position, kind, incoming_value_nano, payment_id, "
            "reason_code, profile_approval_id, created_at) VALUES ('testnet', 1, ?, ?, ?, ?, '0', 1, 1, 1, 0, "
            "'verified_non_credit', '0', NULL, 'x', 1, '2026-11-25T16:00:00Z')")
        for tx_hash, tx_lt in pre_identities():
            with pytest.raises(sqlite3.IntegrityError):
                engine_raw(engine, disposition_sql, (receiver, tx_hash, tx_lt, "0" * 64))
        # The v3 trigger alone rejects it, independent of the other disposition guards.
        with engine.transaction() as conn:
            [(sql,)] = conn.execute("SELECT sql FROM sqlite_master WHERE name = "
                                    "'history_dispositions_not_pre_boundary'").fetchall()
        assert "length(NEW.tx_lt) < length(b.head_tx_lt)" in sql

    def test_engine_apis_cannot_credit_or_dispose_pre_boundary_rows(self, provisioned):
        _, engine = provisioned
        receiver = engine.get_seller(1)["wallet_address"]
        engine.upsert_customer(1, 1001, 1001, "alex")
        rows = genuine_rows()
        for row in rows:
            tx_hash, tx_lt = history.row_identity(row)
            with pytest.raises(DomainError):
                engine.process_batch(1, [PaymentObservation(receiver, tx_hash, tx_lt, "2026-11-25T16:00:00Z", 5,
                                                            None)])
        source = HistorySource("toncenter-testnet-v3", "https://testnet.toncenter.com/api/v3/transactions",
                               False, "2026-11-25T16:00:00Z")
        head = Checkpoint(HEAD_HASH, HEAD_LT)
        # Replaying pre-boundary history from the empty boundary is stale (the checkpoint is the head).
        with pytest.raises(history.StaleHistoryBatch):
            engine.commit_verified_history_batch(HistoryWindow(1, Checkpoint(None, None), head, tuple(rows), source))
        # Re-presenting the head (or any older row) after the boundary is blocked, never disposed.
        with pytest.raises((HistoryBlocked, HistoryIntegrityError)):
            engine.commit_verified_history_batch(HistoryWindow(1, head, head, (rows[-1],), source, anchor=rows[-1]))
        # A post-boundary row that reuses a pre-boundary hash is an integrity conflict.
        clash = synthetic_payment_after(rows[-1], lt=int(HEAD_LT) + 10, amount_nano=7, comment=None,
                                        now=CHAIN_NOW)
        clash["hash"] = rows[1]["hash"]
        new_head = Checkpoint(history.row_identity(clash)[0], clash["lt"])
        with pytest.raises(HistoryIntegrityError, match="pre_boundary_identity"):
            engine.commit_verified_history_batch(HistoryWindow(1, head, new_head, (clash,), source, anchor=rows[-1]))
        for table in ("history_evidence", "history_assessments", "history_dispositions", "payments",
                      "history_batches"):
            assert engine_raw(engine, f"SELECT count(*) FROM {table}") == [(0,)], table
        assert engine.get_checkpoint(1) == head
        assert engine_raw(engine, "SELECT count(*) FROM history_window_observations")[0][0] >= 1

    def test_failed_window_observation_never_stores_pre_boundary_rows_as_evidence(self, provisioned):
        _, engine = provisioned
        source = HistorySource("toncenter-testnet-v3", "https://testnet.toncenter.com/api/v3/transactions",
                               False, "2026-11-25T16:00:00Z")
        engine.record_history_observation(1, Checkpoint(HEAD_HASH, HEAD_LT), "continuity_gap", "gap",
                                          genuine_rows(), source)
        assert engine_raw(engine, "SELECT count(*) FROM history_evidence") == [(0,)]
        assert engine_raw(engine, "SELECT count(*) FROM history_window_observations") == [(1,)]


# ---------------------------------------------------------------------------
# 3. Post-boundary reconciliation through the real watcher
# ---------------------------------------------------------------------------

class TestPostBoundaryReconciliation:
    def test_first_poll_is_healthy_and_a_new_payment_commits_exactly_once(self, tmp_path):
        client = FixtureClient()
        config, _ = provision_genuine(tmp_path, client=client)
        engine = OrderEngine(config.database_path, clock=ManualClock(START))
        try:
            poller = Watcher(engine, client, clock=engine.now)
            first = poller.poll_once()
            assert first["status"] == "healthy" and first["applied"] == 0 and first["new_rows"] == 0
            assert engine.list_payments(1) == [] and engine.get_checkpoint(1) == Checkpoint(HEAD_HASH, HEAD_LT)
            assert engine_raw(engine, "SELECT count(*) FROM history_evidence") == [(0,)]  # head anchor not re-stored
            engine.upsert_customer(1, 1001, 1001, "alex")
            order = engine.create_order(1, 1001, "alex", 250_000_000, "m6d-draft")
            new = synthetic_payment_after(client.rows[-1], lt=int(HEAD_LT) + 1000, amount_nano=250_000_000,
                                          comment=order["code"], now=CHAIN_NOW + 5)
            client.append(new)
            summary = poller.poll_once()
            assert summary["status"] == "healthy" and summary["applied"] == 1
            assert engine.get_order(order["code"])["status"] == "paid"
            assert poller.poll_once()["applied"] == 0
        finally:
            engine.close()
        with OrderEngine(config.database_path, clock=ManualClock(START)) as reopened:
            assert len(reopened.list_payments(1)) == 1
            assert reopened.get_checkpoint(1).tx_lt == new["lt"]
            assert Watcher(reopened, client, clock=reopened.now).poll_once()["applied"] == 0
            assert len(reopened.list_payments(1)) == 1
            assert reopened.boundary_summary(1)["head_tx_lt"] == HEAD_LT  # boundary itself never moves
            [(count,)] = engine_raw(reopened, "SELECT count(*) FROM history_dispositions")
            assert count == 1

    def test_unsupported_post_boundary_row_blocks_across_restart(self, tmp_path):
        client = FixtureClient()
        config, _ = provision_genuine(tmp_path, client=client)

        def aborted(row):  # same shape as the genuine aborted positive credit: never skipped
            row["description"]["aborted"] = True
            row["description"]["compute_ph"] = {"skipped": True, "reason": "no_state"}
        client.append(synthetic_payment_after(client.rows[-1], lt=int(HEAD_LT) + 50, amount_nano=9,
                                              comment=None, now=CHAIN_NOW, mutate=aborted))
        for _ in range(2):
            with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
                poller = Watcher(engine, client, clock=engine.now)
                assert poller.poll_once()["status"] == "error"
                assert "unsupported transaction" in poller.last_error
                assert engine.get_checkpoint(1) == Checkpoint(HEAD_HASH, HEAD_LT)
                assert engine.list_payments(1) == []
                assert engine_raw(engine, "SELECT count(*) FROM history_dispositions") == [(0,)]
                lts = [r[0] for r in engine_raw(engine, "SELECT tx_lt FROM history_evidence")]
                assert lts == [str(int(HEAD_LT) + 50)]  # only the post-boundary row is journal evidence

    def test_contradicting_refetched_head_is_an_anchor_conflict(self, tmp_path):
        client = FixtureClient()
        config, _ = provision_genuine(tmp_path, client=client)
        client.append(synthetic_payment_after(client.rows[-1], lt=int(HEAD_LT) + 3, amount_nano=11, comment=None,
                                              now=CHAIN_NOW))
        client.rows[3]["in_msg"]["value"] = "100000001"  # provider later reports a different head value
        with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
            poller = Watcher(engine, client, clock=engine.now)
            assert poller.poll_once()["status"] == "error" and "anchor_conflict" in poller.last_error
            assert engine.list_payments(1) == [] and engine.get_checkpoint(1).tx_lt == HEAD_LT


# ---------------------------------------------------------------------------
# 4. Never reset, replace or advance through provisioning
# ---------------------------------------------------------------------------

class TestNeverResetOrAdvance:
    def test_existing_path_or_any_sidecar_refuses_byte_identically(self, tmp_path):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation
        for suffix in ("", "-wal", "-shm", "-journal"):
            path = Path(config.database_path + suffix)
            path.write_bytes(b"existing operator bytes " + suffix.encode())
            before = listing(tmp_path)
            client = FixtureClient()
            with pytest.raises(CaptureRefused) as refused:
                provision.provision_testnet_database(config, client, confirm, clock=clock)
            assert refused.value.reason_code == "database_exists" and client.calls == []
            with pytest.raises(CaptureRefused):
                provision.plan_testnet(config, client, clock=clock)
            assert path.read_bytes() == b"existing operator bytes " + suffix.encode()
            assert listing(tmp_path) == before
            path.unlink()

    def test_provisioned_database_refuses_any_second_boundary(self, provisioned, tmp_path):
        config, engine = provisioned
        before = table_dump(config.database_path)
        capture = plan()
        with pytest.raises(DomainError, match="not_pristine"):
            engine.provision_boundary("Again", capture, capture.plan_digest)
        with pytest.raises(ValueError, match="already provisioned"):
            provision.provision_testnet(engine, config, capture)
        with pytest.raises(DomainError):
            engine.initialize_checkpoint(1, Checkpoint(None, None))
        with pytest.raises(DomainError):
            engine.initialize_checkpoint(1, Checkpoint(HEAD_HASH, "112006266000004"))
        engine.initialize_checkpoint(1, Checkpoint(HEAD_HASH, HEAD_LT))  # identical: idempotent no-op
        boundary_cols = ", ".join(boundary.BOUNDARY_COLUMNS) + ", boundary_digest"
        with pytest.raises(sqlite3.IntegrityError):
            engine_raw(engine, f"INSERT INTO provisioning_boundary ({boundary_cols}) SELECT {boundary_cols.replace('boundary_digest', 'upper(boundary_digest)')} FROM provisioning_boundary")
        assert table_dump(config.database_path) == before

    @pytest.mark.parametrize("sql", [
        "UPDATE provisioning_boundary SET head_tx_lt = '1'",
        "UPDATE provisioning_boundary SET kind = 'simulation_empty'",
        "DELETE FROM provisioning_boundary",
        "UPDATE pre_boundary_evidence SET raw_json = raw_json",
        "DELETE FROM pre_boundary_evidence",
        "UPDATE watcher_checkpoints SET tx_hash = NULL, tx_lt = NULL",
        "UPDATE watcher_checkpoints SET tx_lt = '112006266000009'",
        "DELETE FROM watcher_checkpoints",
        "UPDATE boundary_schema_origin SET origin = origin",
        "DELETE FROM boundary_schema_origin",
        "INSERT INTO pre_boundary_evidence (boundary_id, receiving_account, position, tx_hash, tx_lt, prev_tx_hash, "
        "prev_tx_lt, encoding_version, raw_json, raw_bytes, raw_sha256) SELECT boundary_id, receiving_account, 4, "
        "'ab' || substr(tx_hash, 3), '1', prev_tx_hash, prev_tx_lt, encoding_version, raw_json, raw_bytes, raw_sha256 "
        "FROM pre_boundary_evidence WHERE position = 0",
    ])
    def test_boundary_evidence_and_checkpoint_are_immutable(self, provisioned, sql):
        config, engine = provisioned
        before = table_dump(config.database_path)
        with pytest.raises(sqlite3.IntegrityError):
            engine_raw(engine, sql)
        assert table_dump(config.database_path) == before

    def test_checkpoint_insert_without_boundary_and_boundary_after_activity_rejected(self, tmp_path):
        with OrderEngine(tmp_path / "m.db", clock=ManualClock(START)) as engine:
            engine.provision_seller("Seller", "0:" + "5" * 64)
            with pytest.raises(sqlite3.IntegrityError, match="provisioning boundary"):
                engine_raw(engine, "INSERT INTO watcher_checkpoints VALUES (1, NULL, NULL, '2026-11-25T16:00:00Z')")
            engine.upsert_customer(1, 1001, 1001, "alex")
            engine.create_order(1, 1001, "alex", 10, "draft")
            with pytest.raises(DomainError, match="pristine"):
                engine.initialize_checkpoint(1, Checkpoint(None, None))  # order exists
            assert engine.get_checkpoint(1) is None
            engine.provision_seller("Second", "0:" + "6" * 64, seller_id=2)
            engine.process_batch(2, [PaymentObservation("0:" + "6" * 64, "ab" * 32, "5", "2026-11-25T16:00:00Z", 3,
                                                        None)])
            with pytest.raises(DomainError, match="pristine"):
                engine.initialize_checkpoint(2, Checkpoint(None, None))  # payment exists
            engine.provision_seller("Third", "0:" + "7" * 64, seller_id=3)
            capture_cols = ", ".join(boundary.BOUNDARY_COLUMNS) + ", boundary_digest"
            values = ("3, 'testnet', '0:" + "7" * 64 + "', 'empty_account', NULL, NULL, 1, 0, '[]', '" + "a" * 64 +
                      "', '{}', 0, '0', 'p', 'mock:p', '2026-11-25T16:00:00Z', '2026-11-25T16:00:00Z', '" + "b" * 64 +
                      "', 'till-provisioning-boundary.v1', 's', 3, '" + "c" * 64 + "'")
            with pytest.raises(sqlite3.IntegrityError, match="pristine"):  # live kinds need a pristine database
                engine_raw(engine, f"INSERT INTO provisioning_boundary ({capture_cols}) VALUES ({values})")
            engine.initialize_checkpoint(3, Checkpoint(None, None))  # simulation_empty: per-seller pristine
            assert engine.boundary_summary(3)["kind"] == "simulation_empty"

    def test_existing_mock_database_cannot_be_live_provisioned(self, tmp_path):
        config = live_config_for(tmp_path)
        with OrderEngine(config.database_path) as engine:
            provision.provision_mock(engine)
            capture = plan()
            with pytest.raises(DomainError, match="not_pristine"):
                engine.provision_boundary("x", capture, capture.plan_digest)
            assert engine.get_checkpoint(1) == Checkpoint(None, None)


# ---------------------------------------------------------------------------
# 5. Atomicity: failure and SIGKILL injection at every step; concurrency
# ---------------------------------------------------------------------------

STEPS = ["lock", "temp_create", "recapture", "after_seller", "after_boundary", "after_pre_boundary_evidence#1",
         "after_pre_boundary_evidence#2", "after_pre_boundary_evidence#3", "after_pre_boundary_evidence#4",
         "after_provision_checkpoint", "before_provision_commit", "commit", "integrity_check", "reopen_verify",
         "head_reread", "fsync", "link", "dir_fsync", "unlink_temp"]


class Injected(RuntimeError):
    pass


def fault_at(target):
    name, _, nth = target.partition("#")
    nth = int(nth or 1)
    seen = {"n": 0}

    def hook(step):
        if step == name:
            seen["n"] += 1
            if seen["n"] == nth:
                raise Injected(target)
    return hook


class TestAtomicity:
    @pytest.mark.parametrize("step", STEPS)
    def test_failure_at_each_step_leaves_no_final_path_and_no_debris(self, tmp_path, step):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation
        with pytest.raises(Injected):
            provision.provision_testnet_database(config, FixtureClient(), confirm, clock=clock, fault=fault_at(step))
        assert_no_leftovers(tmp_path)  # no final path, temp, sidecar or lock
        summary = provision.provision_testnet_database(config, FixtureClient(), confirm, clock=clock)
        assert summary["head_tx_lt"] == HEAD_LT
        assert_no_leftovers(tmp_path, final_present=True)

    @pytest.mark.parametrize("step", STEPS)
    def test_sigkill_at_each_step_leaves_no_or_a_complete_verified_database(self, tmp_path, step):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation
        script = f"""
import os, signal, sys
sys.path[:0] = [{str(BACKEND)!r}, {str(TESTS)!r}]
from datetime import datetime, timezone
from app import provision
from boundary_support import FixtureClient, live_config_for
name, _, nth = {step!r}.partition("#")
nth = int(nth or 1)
seen = [0]
def hook(step):
    if step == name:
        seen[0] += 1
        if seen[0] == nth:
            os.kill(os.getpid(), signal.SIGKILL)
provision.provision_testnet_database(live_config_for({str(tmp_path)!r}), FixtureClient(), {confirm!r},
    clock=lambda: datetime(2026, 11, 25, 16, tzinfo=timezone.utc), fault=hook)
"""
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=120)
        assert proc.returncode == -signal.SIGKILL, proc.stderr.decode()[-2000:]
        final = Path(config.database_path)
        assert not any(Path(config.database_path + s).exists() for s in ("-wal", "-shm", "-journal"))
        if final.exists():
            assert step in ("link", "dir_fsync", "unlink_temp")
            with OrderEngine(final) as engine:  # opens only if every digest re-verifies
                assert engine.boundary_summary(1)["plan_digest"] == GENUINE_PLAN_DIGEST
                assert engine.get_checkpoint(1) == Checkpoint(HEAD_HASH, HEAD_LT)
        else:
            assert step not in ("link", "dir_fsync", "unlink_temp")
            # A rerun reclaims the killed run's temp/lock under the lock and succeeds.
            provision.provision_testnet_database(config, FixtureClient(), confirm, clock=clock)
            assert_no_leftovers(tmp_path, final_present=True)

    def test_concurrent_provisioner_is_refused_while_one_holds_the_lock(self, tmp_path):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation
        entered, release = threading.Event(), threading.Event()
        results = {}

        def hook(step):
            if step == "temp_create":
                entered.set()
                assert release.wait(30)

        def first():
            results["first"] = provision.provision_testnet_database(config, FixtureClient(), confirm, clock=clock,
                                                                    fault=hook)
        thread = threading.Thread(target=first)
        thread.start()
        assert entered.wait(30)
        with pytest.raises(CaptureRefused) as refused:
            provision.provision_testnet_database(config, FixtureClient(), confirm, clock=clock)
        assert refused.value.reason_code == "concurrent_provisioning"
        release.set()
        thread.join(60)
        assert results["first"]["head_tx_lt"] == HEAD_LT
        with pytest.raises(CaptureRefused) as again:
            provision.provision_testnet_database(config, FixtureClient(), confirm, clock=clock)
        assert again.value.reason_code == "database_exists"
        assert_no_leftovers(tmp_path, final_present=True)

    def test_concurrent_processes_exactly_one_succeeds(self, tmp_path):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation
        script = f"""
import sys
sys.path[:0] = [{str(BACKEND)!r}, {str(TESTS)!r}]
from datetime import datetime, timezone
from app import provision
from app.boundary import CaptureRefused
from boundary_support import FixtureClient, live_config_for
try:
    provision.provision_testnet_database(live_config_for({str(tmp_path)!r}), FixtureClient(), {confirm!r},
        clock=lambda: datetime(2026, 11, 25, 16, tzinfo=timezone.utc))
except CaptureRefused as exc:
    print(exc.reason_code); sys.exit(3)
print("ok")
"""
        procs = [subprocess.Popen([sys.executable, "-c", script], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                 for _ in range(4)]
        outcomes = [(p.wait(120), p.stdout.read().decode().strip(), p.stderr.read().decode()) for p in procs]
        for p in procs:
            p.stdout.close()
            p.stderr.close()
        assert [o[0] for o in outcomes].count(0) == 1, outcomes
        assert all(o[0] == 3 and o[1] in ("concurrent_provisioning", "database_exists")
                   for o in outcomes if o[0] != 0), outcomes
        with OrderEngine(config.database_path) as engine:
            assert engine.boundary_summary(1)["plan_digest"] == GENUINE_PLAN_DIGEST
        assert_no_leftovers(tmp_path, final_present=True)


# ---------------------------------------------------------------------------
# 6. Capture integrity (no truncation path)
# ---------------------------------------------------------------------------

def mutated(change):
    rows = genuine_rows()
    change(rows)
    return FixtureClient(rows)


class TestCaptureIntegrity:
    @pytest.mark.parametrize("change, code", [
        (lambda rows: rows.pop(1), "continuity_gap"),                                     # interior gap
        (lambda rows: rows[2].__setitem__("account", "0:" + "4" * 64), "account_mismatch"),
        (lambda rows: rows.insert(2, dict(rows[2])), "duplicate_identity"),             # duplicate hash and LT
        (lambda rows: rows[2].__setitem__("prev_trans_hash", rows[3]["hash"]), "continuity_gap"),
        (lambda rows: rows.pop(0), "continuity_gap"),                                     # zero predecessor missing
        (lambda rows: rows[0].__setitem__("prev_trans_lt", "5"), "continuity_gap"),
        (lambda rows: rows[1].__setitem__("finality", "pending"), "non_final_record"),
        (lambda rows: rows[3].__setitem__("emulated", True), "non_final_record"),
        (lambda rows: rows[2].__setitem__("hash", "not-base64"), "malformed_identity"),
    ])
    def test_inconsistent_history_is_refused(self, change, code):
        with pytest.raises(CaptureRefused) as refused:
            plan(mutated(change))
        assert refused.value.reason_code == code

    def test_duplicate_lt_with_different_hash_refused(self):
        def change(rows):
            twin = dict(rows[2])
            twin["hash"] = rows[0]["hash"]
            rows.insert(2, twin)
        with pytest.raises(CaptureRefused):
            plan(mutated(change))

    def test_capture_from_rows_requires_zero_predecessor(self):
        with pytest.raises(CaptureRefused) as refused:
            boundary.capture_from_rows(RECEIVER, genuine_rows()[1:], provider="p", endpoint="mock:p",
                                       captured_at="2026-11-25T16:00:00Z")
        assert refused.value.reason_code == "zero_predecessor_missing"

    def test_bounds_refuse_instead_of_truncating(self, monkeypatch):
        with pytest.raises(CaptureRefused) as pages:
            plan(page_size=1, max_pages=3)
        assert pages.value.reason_code == "page_bound"
        assert plan(page_size=1, max_pages=4).disclosure["row_count"] == 4  # exactly enough pages
        ticks = iter(range(0, 1000, 50))
        with pytest.raises(CaptureRefused) as slow:
            plan(page_size=1, max_seconds=60, monotonic=lambda: next(ticks))
        assert slow.value.reason_code == "time_bound"
        monkeypatch.setattr(boundary, "MAX_ROWS", 3)
        with pytest.raises(CaptureRefused) as rows:
            plan(page_size=2)
        assert rows.value.reason_code == "row_bound"
        monkeypatch.undo()
        monkeypatch.setattr(history, "MAX_ROW_BYTES", 2500)
        with pytest.raises(CaptureRefused) as size:
            plan()
        assert size.value.reason_code == "evidence_row_too_large"
        monkeypatch.undo()
        monkeypatch.setattr(history, "MAX_BATCH_BYTES", 9000)
        with pytest.raises(CaptureRefused) as aggregate:
            plan()
        assert aggregate.value.reason_code == "evidence_batch_too_large"
        params = set(inspect.signature(boundary.capture_boundary).parameters)
        assert params == {"client", "receiver", "clock", "page_size", "max_pages", "max_seconds", "monotonic"}

    def test_capture_reuses_existing_bounds(self):
        from app.runtime_supervision import POLL_DEADLINE
        assert boundary.MAX_ROWS == journal.MAX_WINDOW_ROWS
        assert boundary.DEFAULT_MAX_SECONDS == POLL_DEADLINE
        defaults = inspect.signature(Watcher).parameters
        assert (boundary.DEFAULT_PAGE_SIZE, boundary.DEFAULT_MAX_PAGES) == \
            (defaults["page_size"].default, defaults["max_pages"].default)

    def test_head_movement_between_plan_and_commit_refused(self, tmp_path):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation
        client = FixtureClient()
        client.append(synthetic_payment_after(client.rows[-1], lt=int(HEAD_LT) + 1, amount_nano=1, comment=None,
                                              now=CHAIN_NOW))
        with pytest.raises(CaptureRefused) as refused:
            provision.provision_testnet_database(config, client, confirm, clock=clock)
        assert refused.value.reason_code == "plan_mismatch"
        assert_no_leftovers(tmp_path)

    def test_evidence_change_with_same_head_refused(self, tmp_path):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation

        def change(rows):
            rows[1]["description"]["storage_ph"]["storage_fees_collected"] = "2"
        with pytest.raises(CaptureRefused) as refused:
            provision.provision_testnet_database(config, mutated(change), confirm, clock=clock)
        assert refused.value.reason_code == "plan_mismatch"
        assert_no_leftovers(tmp_path)

    def test_head_movement_during_capture_refused(self):
        client = FixtureClient()

        def move(c, index):
            if index == 1:  # the independent head re-read sees a newer head
                c.append(synthetic_payment_after(c.rows[-1], lt=int(HEAD_LT) + 1, amount_nano=1, comment=None,
                                                 now=CHAIN_NOW))
        client.on_fetch = move
        with pytest.raises(CaptureRefused) as refused:
            plan(client)
        assert refused.value.reason_code == "head_moved"

    def test_head_movement_before_publish_refused(self, tmp_path):
        config = live_config_for(tmp_path)
        confirm = plan().confirmation
        client = FixtureClient()

        def hook(step):
            if step == "reopen_verify":
                client.append(synthetic_payment_after(client.rows[-1], lt=int(HEAD_LT) + 1, amount_nano=1,
                                                      comment=None, now=CHAIN_NOW))
        with pytest.raises(CaptureRefused) as refused:
            provision.provision_testnet_database(config, client, confirm, clock=clock, fault=hook)
        assert refused.value.reason_code == "head_moved"
        assert_no_leftovers(tmp_path)

    @pytest.mark.parametrize("confirm", [
        f"{HEAD_LT}:{'f' * 64}", f"112006266000002:{GENUINE_PLAN_DIGEST}", f"empty:{GENUINE_PLAN_DIGEST}",
        GENUINE_PLAN_DIGEST, f"{HEAD_LT}:{GENUINE_PLAN_DIGEST.upper()}", f"0{HEAD_LT}:{GENUINE_PLAN_DIGEST}", "",
    ])
    def test_acknowledgement_mismatch_refused(self, tmp_path, confirm):
        config = live_config_for(tmp_path)
        with pytest.raises(CaptureRefused):
            provision.provision_testnet_database(config, FixtureClient(), confirm, clock=clock)
        assert_no_leftovers(tmp_path)

    def test_engine_refuses_inconsistent_or_unacknowledged_capture(self, tmp_path):
        capture = plan()
        with OrderEngine(tmp_path / "e.db") as engine:
            with pytest.raises(DomainError, match="plan_mismatch"):
                engine.provision_boundary("x", capture, "0" * 64)
            from dataclasses import replace
            forged = replace(capture, disclosure={**capture.disclosure, "positive_credit_nano": "0"})
            with pytest.raises(DomainError, match="capture_inconsistent"):
                engine.provision_boundary("x", forged, capture.plan_digest)
            bad_row = replace(capture.rows[0], raw_sha256="0" * 64)
            with pytest.raises(DomainError):
                engine.provision_boundary("x", replace(capture, rows=(bad_row,) + capture.rows[1:]),
                                          capture.plan_digest)
            with pytest.raises(DomainError):
                engine.provision_boundary("x", Checkpoint(HEAD_HASH, HEAD_LT), capture.plan_digest)
            assert engine_raw(engine, "SELECT count(*) FROM sellers") == [(0,)]

    def test_empty_account_boundary(self, tmp_path):
        config = live_config_for(tmp_path)
        capture = plan(FixtureClient([]))
        assert capture.kind == "empty_account" and capture.head is None
        assert capture.confirmation == f"empty:{capture.plan_digest}"
        assert capture.disclosure["row_count"] == 0 and capture.disclosure["positive_credit_nano"] == "0"
        summary = provision.provision_testnet_database(config, FixtureClient([]), capture.confirmation, clock=clock)
        assert summary["kind"] == "empty_account" and summary["head_tx_lt"] is None
        with OrderEngine(config.database_path) as engine:
            assert engine.get_checkpoint(1) == Checkpoint(None, None)
            assert engine_raw(engine, "SELECT head_tx_hash, head_tx_lt, row_count, plan_digest IS NOT NULL "
                                      "FROM provisioning_boundary") == [(None, None, 0, 1)]

    def test_wrong_mode_or_receiver_refused(self, tmp_path):
        mock = AppConfig(mode="mock", database_path=str(tmp_path / "m.db"))
        with pytest.raises(ValueError, match="testnet-demo"):
            provision.provision_testnet_database(mock, FixtureClient(), plan().confirmation, clock=clock)
        other = live_config_for(tmp_path, receiver="0:" + "4" * 64)
        with pytest.raises(CaptureRefused):
            provision.provision_testnet_database(other, FixtureClient(), plan().confirmation, clock=clock)
        with OrderEngine(other.database_path) as engine:  # capture for another receiver
            with pytest.raises(ValueError, match="different receiver"):
                provision.provision_testnet(engine, other, plan())
        assert not Path(other.database_path + "-wal").exists()


# ---------------------------------------------------------------------------
# 7. Migration v1/v2 -> v3 and startup verification
# ---------------------------------------------------------------------------

M6B_SOURCE_VERSION = "till-backend m6b audited-history journal v2"


def create_v2(target, populate):
    """A schema-version-2 database exactly as the M6B release created it (no v3 layer)."""
    conn = sqlite3.connect(target, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("BEGIN IMMEDIATE")
    for statement in db._statements(db.SCHEMA_PATH.read_text()):
        conn.execute(statement)
    with patch.object(db, "SOURCE_VERSION", M6B_SOURCE_VERSION):
        db._apply_journal(conn, 0)
    conn.execute("PRAGMA user_version = 2")
    conn.execute("COMMIT")
    ts = "2026-11-25T16:00:00Z"
    wallet = SYNTHETIC_RECEIVER
    if populate != "empty":
        conn.execute("INSERT INTO sellers VALUES (1, 'Sam''s Coffee (SIMULATION)', 'testnet', ?, ?)", (wallet, ts))
        conn.execute("INSERT INTO customers VALUES (1001, 'alex', 1001, ?)", (ts,))
        conn.execute("INSERT INTO seller_customers VALUES (1, 1001, ?)", (ts,))
    if populate == "mock":
        conn.execute("INSERT INTO watcher_checkpoints VALUES (1, NULL, NULL, ?)", (ts,))
    if populate == "payments":
        conn.execute("INSERT INTO watcher_checkpoints VALUES (1, 'legacyhead', '43', ?)", (ts,))
        conn.execute("INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, amount_nano, "
                     "status, created_at, expires_at, telegram_sync_pending) VALUES ('TILL-AAAAAAAAAAAA', 'a', 1, "
                     "1001, 'alex', 10, 'pending', ?, '2026-11-25T16:10:00Z', 1)", (ts,))
        conn.execute("BEGIN")
        conn.execute("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                     "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                     "('testnet', 1, ?, 'legacyhash1', '41', ?, ?, 4, 'TILL-AAAAAAAAAAAA', 'TILL-AAAAAAAAAAAA', "
                     "'TILL-AAAAAAAAAAAA', 'allocated')", (wallet, ts, ts))
        conn.execute("UPDATE orders SET status = 'underpaid' WHERE code = 'TILL-AAAAAAAAAAAA'")
        conn.execute("COMMIT")
    conn.close()


def user_version(target):
    return raw(target, "PRAGMA user_version")[0][0]


def m6b_binary_open(target):
    """The unchanged M6B (v2) acceptance rule: an older binary."""
    version = user_version(target)
    if version not in (0, 1, 2):
        raise db.SchemaError(f"unsupported schema version {version}")


#: Every v1/v2 table whose rows the migration must leave untouched. Two v2 tables are
#: append-only by design: till_schema_meta gains the v3 provenance rows (original rows
#: preserved, asserted separately) and history_profile_approvals records the released
#: profile when an engine first opens the file.
V2_TABLES = sorted(db._V2_TABLES - {"till_schema_meta", "history_profile_approvals"})


def v2_dump(target):
    dump = table_dump(target)
    return {t: dump[t] for t in V2_TABLES}


class TestMigration:
    @pytest.mark.parametrize("populate", ["empty", "mock", "payments"])
    def test_v2_migrates_atomically_without_fabricated_boundary(self, tmp_path, populate):
        target = tmp_path / f"{populate}.db"
        create_v2(target, populate)
        before = v2_dump(target)
        with pytest.raises(db.SchemaError, match="migrate --backup-verified"):
            OrderEngine(target)  # never implicit
        assert user_version(target) == 2 and v2_dump(target) == before
        with OrderEngine(target, migrate_legacy=True) as engine:
            assert user_version(target) == db.SCHEMA_VERSION == 5  # docs/43: migrations target v5
            assert v2_dump(target) == before  # payments, orders, receiver, checkpoint, journal unchanged
            meta = engine_raw(engine, "SELECT key, value FROM till_schema_meta ORDER BY rowid")
            assert meta[:4] == list(db.JOURNAL_SCHEMA_META.items())
            assert dict(meta) == db.SCHEMA_META
            assert engine_raw(engine, "SELECT count(*) FROM provisioning_boundary") == [(0,)]
            assert engine_raw(engine, "SELECT count(*) FROM pre_boundary_evidence") == [(0,)]
            [(origin, frm, unattested)] = engine_raw(engine, "SELECT origin, from_schema_version, unattested_count "
                                                             "FROM boundary_schema_origin")
            assert (origin, frm) == ("migrated_v2", 2)
            assert engine_raw(engine, "SELECT to_schema_version FROM legacy_audit_boundary") == [(2,)]
            if populate == "empty":
                assert unattested == 0
            else:
                assert unattested == 1
                summary = engine.boundary_summary(1)
                assert summary["kind"] == "legacy_unattested_boundary"
                [(cp_hash, cp_lt, frm2)] = engine_raw(engine, "SELECT checkpoint_tx_hash, checkpoint_tx_lt, "
                                                              "from_schema_version FROM legacy_unattested_boundary")
                expected = (None, None) if populate == "mock" else ("legacyhead", "43")
                assert (cp_hash, cp_lt, frm2) == expected + (2,)
            if populate == "mock":
                provision.provision_mock(engine)  # mock UX unchanged after migration (idempotent)
                provision.require_mock_seller(engine)
            if populate == "payments":
                assert engine.get_order("TILL-AAAAAAAAAAAA")["received_nano"] == "4"
                with pytest.raises(DomainError):
                    engine.process_batch(1, [], Checkpoint("next", "44"))
        with pytest.raises(db.SchemaError):
            m6b_binary_open(target)  # older binaries refuse v3
        OrderEngine(target).close()  # verified v3 reopen needs no flag

    @pytest.mark.parametrize("fail_at", ["ddl", "unattested", "origin"])
    def test_interrupted_v2_migration_leaves_valid_v2(self, tmp_path, monkeypatch, fail_at):
        target = tmp_path / "interrupt.db"
        create_v2(target, "payments")
        before = table_dump(target)
        if fail_at == "ddl":
            original = db._statements

            def partial(script):
                statements = original(script)
                if "provisioning_boundary" in script:
                    return statements[:4] + ["SELECT RAISE_FAILURE()"]
                return statements
            monkeypatch.setattr(db, "_statements", partial)
            expected = sqlite3.OperationalError
        elif fail_at == "unattested":
            monkeypatch.setattr(db, "_record_unattested", lambda *a: (_ for _ in ()).throw(RuntimeError("x")))
            expected = RuntimeError
        else:
            monkeypatch.setattr(boundary, "origin_digest", lambda record: (_ for _ in ()).throw(RuntimeError("x")))
            expected = RuntimeError
        with pytest.raises(expected):
            OrderEngine(target, migrate_legacy=True)
        monkeypatch.undo()
        assert user_version(target) == 2 and table_dump(target) == before
        OrderEngine(target, migrate_legacy=True).close()
        assert user_version(target) == db.SCHEMA_VERSION == 5

    def test_hard_crash_mid_v2_migration_then_reopen(self, tmp_path):
        target = tmp_path / "crash.db"
        create_v2(target, "payments")
        before = table_dump(target)
        script = f"""
import os, sys
sys.path.insert(0, {str(BACKEND)!r})
from app import db
db._record_unattested = lambda *a: os._exit(23)
db.connect({str(target)!r}, migrate_legacy=True)
"""
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=60)
        assert proc.returncode == 23, proc.stderr.decode()[-2000:]
        assert user_version(target) == 2 and table_dump(target) == before
        OrderEngine(target, migrate_legacy=True).close()
        assert user_version(target) == db.SCHEMA_VERSION == 5

    def test_cli_migrate_reports_unattested_disclosure(self, tmp_path):
        target = tmp_path / "cli.db"
        create_v2(target, "mock")
        env = {k: v for k, v in os.environ.items() if k != "DATABASE_PATH"}
        done = subprocess.run([sys.executable, "-m", "app.cli", "migrate", "--backup-verified", "--database",
                               str(target)], cwd=BACKEND, capture_output=True, timeout=60, env=env)
        assert done.returncode == 0, done.stderr.decode()[-2000:]
        assert b"Schema v5 ready" in done.stdout and b"legacy_unattested_boundary" in done.stdout
        assert b"no provisioning boundary was fabricated" in done.stdout
        assert user_version(target) == db.SCHEMA_VERSION == 5

    @staticmethod
    def _tamper(path, table, sql):
        conn = sqlite3.connect(path, isolation_level=None)
        triggers = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' AND tbl_name = ?",
                                (table,)).fetchall()
        for name, _ in triggers:
            conn.execute(f"DROP TRIGGER {name}")
        conn.execute(sql)
        for _, text in triggers:
            conn.execute(text)  # restore the exact objects: only the data is now inconsistent
        conn.close()

    @pytest.mark.parametrize("damage", [
        ("pre_boundary_evidence", "UPDATE pre_boundary_evidence SET raw_json = replace(raw_json, '2000000000', "
                                  "'2000000001') WHERE position = 0"),
        ("pre_boundary_evidence", "DELETE FROM pre_boundary_evidence WHERE position = 3"),
        ("provisioning_boundary", "UPDATE provisioning_boundary SET positive_credit_nano = '0'"),
        ("provisioning_boundary", "UPDATE provisioning_boundary SET plan_digest = '" + "0" * 64 + "'"),
        ("provisioning_boundary", "DELETE FROM provisioning_boundary"),
        ("boundary_schema_origin", "DELETE FROM boundary_schema_origin"),
        ("watcher_checkpoints", "UPDATE watcher_checkpoints SET tx_lt = '112006266000002'"),
        ("till_schema_meta", "UPDATE till_schema_meta SET value = 'x' WHERE key = 'boundary'"),
    ])
    def test_startup_refuses_missing_or_mismatched_boundary_metadata(self, tmp_path, damage):
        config, _ = provision_genuine(tmp_path)
        table, sql = damage
        self._tamper(config.database_path, table, sql)
        with pytest.raises(db.SchemaError):
            OrderEngine(config.database_path)

    @pytest.mark.parametrize("damage", ["drop_v3_trigger", "future_version", "v3_without_layer"])
    def test_startup_refuses_incompatible_v3_schema(self, tmp_path, damage):
        target = tmp_path / "v3.db"
        OrderEngine(target).close()
        conn = sqlite3.connect(target, isolation_level=None)
        if damage == "drop_v3_trigger":
            conn.execute("DROP TRIGGER checkpoints_insert_requires_boundary")
        elif damage == "future_version":
            conn.execute("PRAGMA user_version = 6")  # docs/43: 5 is current
        else:
            conn.execute("DROP TABLE pre_boundary_evidence")
        conn.close()
        with pytest.raises(db.SchemaError):
            OrderEngine(target)


# ---------------------------------------------------------------------------
# 8. Mock provisioning unchanged for the user; authenticated diagnostics only
# ---------------------------------------------------------------------------

class TestMockAndDiagnostics:
    def test_cli_mock_provision_records_simulation_empty(self, tmp_path):
        target = tmp_path / "mock.db"
        env = {k: v for k, v in os.environ.items() if k != "DATABASE_PATH"}
        for _ in range(2):  # rerun is idempotent, as before
            done = subprocess.run([sys.executable, "-m", "app.cli", "provision", "--database", str(target)],
                                  cwd=BACKEND, capture_output=True, timeout=60, env=env)
            assert done.returncode == 0, done.stderr.decode()[-2000:]
            assert b"SIMULATION only" in done.stdout and b"One-use pairing code" in done.stdout
        with OrderEngine(target) as engine:
            summary = engine.boundary_summary(1)
            assert summary["kind"] == "simulation_empty" and summary["head_tx_lt"] is None
            assert summary["pre_boundary_rows"] == 0 and summary["plan_digest"] is None
            assert engine.get_checkpoint(1) == Checkpoint(None, None)
            assert engine_raw(engine, "SELECT count(*) FROM provisioning_boundary") == [(1,)]

    def test_readiness_exposes_boundary_summary_only_when_authenticated(self, tmp_path, caplog):
        from app.main import create_app
        from app.telegram import MockTelegramTransport, TelegramHTTPTransport
        from app.watcher import ToncenterClient
        client_chain = FixtureClient()
        config, summary = provision_genuine(tmp_path, client=client_chain)
        clock_ = ManualClock(START)
        telegram = MockTelegramTransport()
        hook = "fixture-webhook-secret-not-a-live-value-1234"
        with patch.object(ToncenterClient, "fetch_page", side_effect=client_chain.fetch_page), \
                patch.object(ToncenterClient, "fetch_account_state", side_effect=client_chain.fetch_account_state), \
                patch.object(ToncenterClient, "fetch_page_ascending", side_effect=client_chain.fetch_page_ascending), \
                patch.object(ToncenterClient, "watcher_min_interval", 0.0), \
                patch.object(TelegramHTTPTransport, "send_message", side_effect=telegram.send_message), \
                patch.object(TelegramHTTPTransport, "edit_message", side_effect=telegram.edit_message):
            app = create_app(config=config, clock=clock_, chain_client=ToncenterClient(),
                             telegram_transport=TelegramHTTPTransport("fixture-not-a-real-token"),
                             webhook_secret=hook, live_services_authorized=True)
            with TestClient(app) as client:
                rt = app.state.runtime
                assert client.portal.call(rt.poll) is True  # first post-boundary poll: healthy, nothing new
                assert rt.engine.list_payments(1) == []
                assert client.get("/seller/readiness").status_code == 401
                public = json.dumps(client.get("/health").json())
                assert "boundary" not in public and HEAD_LT not in public
                token = client.post("/pair", json={"pairing_code": Auth(rt.engine).issue_pairing_code()}) \
                    .json()["session_token"]
                ready = client.get("/seller/readiness", headers={"Authorization": "Bearer " + token}).json()
                assert ready["provisioning_boundary"] == summary
                text = json.dumps(ready)
                assert not any(marker in text for marker in FIXTURE_TEXT_MARKERS)
        logged = " ".join(r.getMessage() for r in caplog.records)
        assert not any(marker in logged for marker in FIXTURE_TEXT_MARKERS)

    def test_mock_runtime_readiness_reports_simulation_empty(self, tmp_path):
        from app.main import create_app
        target = tmp_path / "mock.db"
        with OrderEngine(target) as engine:
            provision.provision_mock(engine)
        app = create_app(database_path=str(target), mode="mock")
        with TestClient(app) as client:
            rt = app.state.runtime
            token = client.post("/pair", json={"pairing_code": Auth(rt.engine).issue_pairing_code()}) \
                .json()["session_token"]
            ready = client.get("/seller/readiness", headers={"Authorization": "Bearer " + token}).json()
            assert ready["provisioning_boundary"]["kind"] == "simulation_empty"
