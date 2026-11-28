"""docs/43: audited allocation of an existing late payment (schema v5).

Evidence distinction:

* DURABLE v3 FIXTURE (``fixtures/m43_late_allocation/stage2_v3.sql``): produced OFFLINE by the
  deployed d196617 code from GENUINE provider rows (the four M6D pre-boundary rows and the
  genuine R2 payment row ``VL9Y50Cj…``), reproducing the operator's Stage 2 report: the old
  watcher first recorded the receipt as ``late`` at 2026-11-25T22:15:38Z. Not an operator
  database. Its provisioning time, customer and Telegram identities are synthetic.
* SYNTHETIC: every later transaction (``boundary_support.synthetic_payment_after``), all
  approval documents, operators, reasons, approval times and deadlines here. They are test
  values only; the live case approval and deadline are decided separately and are never
  encoded in code or tests.

No network, credentials, real database or deployment is touched; every database is a
temporary file.
"""
from __future__ import annotations

import asyncio
import contextlib
import hashlib
import io
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
from datetime import datetime, timezone
from unittest.mock import patch

import pytest

from app import allocation_correction as ac, cli, correction_cli, db, history, journal
from app.contracts import Checkpoint
from app.main import public_order
from app.orders import ManualClock, OrderEngine
from app.payment_page import render_payment_page
from app.telegram import BotAdapter, MockTelegramTransport
from app.watcher import ToncenterClient
from boundary_support import HEAD_HASH, HEAD_LT, synthetic_payment_after

BACKEND = Path(__file__).resolve().parents[1]
FIX = Path(__file__).resolve().parent / "fixtures" / "m43_late_allocation"
R2_FIX = Path(__file__).resolve().parent / "fixtures" / "m6d_r2_toncenter"

ORDER = "TILL-T6VY9DN42UHQ"
AMOUNT = 500_000_000
RECEIVER = "0:7d05a97cbc8662cf1c6aaa807515994794562e39d070c34547a53a8c4f9e18f1"
NEW_LT = "112136878000001"
NEW_HASH = "54bf58e740a3a1aca0a464f7995fbaa4f8095884195be003dfb7a0f6172b3e7d"
CREATED, EXPIRES = "2026-11-25T20:03:10Z", "2026-11-25T20:13:10Z"
CHAIN, OBSERVED = "2026-11-25T20:04:16Z", "2026-11-25T22:15:38Z"
REPORTED_LIVE_BOUNDARY = "6c331a8f1965d1d0675663302ed84b49f211cbfd89f07799fea5c0cb03b85930"
FIXTURE_BOUNDARY = "4729c1e6739de1acffae020a9b81e75cfff3ef206413b051c2b7886301e76a2c"
# SYNTHETIC test approval window (NOT the live case approval or deadline).
APPROVED, DEADLINE = "2026-11-26T09:00:00Z", "2026-11-27T09:00:00Z"
APPLY = datetime(2026, 11, 26, 10, 0, 0, tzinfo=timezone.utc)
OPERATOR = "owner:synthetic-test"
REASON = "Synthetic test approval for an offline regression of docs/43"


def ts(text: str) -> datetime:
    return db.parse_ts(text)


# ---------------------------------------------------------------------------
# Fixture helpers
# ---------------------------------------------------------------------------

def fixture_sql() -> str:
    return (FIX / "stage2_v3.sql").read_text(encoding="utf-8")


def mutated(line_prefix: str, old: str, new: str, sql: str | None = None) -> str:
    """Replace ``old`` exactly once inside the single dump line starting with ``line_prefix``."""
    lines = (sql or fixture_sql()).split("\n")
    hits = [i for i, line in enumerate(lines) if line.startswith(line_prefix)]
    assert len(hits) == 1, line_prefix
    assert lines[hits[0]].count(old) == 1, old
    lines[hits[0]] = lines[hits[0]].replace(old, new)
    return "\n".join(lines)


def with_lines(after_prefix: str, *extra: str, sql: str | None = None) -> str:
    lines = (sql or fixture_sql()).split("\n")
    index = next(i for i, line in enumerate(lines) if line.startswith(after_prefix))
    return "\n".join(lines[:index + 1] + list(extra) + lines[index + 1:])


def without_line(prefix: str, sql: str | None = None) -> str:
    lines = (sql or fixture_sql()).split("\n")
    kept = [line for line in lines if not line.startswith(prefix)]
    assert len(kept) == len(lines) - 1
    return "\n".join(kept)


def load_v3(path: Path, sql: str | None = None) -> Path:
    conn = sqlite3.connect(path)
    conn.executescript(sql if sql is not None else fixture_sql())
    conn.execute("PRAGMA user_version = 3")
    conn.close()
    return path


def quiet_migrate(path: Path) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        cli.migrate(str(path), True)
    return out.getvalue()


def migrated(tmp_path: Path, sql: str | None = None, name: str = "live.db") -> Path:
    path = load_v3(tmp_path / name, sql)
    quiet_migrate(path)
    return path


def ro(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    return conn


def plan_of(path: Path, payment_id: int = 1) -> dict:
    conn = ro(path)
    try:
        return ac.build_plan(conn, payment_id)
    finally:
        conn.close()


def refusal(path: Path, payment_id: int = 1) -> str:
    with pytest.raises(ac.CorrectionRefused) as info:
        plan_of(path, payment_id)
    return info.value.reason_code


def approve(plan: dict, *, approved: str = APPROVED, deadline: str = DEADLINE, reason: str = REASON,
            operator: str = OPERATOR) -> dict:
    return ac.approval_record(plan, operator=operator, reason=reason, approved_at=approved, deadline_at=deadline)


def engine_at(path: Path, when: datetime) -> OrderEngine:
    return OrderEngine(path, clock=ManualClock(when))


def apply(engine: OrderEngine, record: dict, *, plan_digest: str | None = None,
          approval_digest: str | None = None) -> dict:
    return engine.apply_allocation_correction(
        record, plan_digest=record["plan_digest"] if plan_digest is None else plan_digest,
        approval_digest=ac.approval_digest(record) if approval_digest is None else approval_digest)


def content(path: Path) -> dict:
    """Every row of every table (and the schema version): byte-level 'nothing was written'."""
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                             "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        state = {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}
        state["user_version"] = conn.execute("PRAGMA user_version").fetchone()[0]
        return state
    finally:
        conn.close()


def rows(path: Path, sql: str, params=()) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


def genuine_payment_row() -> dict:
    return history.strict_json_loads((R2_FIX / "seller_asc_after_checkpoint.json").read_bytes())["transactions"][0]


def advance_watcher(engine: OrderEngine, *, lt_offset: int = 1000, comment: str | None = ORDER,
                    amount: int = AMOUNT, previous: dict | None = None) -> dict:
    """Commit one SYNTHETIC post-checkpoint record through the verified history path."""
    base = previous or genuine_payment_row()
    row = synthetic_payment_after(base, lt=int(base["lt"]) + lt_offset, amount_nano=amount, comment=comment,
                                  now=1795640000 + lt_offset)
    checkpoint = engine.get_checkpoint(1)
    window = history.HistoryWindow(
        seller_id=1, expected=checkpoint, head=Checkpoint(*history.row_identity(row)), rows=(row,),
        source=history.HistorySource(provider=ToncenterClient.history_provider,
                                     endpoint=ToncenterClient.history_endpoint, simulated=False,
                                     fetched_at=db.format_ts(engine.now())),
        anchor=base)
    result = engine.commit_verified_history_batch(window)
    assert result["status"] == "committed"
    result["row"] = row
    return result


def seeded_transport() -> MockTelegramTransport:
    """The customer's existing EXPIRED message (id 1000 in chat 1001), as delivered by d196617."""
    transport = MockTelegramTransport()
    transport.messages[1000] = {"message_id": 1000, "chat": {"id": 1001}, "date": 0,
                                "text": "EXPIRED · 0.5 GRAM order", "reply_markup": None, "edits": 1, "mock": True}
    transport._next_id = 2000
    return transport


def sync(bot: BotAdapter, engine: OrderEngine) -> None:
    asyncio.run(bot.sync_pending(engine))


@pytest.fixture
def live(tmp_path):
    """A migrated v5 copy of the Stage 2 fixture plus its read-only plan and a synthetic approval."""
    path = migrated(tmp_path)
    plan = plan_of(path)
    return path, plan, approve(plan)


# ---------------------------------------------------------------------------
# The durable fixture reproduces the Stage 2 report
# ---------------------------------------------------------------------------

class TestStage2Fixture:
    def test_sha256sums_pin_the_fixture_and_its_generator(self):
        listed = dict(reversed(line.split("  ", 1)) for line in
                      (FIX / "SHA256SUMS").read_text(encoding="ascii").splitlines())
        assert set(listed) == {"stage2_v3.sql", "generate_stage2_v3.py"}
        for name, digest in listed.items():
            assert hashlib.sha256((FIX / name).read_bytes()).hexdigest() == digest, name

    def test_reported_facts(self, tmp_path):
        path = load_v3(tmp_path / "v3.db")
        conn = sqlite3.connect(path)
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        conn.execute("PRAGMA foreign_keys = ON")
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
        conn.close()
        assert rows(path, "SELECT status, created_at, expires_at, paid_at, cancelled_at, amount_nano FROM orders") \
            == [("expired", CREATED, EXPIRES, None, None, AMOUNT)]
        assert rows(path, "SELECT id, amount_nano, classification, order_code, referenced_code, chain_time, "
                          "observed_at, tx_hash, tx_lt FROM payments") \
            == [(1, AMOUNT, "late", None, ORDER, CHAIN, OBSERVED, NEW_HASH, NEW_LT)]
        assert (ts(OBSERVED) - ts(EXPIRES)).total_seconds() == 2 * 3600 + 2 * 60 + 28
        assert rows(path, "SELECT tx_lt, tx_hash FROM watcher_checkpoints") == [(NEW_LT, NEW_HASH)]
        assert rows(path, "SELECT count(*), simulated, provider FROM history_evidence") \
            == [(1, 0, "toncenter-testnet-v3")]
        # The real-shaped receipt is the GENUINE R2 provider row, re-encoded canonically.
        [(raw,)] = rows(path, "SELECT raw_json FROM history_evidence")
        assert raw == history.canonical_text(genuine_payment_row())
        assert rows(path, "SELECT kind, head_tx_lt, head_tx_hash, boundary_digest FROM provisioning_boundary") \
            == [("captured_head", HEAD_LT, HEAD_HASH, FIXTURE_BOUNDARY)]
        assert FIXTURE_BOUNDARY != REPORTED_LIVE_BOUNDARY  # synthetic provisioning time (README)
        assert rows(path, "SELECT telegram_message_id, telegram_sync_pending FROM orders") == [(1000, 0)]

    def test_current_release_refuses_the_v3_file_without_offline_migration(self, tmp_path):
        path = load_v3(tmp_path / "v3.db")
        before = content(path)
        with pytest.raises(db.SchemaError, match="offline audited migration to v7"):
            OrderEngine(path)
        assert content(path) == before


# ---------------------------------------------------------------------------
# Migration: v3 -> v4 -> v5 and v4 -> v5, settles nothing, atomic
# ---------------------------------------------------------------------------

def make_v4(path: Path) -> Path:
    """The R2 (50618ca) v3 -> v4 migration applied to the Stage 2 fixture (unchanged v4 layer)."""
    load_v3(path)
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("BEGIN IMMEDIATE")
    db._verify_v3(conn)
    with patch.object(db, "SOURCE_VERSION", "till-backend m6d-r2 history-head-verification v4"):
        db._apply_reconciliation_layer(conn, 3)
    conn.execute("PRAGMA user_version = 4")
    conn.execute("COMMIT")
    conn.close()
    return path


class TestMigration:
    def test_v3_migrates_through_v4_to_v5_and_preserves_every_row(self, tmp_path):
        path = load_v3(tmp_path / "v3.db")
        before = content(path)
        plan_v3 = plan_of(path)  # read-only planning also works on the stopped v3 backup copy
        out = quiet_migrate(path)
        assert out.startswith("Schema v7 ready") and "reconciliation layer migrated_v3" in out \
            and "correction layer migrated_v3" in out
        assert "Now: 1 payment(s), 1 order(s) and 1 checkpoint(s)" in out and "0 allocation correction(s)" in out
        after = content(path)
        assert after["user_version"] == 7
        for table, data in before.items():
            if table == "till_schema_meta":
                assert set(data) < set(after[table])
            elif table != "user_version":
                assert after[table] == data, table  # nothing settled or rewritten
        assert after["allocation_corrections"] == [] and after["allocation_correction_approvals"] == []
        assert after["delayed_confirmations"] == []
        assert rows(path, "SELECT origin, from_schema_version, to_schema_version FROM reconciliation_schema_origin") \
            == [("migrated_v3", 3, 4)]
        assert rows(path, "SELECT origin, from_schema_version, to_schema_version, rule_version "
                          "FROM allocation_correction_schema_origin") \
            == [("migrated_v3", 3, 5, "till-late-allocation-correction.v1")]
        assert ac.plan_digest(plan_of(path)) == ac.plan_digest(plan_v3)  # migration settles nothing
        with OrderEngine(path, clock=ManualClock(APPLY)) as engine:
            assert engine.get_order(ORDER)["status"] == "expired"
            assert engine.list_payments(1)[0]["allocation_correction_id"] is None

    def test_v4_migrates_to_v5_preserving_the_r2_layer(self, tmp_path):
        path = make_v4(tmp_path / "v4.db")
        before = content(path)
        with pytest.raises(db.SchemaError, match="schema version 4 database requires the offline audited migration"):
            OrderEngine(path)
        assert content(path) == before
        plan_v4 = plan_of(path)
        out = quiet_migrate(path)
        assert "reconciliation layer migrated_v3" in out and "correction layer migrated_v4" in out
        after = content(path)
        for table, data in before.items():
            if table not in ("till_schema_meta", "user_version"):
                assert after[table] == data, table
        assert rows(path, "SELECT origin, from_schema_version FROM allocation_correction_schema_origin") \
            == [("migrated_v4", 4)]
        assert ac.plan_digest(plan_of(path)) == ac.plan_digest(plan_v4)

    @pytest.mark.parametrize("source", ["v3", "v4"])
    def test_interrupted_migration_leaves_the_previous_schema(self, tmp_path, source):
        path = load_v3(tmp_path / "db") if source == "v3" else make_v4(tmp_path / "db")
        before = content(path)
        original = db._apply_correction_layer

        def interrupted(conn, version):
            original(conn, version)
            raise RuntimeError("simulated crash after the v5 DDL")
        with patch.object(db, "_apply_correction_layer", interrupted), pytest.raises(RuntimeError):
            quiet_migrate(path)
        assert content(path) == before
        quiet_migrate(path)  # the unchanged previous schema migrates cleanly afterwards
        assert content(path)["user_version"] == 7

    def test_hard_crash_mid_migration_then_reopen(self, tmp_path):
        path = load_v3(tmp_path / "v3.db")
        before = content(path)
        script = ("import os, sys\nsys.path.insert(0, sys.argv[2])\nfrom app import cli, db\n"
                  "original = db._apply_correction_layer\n"
                  "def crash(conn, version):\n    original(conn, version)\n    os._exit(9)\n"
                  "db._apply_correction_layer = crash\ncli.migrate(sys.argv[1], True)\n")
        done = subprocess.run([sys.executable, "-c", script, str(path), str(BACKEND)], capture_output=True,
                              timeout=60)
        assert done.returncode == 9
        assert content(path) == before
        quiet_migrate(path)
        assert content(path)["user_version"] == 7

    def test_fresh_database_is_created_as_v5(self, tmp_path):
        with OrderEngine(tmp_path / "fresh.db") as engine, engine.transaction() as conn:
            assert conn.execute("PRAGMA user_version").fetchone()[0] == 7
            assert conn.execute("SELECT origin, from_schema_version FROM allocation_correction_schema_origin"
                                ).fetchone()[:] == ("created_v5", 0)
            assert conn.execute("SELECT origin, to_schema_version FROM reconciliation_schema_origin"
                                ).fetchone()[:] == ("created_v4", 4)
            names = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        assert {"orders_terminal_never_reopen_v5", "orders_paid_requires_ledger_v5", "allocation_corrections_settle",
                "payments_allocation_eligible_v4"} <= names
        assert not {"orders_terminal_never_reopen_v4", "orders_paid_requires_ledger"} & names

    @pytest.mark.parametrize("tamper", ["origin", "restored_v4_guard", "dropped_v5_guard", "future_version"])
    def test_startup_refuses_an_altered_v5_schema(self, tmp_path, tamper):
        path = tmp_path / "v5.db"
        OrderEngine(path).close()
        conn = sqlite3.connect(path, isolation_level=None)
        if tamper == "origin":
            conn.execute("DROP TRIGGER allocation_correction_schema_origin_no_update")
            conn.execute("UPDATE allocation_correction_schema_origin SET migrated_at = '2020-01-01T00:00:00Z'")
            conn.execute(next(s for s in db._statements(db.CORRECTION_SCHEMA_PATH.read_text())
                              if "allocation_correction_schema_origin_no_update" in s))
        elif tamper == "restored_v4_guard":
            conn.execute(next(s for s in db._statements(db.RECONCILIATION_SCHEMA_PATH.read_text())
                              if s.startswith("CREATE TRIGGER orders_terminal_never_reopen_v4")))
        elif tamper == "dropped_v5_guard":
            conn.execute("DROP TRIGGER allocation_corrections_settle")
        else:
            conn.execute("PRAGMA user_version = 8")
        conn.close()
        with pytest.raises(db.SchemaError):
            OrderEngine(path)


# ---------------------------------------------------------------------------
# Read-only plan
# ---------------------------------------------------------------------------

class TestPlan:
    def test_plan_binds_every_fact_and_is_deterministic(self, live):
        path, plan, _ = live
        assert plan["payment"] == {"id": 1, "tx_hash": NEW_HASH, "tx_lt": NEW_LT, "chain_time": CHAIN,
                                   "observed_at": OBSERVED, "amount_nano": str(AMOUNT), "comment": ORDER,
                                   "classification": "late", "order_code": None, "referenced_code": ORDER}
        assert plan["order"]["expected"] == {"status": "expired", "paid_at": None, "cancelled_at": None,
                                             "effective_credit_nano": "0"}
        assert plan["order"]["observation_deadline"] == "2026-11-26T20:13:10Z"
        assert plan["checkpoint"] == {"tx_hash": NEW_HASH, "tx_lt": NEW_LT}
        assert plan["boundary"] == {"kind": "captured_head", "head": [HEAD_HASH, HEAD_LT],
                                    "boundary_digest": FIXTURE_BOUNDARY}
        assert [b[0] for b in plan["journal"]["batches"]] == [1]
        assert plan["provenance"]["evidence"]["simulated"] is False
        assert plan["provenance"]["profile"]["profile_id"] == "native_incoming_payment"
        assert plan["rule_version"] == "till-late-allocation-correction.v1"
        assert "allocate existing late payment 1" in plan["scope"] and ORDER in plan["scope"]
        assert ac.plan_digest(plan_of(path)) == ac.plan_digest(plan)
        assert history.canonical_text(plan) == history.canonical_text(plan_of(path))

    def test_cli_plan_is_read_only_and_writes_no_byte(self, live, tmp_path, capsys):
        path, plan, _ = live
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        out_file = tmp_path / "plan.json"
        correction_cli.main(["plan", "--database", str(path), "--payment-id", "1", "--output", str(out_file)])
        err = capsys.readouterr().err
        assert f"PLAN DIGEST {ac.plan_digest(plan)}" in err
        assert history.strict_json_loads(out_file.read_bytes()) == plan
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest
        conn = correction_cli._read_only(path)
        with pytest.raises(sqlite3.OperationalError):
            conn.execute("INSERT INTO till_schema_meta (key, value) VALUES ('x', 'y')")
        conn.close()
        with pytest.raises(SystemExit, match="overwrite"):
            correction_cli.main(["plan", "--database", str(path), "--payment-id", "1", "--output", str(out_file)])

    def test_cli_plan_reports_ineligibility(self, live):
        path, _, _ = live
        with pytest.raises(SystemExit, match=r"NOT ELIGIBLE: .*payment_not_found"):
            correction_cli.main(["plan", "--database", str(path), "--payment-id", "2"])

    def test_equivalent_evidence_variant_is_allowed_and_bound(self, tmp_path):
        path = migrated(tmp_path)
        with OrderEngine(path, clock=ManualClock(APPLY)) as engine, engine.transaction() as conn:
            source = history.HistorySource(provider="toncenter-testnet-v3.forward-scan",
                                           endpoint=ToncenterClient.history_endpoint, simulated=False,
                                           fetched_at="2026-11-25T23:00:00Z")
            variant = history.build_evidence(genuine_payment_row(), source, RECEIVER)
            journal.store_evidence(conn, 1, RECEIVER, source, variant, "2026-11-25T23:00:00Z")
        plan = plan_of(path)
        assert plan["provenance"]["equivalent_evidence"] == [variant.evidence_digest]

    def test_contradicting_evidence_variant_refuses(self, tmp_path):
        path = migrated(tmp_path)
        row = genuine_payment_row()
        row["in_msg"]["value"] = "600000000"
        with OrderEngine(path, clock=ManualClock(APPLY)) as engine, engine.transaction() as conn:
            source = history.HistorySource(provider="toncenter-testnet-v3.forward-scan",
                                           endpoint=ToncenterClient.history_endpoint, simulated=False,
                                           fetched_at="2026-11-25T23:00:00Z")
            journal.store_evidence(conn, 1, RECEIVER, source, history.build_evidence(row, source, RECEIVER),
                                   "2026-11-25T23:00:00Z")
        assert refusal(path) == "evidence_conflict"


PAYMENT_LINE = 'INSERT INTO "payments"'
ORDER_LINE = 'INSERT INTO "orders"'
EVIDENCE_LINE = 'INSERT INTO "history_evidence"'
COMPETING = ("INSERT INTO \"payments\" VALUES(2,'testnet',1,'" + RECEIVER + "','" + "a" * 64 + "',"
             "'112136879000001','2026-11-25T20:05:00Z','2026-11-25T22:16:00Z',1,'TILL-T6VY9DN42UHQ',{order},"
             "'TILL-T6VY9DN42UHQ','{cls}');")


class TestPlanRefusals:
    """Unknown, contradictory or missing proof blocks the plan (read-only, on v3 copies)."""

    @pytest.mark.parametrize("sql, reason", [
        (lambda: mutated(EVIDENCE_LINE, "transactions',0,'2026-11-25T22:15:38Z'",
                         "transactions',1,'2026-11-25T22:15:38Z'"), "evidence_simulated"),
        (lambda: mutated(EVIDENCE_LINE, '"now":1795637056', '"now":1795637057'),
         "evidence_digest_mismatch"),
        (lambda: mutated('INSERT INTO "history_assessments"', "dc41f5b61461c98aa19f512dbac593612b80eeff86bf9a0bed99"
                         "81234274adf3", "0" * 64), "assessment_mismatch"),
        (lambda: mutated('INSERT INTO "history_batches"', '"simulated":false', '"simulated":true'), "batch_invalid"),
        (lambda: without_line('INSERT INTO "history_dispositions"'), "provenance_missing"),
        (lambda: mutated('INSERT INTO "history_profile_approvals"', "native_incoming_payment',1,",
                         "native_incoming_payment',2,"), "profile_unapproved"),
        (lambda: mutated(ORDER_LINE, "'expired','2026-11-25T20:03:10Z','2026-11-25T20:13:10Z',NULL,NULL",
                         "'cancelled','2026-11-25T20:03:10Z','2026-11-25T20:13:10Z',NULL,'2026-11-25T20:10:00Z'"),
         "order_not_expired"),
        (lambda: mutated(ORDER_LINE, "'expired'", "'pending'"), "order_not_expired"),
        (lambda: mutated(ORDER_LINE, "'alex',500000000,", "'alex',600000000,"), "amount_mismatch"),
        (lambda: mutated(ORDER_LINE, "'alex',500000000,", "'alex',400000000,"), "amount_mismatch"),
        (lambda: mutated(PAYMENT_LINE, "'2026-11-25T22:15:38Z'", "'2026-11-26T20:13:11Z'"), "timing_ineligible"),
        (lambda: mutated(PAYMENT_LINE, "'2026-11-25T20:04:16Z'", "'2026-11-25T20:13:10Z'"), "timing_ineligible"),
        (lambda: mutated(PAYMENT_LINE, "'2026-11-25T20:04:16Z'", "'2026-11-25T20:03:09Z'"), "timing_ineligible"),
        (lambda: mutated(PAYMENT_LINE, "'2026-11-25T22:15:38Z'", "'2026-11-25T20:13:09Z'"), "timing_ineligible"),
        (lambda: mutated(PAYMENT_LINE, "500000000,'TILL-T6VY9DN42UHQ',NULL",
                         "500000000,'TILL-T6VY9DN42UHQ TILL-T6VY9DN42UHQ',NULL"), "parser_mismatch"),
        (lambda: mutated(PAYMENT_LINE, "'late'", "'unknown_code'"), "not_late_receipt"),
        (lambda: with_lines(PAYMENT_LINE, COMPETING.format(order="NULL", cls="late")), "competing_receipt"),
        (lambda: with_lines(PAYMENT_LINE, COMPETING.format(order="'TILL-T6VY9DN42UHQ'", cls="allocated")),
         "order_has_credit"),
    ], ids=["simulated_evidence", "tampered_evidence", "tampered_assessment", "tampered_batch_manifest",
            "missing_disposition", "unreleased_profile", "cancelled_order", "active_order", "amount_above",
            "amount_below", "observed_after_24h", "chain_time_at_expiry", "chain_time_before_creation",
            "observed_before_expiry", "ambiguous_comment", "not_late", "competing_late_receipt",
            "competing_allocated_credit"])
    def test_refusal(self, tmp_path, sql, reason):
        path = load_v3(tmp_path / "v3.db", sql())
        before = content(path)
        assert refusal(path) == reason
        assert content(path) == before

    def test_observation_exactly_at_the_24h_limit_is_eligible(self, tmp_path):
        sql = mutated(PAYMENT_LINE, "'2026-11-25T22:15:38Z'", "'2026-11-26T20:13:10Z'")
        plan = plan_of(load_v3(tmp_path / "v3.db", sql))
        assert plan["payment"]["observed_at"] == "2026-11-26T20:13:10Z"

    def test_unknown_payment_and_bad_ids(self, live):
        path, _, _ = live
        assert refusal(path, 2) == "payment_not_found"
        for bad in (0, -1, True, "1", 1.0):
            with pytest.raises(ac.CorrectionRefused) as info:
                plan_of(path, bad)
            assert info.value.reason_code == "invalid_request"

    def test_pre_boundary_identity_refuses(self, live):
        path, _, _ = live
        with patch.object(journal, "is_pre_boundary", lambda *a: True):
            assert refusal(path) == "pre_boundary"

    def test_broken_journal_chain_refuses(self, tmp_path):
        # A batch whose expected boundary is not the provisioning head: coverage is unproven.
        sql = mutated('INSERT INTO "history_batches"', "'8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489"
                      "eea6','112006266000003','54bf", "'8b28890ddf8f93b057ba4eb2a26f219da889822e2bc3109706370e5cd489"
                      "eea6','112006266000002','54bf")
        assert refusal(load_v3(tmp_path / "v3.db", sql)) in ("batch_invalid", "coverage_unverified")


# ---------------------------------------------------------------------------
# Approved apply
# ---------------------------------------------------------------------------

class TestApply:
    def test_one_correction_settles_the_order_and_changes_nothing_else(self, live):
        path, plan, record = live
        before = content(path)
        with engine_at(path, APPLY) as engine:
            snapshot = engine.snapshot(1)
            assert [p["kind"] for p in snapshot["problems"]] == ["late"]  # observed 02:15 Dubai, 26 Nov
            assert snapshot["today"] == {"count": 0, "total_nano": "0"}
            result = apply(engine, record)
            assert result["status"] == "applied" and result["corrected_at"] == "2026-11-26T10:00:00Z"
            order = engine.get_order(ORDER)
            assert (order["status"], order["paid_at"], order["received_nano"], order["remaining_nano"],
                    order["extra_nano"], order["telegram_sync_pending"], order["telegram_message_id"]) \
                == ("paid", "2026-11-26T10:00:00Z", str(AMOUNT), "0", "0", True, 1000)
            [payment] = engine.list_payments(1)
            assert (payment["classification"], payment["order_code"], payment["allocation_correction_id"]) \
                == ("late", None, result["correction_id"])
            snapshot = engine.snapshot(1)
            assert snapshot["business_date"] == "2026-11-26"
            assert snapshot["today"] == {"count": 1, "total_nano": str(AMOUNT)}
            assert snapshot["problems"] == []
            assert [(o["code"], o["status"], o["received_nano"]) for o in snapshot["recent_terminal_orders"]] \
                == [(ORDER, "paid", str(AMOUNT))]
            assert public_order(engine, ORDER)["received_nano"] == str(AMOUNT)
            page = render_payment_page(engine.get_order(ORDER), engine.get_seller(1), "https://checkout.example.org",
                                       now=APPLY)
            assert "0.5 GRAM" in page
            [audit] = engine.allocation_corrections(1)
            assert (audit["payment_id"], audit["order_code"], audit["amount_nano"], audit["chain_time"],
                    audit["observed_at"], audit["plan_digest"]) == (1, ORDER, str(AMOUNT), CHAIN, OBSERVED,
                                                                    ac.plan_digest(plan))
        after = content(path)
        changed = {t for t in before if before[t] != after[t]}
        assert changed == {"orders", "allocation_corrections", "allocation_correction_approvals"}
        assert len(after["allocation_corrections"]) == 1 and len(after["allocation_correction_approvals"]) == 1
        for table in ("payments", "history_evidence", "history_assessments", "history_batches",
                      "history_dispositions", "watcher_checkpoints", "provisioning_boundary",
                      "pre_boundary_evidence", "delayed_confirmations"):
            assert after[table] == before[table], table

    def test_sale_counts_once_on_the_correction_day_in_dubai(self, live):
        path, _, record = live
        with engine_at(path, datetime(2026, 11, 26, 19, 59, 59, tzinfo=timezone.utc)) as engine:
            apply(engine, record)  # 23:59:59 Dubai, 26 Nov
            assert engine.today(1)["business_date"] == "2026-11-26" and engine.today(1)["count"] == 1
        with engine_at(path, datetime(2026, 11, 26, 20, 0, 0, tzinfo=timezone.utc)) as engine:
            assert engine.today(1) == {"business_date": "2026-11-27", "timezone": "Asia/Dubai", "count": 0,
                                       "total_nano": "0"}

    def test_exact_replay_after_restart_deadline_and_watcher_advance_writes_nothing(self, live):
        path, plan, record = live
        with engine_at(path, APPLY) as engine:
            first = apply(engine, record)
            sync(BotAdapter(seeded_transport(), "https://checkout.example.org"), engine)
            assert engine.pending_notifications(1) == []
        with engine_at(path, datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc)) as engine:  # after the deadline
            fresh = advance_watcher(engine)  # normal polling advances the checkpoint
            assert [p["classification"] for p in fresh["payments"]] == ["after_paid"]
            assert engine.get_checkpoint(1).tx_lt != NEW_LT
            settled = content(path)
            replay = apply(engine, record)
            assert replay == {**first, "status": "replay"}
            assert engine.pending_notifications(1) == []  # no further notification
        assert content(path) == settled
        assert refusal(path) == "already_corrected"
        with engine_at(path, APPLY) as engine:  # restart: startup integrity verification passes
            assert engine.get_order(ORDER)["received_nano"] == str(AMOUNT)

    def test_new_approval_for_a_corrected_receipt_is_a_conflict(self, live):
        path, plan, record = live
        with engine_at(path, APPLY) as engine:
            apply(engine, record)
            settled = content(path)
            other = approve(plan, reason="A second synthetic approval of the same plan")
            with pytest.raises(ac.CorrectionRefused) as info:
                apply(engine, other)
            assert info.value.reason_code == "already_corrected"
        assert content(path) == settled

    def test_replay_and_startup_refuse_changed_retained_evidence(self, live):
        path, _, record = live
        with engine_at(path, APPLY) as engine:
            apply(engine, record)
            # Simulate damage outside the application, preserving the schema for reopening.
            with sqlite3.connect(path) as conn:
                trigger = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE name = 'history_evidence_no_update'"
                ).fetchone()[0]
                conn.execute("BEGIN IMMEDIATE")
                conn.execute("DROP TRIGGER history_evidence_no_update")
                conn.execute("UPDATE history_evidence SET raw_json = ' ' || substr(raw_json, 2) WHERE tx_lt = ?",
                             (NEW_LT,))
                conn.execute(trigger)
            with pytest.raises(ac.CorrectionIntegrityError, match="provenance no longer verifies"):
                apply(engine, record)
        with pytest.raises(db.SchemaError, match="provenance no longer verifies"):
            engine_at(path, APPLY)

    def test_fresh_transfer_to_a_corrected_order_takes_the_after_paid_path(self, live):
        path, _, record = live
        with engine_at(path, APPLY) as engine:
            apply(engine, record)
            result = advance_watcher(engine, amount=AMOUNT)
            [payment] = result["payments"]
            assert (payment["classification"], payment["order_code"]) == ("after_paid", None)
            order = engine.get_order(ORDER)
            assert (order["status"], order["received_nano"], order["paid_at"]) \
                == ("paid", str(AMOUNT), "2026-11-26T10:00:00Z")
            assert engine.today(1)["count"] == 1
            assert [p["kind"] for p in engine.snapshot(1)["problems"]] == ["after_paid"]

    def test_concurrent_identical_applies_settle_once(self, live):
        path, _, record = live
        engines = [engine_at(path, APPLY) for _ in range(2)]
        barrier = threading.Barrier(2)
        results: list = []

        def run(engine):
            barrier.wait()
            results.append(apply(engine, record)["status"])
        threads = [threading.Thread(target=run, args=(e,)) for e in engines]
        for t in threads:
            t.start()
        for t in threads:
            t.join(30)
        for e in engines:
            e.close()
        assert sorted(results) == ["applied", "replay"]
        assert rows(path, "SELECT count(*) FROM allocation_corrections") == [(1,)]


class TestApprovalBinding:
    @pytest.mark.parametrize("when, reason", [
        (datetime(2026, 11, 26, 8, 59, 59, tzinfo=timezone.utc), "approval_not_yet_valid"),
        (datetime(2026, 11, 27, 9, 0, 1, tzinfo=timezone.utc), "approval_expired"),
    ], ids=["before_approval", "after_deadline"])
    def test_apply_time_window(self, live, when, reason):
        path, _, record = live
        before = content(path)
        with engine_at(path, when) as engine, pytest.raises(ac.CorrectionRefused) as info:
            apply(engine, record)
        assert info.value.reason_code == reason
        assert content(path) == before

    @pytest.mark.parametrize("when", ["2026-11-26T09:00:00Z", "2026-11-27T09:00:00Z"], ids=["at_approval",
                                                                                            "at_deadline"])
    def test_apply_window_is_inclusive(self, live, when):
        path, _, record = live
        with engine_at(path, ts(when)) as engine:
            assert apply(engine, record)["corrected_at"] == when

    def test_approval_before_the_recorded_observation_refuses(self, live):
        path, plan, _ = live
        early = approve(plan, approved="2026-11-25T22:15:37Z")
        with engine_at(path, APPLY) as engine, pytest.raises(ac.CorrectionRefused) as info:
            apply(engine, early)
        assert info.value.reason_code == "approval_before_observation"

    def test_digest_acknowledgements_must_match(self, live):
        path, plan, record = live
        before = content(path)
        with engine_at(path, APPLY) as engine:
            for kwargs, reason in (({"approval_digest": "0" * 64}, "approval_digest_mismatch"),
                                   ({"plan_digest": "1" * 64}, "plan_digest_mismatch")):
                with pytest.raises(ac.CorrectionRefused) as info:
                    apply(engine, record, **kwargs)
                assert info.value.reason_code == reason
            # A well-formed approval of some other plan digest: drift.
            foreign = dict(record, plan_digest="2" * 64)
            with pytest.raises(ac.CorrectionRefused) as info:
                apply(engine, foreign)
            assert info.value.reason_code == "plan_drift"
            # The scope must restate the plan exactly.
            narrowed = dict(record, scope="allocate it")
            with pytest.raises(ac.CorrectionRefused) as info:
                apply(engine, narrowed)
            assert info.value.reason_code == "scope_mismatch"
            other_order = dict(record, order_code="TILL-T6VY9DN42UHR")
            with pytest.raises(ac.CorrectionRefused) as info:
                apply(engine, other_order)
            assert info.value.reason_code == "scope_mismatch"
            with pytest.raises(ac.CorrectionRefused) as info:
                apply(engine, dict(record, payment_id=2))
            assert info.value.reason_code == "payment_not_found"
        assert content(path) == before

    @pytest.mark.parametrize("change", [
        {"version": "till-late-allocation-approval.v2"}, {"operator": ""}, {"operator": "owner name"},
        {"reason": "too short"[:7]}, {"reason": "line\nbreak in the reason"}, {"reason": " padded reason text"},
        {"approved_at": "2026-11-26T09:00:00+00:00"}, {"approved_at": "2026-11-26T09:00:00.5Z"},
        {"deadline_at": "2026-11-26T09:00:00Z"}, {"deadline_at": "2026-11-26T08:00:00Z"},
        {"deadline_at": None}, {"payment_id": True}, {"payment_id": "1"}, {"plan_digest": "A" * 64},
        {"extra": "field"}, {"scope": ""},
    ], ids=lambda c: next(iter(c)) + ":" + str(next(iter(c.values())))[:24])
    def test_malformed_approval_documents_refuse(self, live, change):
        path, _, record = live
        bad = {**record, **change}
        with engine_at(path, APPLY) as engine, pytest.raises(ac.CorrectionRefused) as info:
            engine.apply_allocation_correction(bad, plan_digest=record["plan_digest"],
                                               approval_digest=history.digest_of(bad))
        assert info.value.reason_code == "approval_invalid"

    def test_missing_field_and_no_default_deadline(self, live):
        _, plan, record = live
        partial = {k: v for k, v in record.items() if k != "deadline_at"}
        with pytest.raises(ac.CorrectionRefused):
            ac.validate_approval(partial)
        with pytest.raises(TypeError):
            ac.approval_record(plan, operator=OPERATOR, reason=REASON, approved_at=APPROVED)  # deadline required

    def test_stale_plan_after_watcher_advance_refuses_then_replan_applies(self, live):
        path, plan, record = live
        with engine_at(path, APPLY) as engine:
            advance_watcher(engine, comment=None, amount=1)  # unrelated new history moves the checkpoint
            moved = content(path)
            with pytest.raises(ac.CorrectionRefused) as info:
                apply(engine, record)
            assert info.value.reason_code == "plan_drift"
            assert content(path) == moved
        fresh_plan = plan_of(path)
        assert ac.plan_digest(fresh_plan) != ac.plan_digest(plan)
        with engine_at(path, APPLY) as engine:
            assert apply(engine, approve(fresh_plan))["status"] == "applied"


# ---------------------------------------------------------------------------
# Atomicity: fault injection, hard crash, invariant post-check
# ---------------------------------------------------------------------------

class TestAtomicity:
    @pytest.mark.parametrize("stage", ["after_correction_approval", "after_correction", "before_correction_commit"])
    def test_fault_at_each_write_stage_rolls_back_everything(self, live, stage):
        path, _, record = live
        before = content(path)
        with engine_at(path, APPLY) as engine:
            def hook(current):
                if current == stage:
                    raise RuntimeError(f"injected fault {stage}")
            engine._history_fault = hook
            with pytest.raises(RuntimeError, match="injected fault"):
                apply(engine, record)
            engine._history_fault = None
            assert content(path) == before
            assert engine.get_order(ORDER)["status"] == "expired"
            assert apply(engine, record)["status"] == "applied"  # then exactly once

    def test_hard_crash_before_commit_then_restart(self, live):
        path, _, record = live
        before = content(path)
        approval = path.parent / "approval.json"
        approval.write_text(json.dumps(record), encoding="utf-8")
        script = (
            "import json, os, sys\nsys.path.insert(0, sys.argv[3])\nfrom datetime import datetime, timezone\n"
            "from app import allocation_correction as ac\nfrom app.orders import ManualClock, OrderEngine\n"
            "record = json.load(open(sys.argv[2]))\n"
            "engine = OrderEngine(sys.argv[1], clock=ManualClock(datetime(2026, 11, 26, 10, tzinfo=timezone.utc)))\n"
            "engine._history_fault = lambda stage: os._exit(7) if stage == 'before_correction_commit' else None\n"
            "engine.apply_allocation_correction(record, plan_digest=record['plan_digest'], "
            "approval_digest=ac.approval_digest(record))\n")
        done = subprocess.run([sys.executable, "-c", script, str(path), str(approval), str(BACKEND)],
                              capture_output=True, timeout=60)
        assert done.returncode == 7, done.stderr
        assert content(path) == before
        with engine_at(path, APPLY) as engine:
            assert apply(engine, record)["status"] == "applied"

    def test_post_check_detects_any_other_change_and_rolls_back(self, live):
        path, _, record = live
        before = content(path)
        calls = []
        original = ac._invariants

        def drifting(conn):
            calls.append(1)
            state = original(conn)
            if len(calls) == 2:
                state = dict(state, ledger="tampered")
            return state
        with engine_at(path, APPLY) as engine, patch.object(ac, "_invariants", drifting):
            with pytest.raises(ac.CorrectionIntegrityError):
                apply(engine, record)
        assert content(path) == before


# ---------------------------------------------------------------------------
# SQL relational guards (direct SQL within the application trust model)
# ---------------------------------------------------------------------------

def raw_conn(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def manual_values(path: Path, plan: dict, record: dict, approval_id: int, corrected_at: str = "2026-11-26T10:00:00Z",
                  **changes) -> tuple[list, tuple]:
    values = {
        "network": "testnet", "seller_id": 1, "receiving_account": RECEIVER, "payment_id": 1, "tx_hash": NEW_HASH,
        "tx_lt": NEW_LT, "order_code": ORDER, "disposition_id": plan["provenance"]["disposition"]["id"],
        "approval_id": approval_id, "amount_nano": AMOUNT, "chain_time": CHAIN, "observed_at": OBSERVED,
        "order_created_at": CREATED, "order_expires_at": EXPIRES, "approved_at": record["approved_at"],
        "deadline_at": record["deadline_at"], "corrected_at": corrected_at, "checkpoint_tx_hash": NEW_HASH,
        "checkpoint_tx_lt": NEW_LT, "boundary_digest": FIXTURE_BOUNDARY, "plan_digest": record["plan_digest"],
        "approval_digest": ac.approval_digest(record), "rule_version": ac.RULE_VERSION,
        "observation_grace_seconds": 86400}
    values.update(changes)
    names = list(ac.CORRECTION_COLUMNS) + ["correction_digest"]
    return names, tuple(values[k] for k in ac.CORRECTION_COLUMNS) + (ac.correction_digest(values),)


def insert_approval(conn: sqlite3.Connection, record: dict, **changes) -> int:
    data = {**record, **changes}
    return conn.execute(
        "INSERT INTO allocation_correction_approvals (approval_version, plan_digest, payment_id, order_code, scope, "
        "operator, reason, approved_at, deadline_at, approval_digest) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (data["version"], data["plan_digest"], data["payment_id"], data["order_code"], data["scope"],
         data["operator"], data["reason"], data["approved_at"], data["deadline_at"],
         ac.approval_digest(record))).lastrowid


def insert_correction(conn: sqlite3.Connection, names: list, values: tuple) -> None:
    conn.execute(f"INSERT INTO allocation_corrections ({', '.join(names)}) VALUES ({', '.join('?' * len(names))})",
                 values)


class TestSqlGuards:
    def test_direct_paid_transition_is_refused(self, live):
        path, _, _ = live
        conn = raw_conn(path)
        for sql in ("UPDATE orders SET status = 'paid', paid_at = '2026-11-26T10:00:00Z' WHERE code = ?",
                    "UPDATE orders SET status = 'paid', paid_at = '2026-11-25T20:13:10Z', telegram_sync_pending = 1 "
                    "WHERE code = ?"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(sql, (ORDER,))
        conn.close()
        assert rows(path, "SELECT status FROM orders") == [("expired",)]

    def test_no_orphan_correction(self, live):
        path, plan, record = live
        conn = raw_conn(path)
        names, values = manual_values(path, plan, record, approval_id=99)
        with pytest.raises(sqlite3.IntegrityError, match="does not match"):
            insert_correction(conn, names, values)
        conn.execute("PRAGMA foreign_keys = OFF")  # the relational guard holds without FK enforcement too
        with pytest.raises(sqlite3.IntegrityError, match="does not match"):
            insert_correction(conn, names, values)
        conn.close()
        assert rows(path, "SELECT count(*) FROM allocation_corrections") == [(0,)]

    def test_direct_correction_insert_is_inseparable_from_its_settlement(self, live):
        path, plan, record = live
        conn = raw_conn(path)
        conn.execute("BEGIN IMMEDIATE")
        approval_id = insert_approval(conn, record)
        names, values = manual_values(path, plan, record, approval_id)
        insert_correction(conn, names, values)
        order = conn.execute("SELECT status, paid_at, telegram_sync_pending FROM orders").fetchone()
        assert tuple(order) == ("paid", "2026-11-26T10:00:00Z", 1)  # in the same statement
        conn.execute("ROLLBACK")
        # When the settlement cannot happen, the correction row does not exist either.
        conn.execute("CREATE TEMP TRIGGER block_settlement BEFORE UPDATE ON orders "
                     "BEGIN SELECT RAISE(ABORT, 'blocked'); END")
        conn.execute("BEGIN IMMEDIATE")
        approval_id = insert_approval(conn, record)
        names, values = manual_values(path, plan, record, approval_id)
        with pytest.raises(sqlite3.IntegrityError, match="blocked"):
            insert_correction(conn, names, values)
        assert conn.execute("SELECT count(*) FROM allocation_corrections").fetchone()[0] == 0
        assert conn.execute("SELECT status FROM orders").fetchone()[0] == "expired"
        conn.execute("ROLLBACK")
        conn.close()

    @pytest.mark.parametrize("changes", [
        {"amount_nano": AMOUNT - 1}, {"chain_time": EXPIRES}, {"observed_at": "2026-11-26T20:13:11Z"},
        {"order_expires_at": "2026-11-25T20:13:11Z"}, {"tx_lt": "112136878000002"}, {"disposition_id": 2},
        {"checkpoint_tx_lt": "112006266000003"}, {"boundary_digest": "0" * 64}, {"plan_digest": "3" * 64},
        {"approval_digest": "4" * 64}, {"corrected_at": "2026-11-27T09:00:01Z"},
        {"corrected_at": "2026-11-26T08:59:59Z"}, {"approved_at": "2026-11-26T08:00:00Z"},
    ], ids=lambda c: next(iter(c)))
    def test_mismatched_correction_rows_are_refused(self, live, changes):
        path, plan, record = live
        conn = raw_conn(path)
        conn.execute("BEGIN IMMEDIATE")
        approval_id = insert_approval(conn, record)
        names, values = manual_values(path, plan, record, approval_id, **changes)
        with pytest.raises(sqlite3.IntegrityError):
            insert_correction(conn, names, values)
        assert conn.execute("SELECT status FROM orders").fetchone()[0] == "expired"
        conn.execute("ROLLBACK")
        conn.close()

    @pytest.mark.parametrize("competing", ["late", "allocated_elsewhere"])
    def test_competing_receipt_blocks_even_a_direct_correction(self, live, competing):
        path, plan, record = live
        conn = raw_conn(path)
        conn.execute("BEGIN IMMEDIATE")
        # A second unallocated receipt referencing the same order (direct ledger insert).
        conn.execute("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                     "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                     "('testnet', 1, ?, ?, '112136879000001', ?, '2026-11-25T22:16:00Z', 1, ?, NULL, ?, ?)",
                     (RECEIVER, "d" * 64, CHAIN, ORDER, ORDER, "late" if competing == "late" else "after_paid"))
        approval_id = insert_approval(conn, record)
        names, values = manual_values(path, plan, record, approval_id)
        with pytest.raises(sqlite3.IntegrityError, match="does not match"):
            insert_correction(conn, names, values)
        conn.execute("ROLLBACK")
        conn.close()

    def test_approval_must_name_a_late_receipt_of_its_order(self, live):
        path, _, record = live
        conn = raw_conn(path)
        with pytest.raises(sqlite3.IntegrityError):
            insert_approval(conn, record, order_code="TILL-T6VY9DN42UHR")
        with pytest.raises(sqlite3.IntegrityError):
            insert_approval(conn, record, payment_id=2)
        with pytest.raises(sqlite3.IntegrityError):
            insert_approval(conn, record, deadline_at=record["approved_at"])
        conn.close()

    def test_applied_records_and_settled_order_are_immutable(self, live):
        path, _, record = live
        with engine_at(path, APPLY) as engine:
            apply(engine, record)
        settled = content(path)
        conn = raw_conn(path)
        for sql in ("UPDATE allocation_corrections SET corrected_at = '2026-11-26T10:00:01Z'",
                    "DELETE FROM allocation_corrections",
                    "UPDATE allocation_correction_approvals SET reason = 'changed reason text'",
                    "DELETE FROM allocation_correction_approvals",
                    "UPDATE allocation_correction_schema_origin SET source_version = 'x'",
                    "UPDATE orders SET status = 'expired', paid_at = NULL",
                    "UPDATE orders SET paid_at = '2026-11-26T10:00:01Z'",
                    "UPDATE payments SET order_code = 'TILL-T6VY9DN42UHQ', classification = 'allocated'",
                    "DELETE FROM payments"):
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(sql)
        conn.execute("UPDATE orders SET telegram_sync_pending = 0, telegram_error = NULL")  # outbox stays usable
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO delayed_confirmations (network, seller_id, receiving_account, order_code, tx_hash, tx_lt, "
                "amount_nano, chain_time, order_created_at, order_expires_at, processed_at, received_before_nano, "
                "outcome, rule_version, grace_seconds) VALUES ('testnet', 1, ?, ?, ?, '112136879000001', 1, ?, ?, ?, "
                "'2026-11-26T10:00:00Z', '0', 'partial', 'till-chain-time-grace.v1', 86400)",
                (RECEIVER, ORDER, "b" * 64, CHAIN, CREATED, EXPIRES))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                         "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                         "('testnet', 1, ?, ?, '112136879000001', ?, '2026-11-26T10:00:00Z', 1, ?, ?, ?, 'allocated')",
                         (RECEIVER, "c" * 64, CHAIN, ORDER, ORDER, ORDER))
        conn.close()
        assert {t: v for t, v in content(path).items() if t != "orders"} \
            == {t: v for t, v in settled.items() if t != "orders"}

    def test_startup_refuses_an_orphan_approval(self, live):
        path, _, record = live
        conn = raw_conn(path)
        insert_approval(conn, record)
        conn.close()
        with pytest.raises(db.SchemaError, match="approval exists without its correction"):
            OrderEngine(path)


# ---------------------------------------------------------------------------
# Telegram: distinct wording through the existing outbox, same message identity
# ---------------------------------------------------------------------------

class TestNotification:
    def test_stale_expired_ack_and_transient_failure_end_in_one_paid_edit(self, live):
        path, _, record = live
        transport = seeded_transport()
        bot = BotAdapter(transport, "https://checkout.example.org")
        with engine_at(path, APPLY) as engine:
            apply(engine, record)
            # An acknowledgement of the old EXPIRED rendering (in flight before the correction) is stale.
            engine.ack_notification(ORDER, 1001, 1000, "expired", "0")
            assert [o["code"] for o in engine.pending_notifications(1)] == [ORDER]
            transport.fail_next_edit()
            sync(bot, engine)
            pending = engine.pending_notifications(1)
            assert [o["telegram_error"] for o in pending] == ["simulated edit failure"]
            sync(bot, engine)
            assert engine.pending_notifications(1) == []
            assert engine.get_order(ORDER)["telegram_error"] is None
            sync(bot, engine)  # nothing further
        edits = [e for e in transport.events if e["op"] == "edit"]
        assert [e["ok"] for e in edits] == [False, True]
        assert not [e for e in transport.events if e["op"] == "send"]
        assert {e["message_id"] for e in edits} == {1000}
        text = transport.messages[1000]["text"]
        assert text.startswith("PAID · 0.5 GRAM to ")
        assert "Payment reconciled after review. Received on-chain before expiry" in text
        assert "2026-11-25 20:04:16 UTC" in text and "Confirmed late" not in text and ORDER in text
        assert transport.messages[1000]["reply_markup"] is None

    def test_wording_is_distinct_from_the_automatic_delayed_confirmation(self):
        bot = BotAdapter(MockTelegramTransport(), "https://checkout.example.org")
        corrected, _ = bot._compose("paid", "Shop", ORDER, "alex", AMOUNT, AMOUNT, 0,
                                    correction={"chain_time": CHAIN})
        delayed, _ = bot._compose("paid", "Shop", ORDER, "alex", AMOUNT, AMOUNT, 0, delayed={"chain_time": CHAIN})
        ordinary, _ = bot._compose("paid", "Shop", ORDER, "alex", AMOUNT, AMOUNT, 0)
        assert corrected != delayed and "reconciled after review" in corrected and "reconciled" not in delayed
        assert ordinary == f"PAID · 0.5 GRAM to Shop\n{ORDER} · @alex"


# ---------------------------------------------------------------------------
# Offline CLI end to end
# ---------------------------------------------------------------------------

class TestOfflineCli:
    def test_plan_approval_apply_and_replay(self, tmp_path, capsys):
        path = migrated(tmp_path)
        plan_file, approval_file = tmp_path / "plan.json", tmp_path / "approval.json"
        correction_cli.main(["plan", "--database", str(path), "--payment-id", "1", "--output", str(plan_file)])
        correction_cli.main(["approval", "--plan", str(plan_file), "--operator", OPERATOR, "--reason", REASON,
                             "--approved-at", APPROVED, "--deadline", DEADLINE, "--output", str(approval_file)])
        err = capsys.readouterr().err
        record = history.strict_json_loads(approval_file.read_bytes())
        assert f"APPROVAL DIGEST {ac.approval_digest(record)}" in err
        argv = ["apply", "--database", str(path), "--approval", str(approval_file), "--plan-digest",
                record["plan_digest"], "--approval-digest", ac.approval_digest(record)]
        with pytest.raises(SystemExit, match="backup-verified"):
            correction_cli.main(argv)
        with patch("app.orders._system_clock", lambda: APPLY):
            result = correction_cli.main(argv + ["--backup-verified"])
            assert result["status"] == "applied" and result["corrected_at"] == "2026-11-26T10:00:00Z"
            settled = content(path)
            assert correction_cli.main(argv + ["--backup-verified"])["status"] == "replay"
        assert content(path) == settled
        assert "verified, nothing written" in capsys.readouterr().err

    def test_apply_refuses_a_running_backend_or_unmigrated_file(self, tmp_path, live):
        path, _, record = live
        approval_file = tmp_path / "approval.json"
        approval_file.write_text(json.dumps(record), encoding="utf-8")
        argv = ["apply", "--approval", str(approval_file), "--plan-digest", record["plan_digest"],
                "--approval-digest", ac.approval_digest(record), "--backup-verified"]
        wal = Path(str(path) + "-wal")
        wal.write_bytes(b"x")
        with pytest.raises(SystemExit, match="still running"):
            correction_cli.main(argv + ["--database", str(path)])
        wal.unlink()
        v3 = load_v3(tmp_path / "v3.db")
        before = content(v3)
        with pytest.raises(db.SchemaError):
            correction_cli.main(argv + ["--database", str(v3)])
        assert content(v3) == before

    def test_apply_refusal_reports_nothing_changed(self, tmp_path, live):
        path, plan, _ = live
        late = approve(plan, approved="2026-11-20T00:00:00Z", deadline="2026-11-21T00:00:00Z")
        approval_file = tmp_path / "approval.json"
        approval_file.write_text(json.dumps(late), encoding="utf-8")
        before = content(path)
        with patch("app.orders._system_clock", lambda: APPLY), \
                pytest.raises(SystemExit, match=r"NOT APPLIED \(nothing changed\)"):
            correction_cli.main(["apply", "--database", str(path), "--approval", str(approval_file),
                                 "--plan-digest", late["plan_digest"], "--approval-digest", ac.approval_digest(late),
                                 "--backup-verified"])
        assert content(path) == before

    def test_runtime_surface_has_no_correction_route_or_cli_command(self):
        import inspect
        from app import main as main_module
        routes = [line for line in inspect.getsource(main_module).splitlines() if "@app." in line]
        assert not [r for r in routes if "correction" in r.lower()]
        assert 'choices=["provision", "pair", "revoke", "migrate", "register-merchant", "merchant-key", "merchants", "telegram-start", "suspend", "activate"]' in (BACKEND / "app" / "cli.py").read_text()
        assert "allocation_correction" not in (BACKEND / "app" / "watcher.py").read_text()
