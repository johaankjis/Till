"""Milestone 6B audited history journal regressions (docs/34 §8 acceptance matrix, docs/35).

SYNTHETIC/OFFLINE only: fabricated chain rows, local SQLite, in-memory doubles. No
network, credentials, wallets or live services. Synthetic non-credit profiles are
built here in test code; mocks establish implementation behaviour only and can
never enable or verify a live profile.
"""
from __future__ import annotations

import asyncio
import copy
from dataclasses import replace
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading

import pytest

from app import db, history, journal, payments
from app.config import ENV_KEYS, AppConfig
from app.contracts import Checkpoint, DomainError, PaymentObservation
from app.history import (HistoryBlocked, HistoryIntegrityError, StaleHistoryBatch, JsonDecimal,
                         PRODUCTION_REGISTRY, ProfileRegistry)
from app.main import Runtime
from app.orders import ManualClock, OrderEngine
from app.provision import provision_mock
from app.runtime_supervision import is_transient
from app.watcher import MockChainClient, Watcher
from history_support import (SOURCE, SYNTHETIC_ZERO, SyntheticChain, b64, synthetic_registry)
from test_adapters_support import load_probe_fixture

BACKEND = Path(__file__).resolve().parents[1]
REPO = BACKEND.parent
WALLET = "0:" + "1" * 64
OTHER = "0:" + "2" * 64
START = datetime(2026, 11, 23, 8, 0, 0, tzinfo=timezone.utc)
NOW = int(START.timestamp())
HALF = 500_000_000


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

def make_engine(path, *, registry=None, clock=None, codes=None, migrate=False):
    kwargs = {"clock": clock or ManualClock(START)}
    if migrate:
        kwargs["migrate_legacy"] = True
    if registry is not None:
        kwargs["history_profiles"] = registry
    if codes is not None:
        iterator = iter(codes)
        kwargs["code_factory"] = lambda: next(iterator)
    return OrderEngine(path, **kwargs)


def provision(engine, receiver=WALLET):
    engine.provision_seller("Synthetic seller", receiver)
    engine.upsert_customer(1, 1001, 1001, "alex")
    engine.initialize_checkpoint(1, Checkpoint(None, None))


@pytest.fixture
def path(tmp_path):
    return tmp_path / "m6b.db"


@pytest.fixture
def engine(path):
    eng = make_engine(path)
    provision(eng)
    yield eng
    eng.close()


@pytest.fixture
def synth(tmp_path):
    eng = make_engine(tmp_path / "synthetic.db", registry=synthetic_registry())
    provision(eng)
    yield eng
    eng.close()


def chain(lt_base=1000):
    return SyntheticChain(WALLET, lt_base=lt_base, now=NOW)


def raw(engine, sql, params=()):
    with engine.transaction() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


def count(engine, table, where="1=1"):
    return raw(engine, f"SELECT count(*) FROM {table} WHERE {where}")[0][0]


def journal_counts(engine):
    return {t: count(engine, t) for t in ("history_evidence", "history_assessments", "history_batches",
                                          "history_dispositions", "history_window_observations", "payments")}


def order(engine, draft="d1", amount=HALF):
    return engine.create_order(1, 1001, "alex", amount, draft)


# ---------------------------------------------------------------------------
# Strict JSON, canonical encoding, bounds and privacy
# ---------------------------------------------------------------------------

class TestEncoding:
    def test_canonical_encoding_is_exact_and_deterministic(self):
        value = history.strict_json_loads(
            '{"b": 1, "a": "1", "c": [true, null, 1.50, 1e5], "d": {"z": "é", "y": 18446744073709551615}}')
        text = history.canonical_bytes(value)
        assert text == ('{"a":"1","b":1,"c":[true,null,1.50,1e5],"d":{"y":18446744073709551615,"z":"é"}}'
                        .encode("utf-8"))
        assert isinstance(value["c"][2], JsonDecimal) and value["c"][2].text == "1.50"
        assert value["a"] == "1" and value["b"] == 1  # integer/string types preserved
        assert history.canonical_bytes(history.strict_json_loads(text)) == text  # round trip

    @pytest.mark.parametrize("document", ['{"a": 1, "a": 2}', '{"x": NaN}', '{"x": Infinity}',
                                          '{"x": -Infinity}', '{"x": [1,}', 'ÿ'])
    def test_duplicate_keys_non_finite_and_invalid_json_rejected(self, document):
        with pytest.raises(history.EvidenceError):
            history.strict_json_loads(document)

    @pytest.mark.parametrize("value", [1.5, float("nan"), {1: "x"}, b"x", (1, 2), {"a": {1, 2}}])
    def test_unsupported_python_values_refused(self, value):
        with pytest.raises(history.EvidenceError):
            history.canonical_bytes(value)

    def test_toncenter_client_parses_strictly(self, monkeypatch):
        from app import watcher

        class Response:
            status = 200

            def __init__(self, body):
                self.body = body

            def read(self, n):
                return self.body

        for body, ok in ((b'{"transactions": [{"lt": "1", "lt": "2"}]}', False),
                         (b'{"transactions": [{"x": NaN}]}', False),
                         (b'{"transactions": [{"x": 0.5}]}', True)):
            class Connection:
                sock = None

                def __init__(self, host, timeout):
                    pass

                def request(self, *a, **k):
                    pass

                def getresponse(self, body=body):
                    return Response(body)

                def close(self):
                    pass
            monkeypatch.setattr(watcher.http.client, "HTTPSConnection", Connection)
            client = watcher.ToncenterClient()
            if ok:
                assert client.fetch_page(WALLET, 1) == [{"x": JsonDecimal("0.5")}]
            else:
                with pytest.raises(watcher.WatcherNetworkError, match="strict JSON"):
                    client.fetch_page(WALLET, 1)

    @pytest.mark.parametrize("endpoint", ["https://user:pw@testnet.example/api", "https://x/api?api_key=secret",
                                          "https://x/api#frag", "https://x/ api", ""])
    def test_source_metadata_cannot_carry_credentials(self, endpoint):
        with pytest.raises(DomainError):
            replace(SOURCE, endpoint=endpoint).validate()
        with pytest.raises(DomainError):
            replace(SOURCE, provider="bad provider").validate()

    def test_oversized_row_blocks_with_bounded_digest_only(self, engine):
        c = chain()
        c.payment(HALF, "x" * (history.MAX_ROW_BYTES + 10))
        with pytest.raises(HistoryBlocked, match="evidence limit") as info:
            c.commit(engine)
        assert info.value.reason_code == "evidence_row_too_large"
        counts = journal_counts(engine)
        assert counts["history_evidence"] == 0 and counts["payments"] == 0  # no raw stored, no credit
        assert counts["history_window_observations"] == 1
        [(manifest,)] = raw(engine, "SELECT manifest_json FROM history_window_observations")
        entry = json.loads(manifest)["entries"][0]
        assert entry[3] > history.MAX_ROW_BYTES and len(entry[2]) == 64  # size + digest retained
        assert engine.get_checkpoint(1) == Checkpoint(None, None)

    def test_aggregate_batch_bound_blocks_before_mutation(self, engine):
        c = chain()
        for _ in range(17):
            c.payment(1, "y" * (history.MAX_ROW_BYTES - 4000))
        with pytest.raises(HistoryBlocked) as info:
            c.commit(engine)
        assert info.value.reason_code == "evidence_batch_too_large"
        assert journal_counts(engine)["history_evidence"] == 0
        assert engine.list_payments(1) == [] and engine.get_checkpoint(1) == Checkpoint(None, None)

    def test_repeated_identical_failure_deduplicates_storage(self, engine):
        c = chain()
        c.payment(HALF, None)
        c.zero_internal()
        for _ in range(4):
            with pytest.raises(HistoryBlocked):
                c.commit(engine)
        counts = journal_counts(engine)
        assert counts == {"history_evidence": 2, "history_assessments": 2, "history_batches": 0,
                          "history_dispositions": 0, "history_window_observations": 1, "payments": 0}

    def test_disk_full_during_audit_blocks_and_is_not_transient(self, engine):
        c = chain()
        c.payment(HALF, "z" * 200_000)
        with engine.transaction() as conn:
            pages = conn.execute("PRAGMA page_count").fetchone()[0]
            conn.execute(f"PRAGMA max_page_count = {pages + 2}")
        with pytest.raises(sqlite3.OperationalError) as info:
            c.commit(engine)
        assert not is_transient(info.value)  # latched by M6A supervision, never healthy
        assert engine.get_checkpoint(1) == Checkpoint(None, None) and engine.list_payments(1) == []

    def test_raw_evidence_never_reaches_public_views(self, engine):
        o = order(engine)
        c = chain()
        c.payment(HALF, f"{o['code']} private-note-7731")
        c.commit(engine)
        public = json.dumps(engine.snapshot(1)) + json.dumps(engine.get_order(o["code"], 1))
        assert "raw_json" not in public and "message_content" not in public
        summary = json.dumps(engine.history_audit_summary(1))
        assert "private-note-7731" not in summary and "message_content" not in summary
        assert count(engine, "history_evidence") == 1


# ---------------------------------------------------------------------------
# Eligibility
# ---------------------------------------------------------------------------

def zero_row():
    c = chain()
    return c.zero_internal()


ZERO_MUTATIONS = {
    "value_removed": lambda r: r["in_msg"].pop("value"),
    "value_null": lambda r: r["in_msg"].update(value=None),
    "value_int": lambda r: r["in_msg"].update(value=0),
    "value_padded": lambda r: r["in_msg"].update(value="00"),
    "credit_removed": lambda r: r["description"].pop("credit_ph"),
    "credit_mismatch": lambda r: r["description"].update(credit_ph={"credit": "5"}),
    "extra_currencies": lambda r: r["in_msg"].update(value_extra_currencies={"1": "5"}),
    "extra_currencies_missing": lambda r: r["in_msg"].pop("value_extra_currencies"),
    "source_null": lambda r: r["in_msg"].update(source=None),
    "source_bad": lambda r: r["in_msg"].update(source="0:zz"),
    "destination_other": lambda r: r["in_msg"].update(destination=OTHER),
    "unknown_payload": lambda r: r["in_msg"].update(message_content={"decoded": {"@type": "jetton_notify"}}),
    "payload_missing": lambda r: r["in_msg"].pop("message_content"),
    "opcode_missing": lambda r: r["in_msg"].pop("opcode"),
    "non_final": lambda r: r.update(finality="pending"),
    "emulated": lambda r: r.update(emulated=True),
    "emulated_missing": lambda r: r.pop("emulated"),
    "bounced_message": lambda r: r["in_msg"].update(bounced=True),
    "bounce_phase": lambda r: r["description"].update(bounce={"type": "ok"}),
    "aborted": lambda r: r["description"].update(aborted=True),
    "destroyed": lambda r: r["description"].update(destroyed=True),
    "not_ordinary": lambda r: r["description"].update(type="tick_tock"),
    "compute_skipped": lambda r: r["description"].update(compute_ph={"skipped": True, "reason": "no_gas"}),
    "compute_missing": lambda r: r["description"].pop("compute_ph"),
    "action_missing": lambda r: r["description"].pop("action"),
    "action_failed": lambda r: r["description"]["action"].update(success=False),
    "no_inbound_outgoing_only": lambda r: r.pop("in_msg"),
    "account_other": lambda r: r.update(account=OTHER),
}


class TestEligibility:
    def test_probe_positive_fixture_is_the_only_production_eligible_family(self):
        fixture = load_probe_fixture("live-generic-comment")
        receiver = payments.canonical_address(fixture["account"])
        verdict = history.assess_row(fixture["transaction"], receiver, PRODUCTION_REGISTRY)
        assert verdict.verdict == "eligible" and verdict.kind == history.PAYMENT_RECORDED
        assert verdict.value_nano == 1_050_000_000 and verdict.profile is history.NATIVE_INCOMING_PAYMENT

    def test_explicit_zero_internal_is_eligible_only_under_a_synthetic_profile(self):
        row = zero_row()
        assert history.assess_row(row, WALLET, PRODUCTION_REGISTRY).verdict == "blocked"
        verdict = history.assess_row(row, WALLET, synthetic_registry())
        assert verdict.verdict == "eligible" and verdict.kind == history.VERIFIED_NON_CREDIT
        assert verdict.value_nano == 0 and verdict.payment is None

    @pytest.mark.parametrize("name", sorted(ZERO_MUTATIONS))
    def test_every_missing_or_malformed_field_blocks(self, name):
        row = zero_row()
        ZERO_MUTATIONS[name](row)
        verdict = history.assess_row(row, WALLET, synthetic_registry())
        assert verdict.verdict == "blocked", name
        assert verdict.kind is None and verdict.value_nano is None

    def test_null_external_is_never_non_credit(self):
        c = chain()
        row = c.external_null()
        for registry in (PRODUCTION_REGISTRY, synthetic_registry(),
                         ProfileRegistry.synthetic_for_tests(SYNTHETIC_ZERO, replace(
                             history.CANDIDATE_EXTERNAL_IN_NO_CREDIT, profile_id="synthetic_test.external",
                             synthetic=True))):
            assert history.assess_row(row, WALLET, registry).verdict == "blocked"

    def test_positive_value_is_never_non_credit_and_unknowns_create_no_disposition(self, synth):
        c = chain()
        c.payment(HALF, None, mutate=lambda r: r["description"].update(compute_ph={"skipped": True}))
        with pytest.raises(HistoryBlocked):
            c.commit(synth)
        assert count(synth, "history_dispositions") == 0 and synth.list_payments(1) == []
        [(verdict, kind)] = raw(synth, "SELECT verdict, disposition_kind FROM history_assessments")
        assert (verdict, kind) == ("blocked", None)

    def test_valid_positive_transfer_without_code_stays_unallocated_ledger_entry(self, synth):
        c = chain()
        c.payment(7, None)
        [payment] = c.commit(synth)["payments"]
        assert payment["classification"] == "invalid_comment" and payment["amount_nano"] == "7"
        assert raw(synth, "SELECT kind, incoming_value_nano FROM history_dispositions") == [
            ("payment_recorded", "7")]


# ---------------------------------------------------------------------------
# Provenance and disabled production profiles
# ---------------------------------------------------------------------------

class TestProvenance:
    def test_production_registry_non_credit_allowlist_is_empty(self):
        assert PRODUCTION_REGISTRY.synthetic is False
        assert PRODUCTION_REGISTRY.non_credit_profiles == ()
        assert [p.profile_id for p in PRODUCTION_REGISTRY.profiles] == ["native_incoming_payment"]
        assert all(kind == "native_incoming_payment" for kind, _, _ in history.RELEASED_PROFILES)

    @pytest.mark.parametrize("profile", [history.CANDIDATE_ZERO_NATIVE_INTERNAL,
                                         history.CANDIDATE_EXTERNAL_IN_NO_CREDIT, SYNTHETIC_ZERO])
    def test_production_registry_refuses_unreleased_or_synthetic_profiles(self, profile):
        with pytest.raises(ValueError):
            ProfileRegistry((history.NATIVE_INCOMING_PAYMENT, profile))

    def test_registry_refuses_altered_released_profile_and_namespace_abuse(self):
        altered = replace(history.NATIVE_INCOMING_PAYMENT, rule_text="broader rule")
        with pytest.raises(ValueError):
            ProfileRegistry((altered,))
        with pytest.raises(ValueError):
            ProfileRegistry.synthetic_for_tests(replace(SYNTHETIC_ZERO, profile_id="zero_native_internal"))
        with pytest.raises(ValueError):  # synthetic flag without the synthetic namespace
            ProfileRegistry.synthetic_for_tests(replace(history.CANDIDATE_ZERO_NATIVE_INTERNAL, synthetic=True))
        with pytest.raises(ValueError):
            ProfileRegistry(())
        with pytest.raises(TypeError):
            OrderEngine(":memory:", history_profiles=[SYNTHETIC_ZERO])

    @pytest.mark.parametrize("version", sorted(history.VALIDATOR_SOURCES))
    def test_validator_digests_match_reviewed_source(self, version):
        assert history.compute_validator_digest(version) == history.VALIDATOR_DIGESTS[version]

    def test_fixture_references_match_repository_fixtures(self):
        for relative, digest in history.PROBE_FIXTURES:
            assert history.sha256_hex((REPO / relative).read_bytes()) == digest

    def test_mismatched_approval_for_same_version_refuses_startup(self, tmp_path):
        target = tmp_path / "prov.db"
        make_engine(target, registry=synthetic_registry()).close()
        changed = replace(SYNTHETIC_ZERO, rule_text="silently changed rule")
        with pytest.raises(db.SchemaError, match="provenance mismatch"):
            make_engine(target, registry=ProfileRegistry.synthetic_for_tests(changed))
        changed_digest = replace(SYNTHETIC_ZERO, validator_digest="1" * 64)
        with pytest.raises(db.SchemaError, match="provenance mismatch"):
            make_engine(target, registry=ProfileRegistry.synthetic_for_tests(changed_digest))

    def test_production_engine_refuses_synthetic_history_database(self, tmp_path):
        target = tmp_path / "mixed.db"
        make_engine(target, registry=synthetic_registry()).close()
        with pytest.raises(db.SchemaError, match="synthetic"):
            make_engine(target)

    def test_application_startup_always_uses_production_registry(self, tmp_path):
        assert not any(word in key for key in ENV_KEYS for word in ("PROFILE", "HISTORY", "APPROV", "SKIP"))
        database = tmp_path / "app.db"
        with OrderEngine(database, clock=ManualClock(START)) as eng:
            provision_mock(eng)

        async def scenario():
            rt = Runtime(AppConfig(database_path=str(database), poll_interval=60), ManualClock(START))
            try:
                assert rt.engine._registry is PRODUCTION_REGISTRY
                assert raw(rt.engine, "SELECT profile_id, synthetic FROM history_profile_approvals") == [
                    ("native_incoming_payment", 0)]
            finally:
                await rt.shutdown()
        asyncio.run(scenario())

    def test_no_runtime_approve_skip_or_reset_path(self):
        from app import main as main_module
        import inspect
        forbidden = ("approve", "skip", "reset", "override", "whitelist", "allowlist", "quarantine")
        for owner in (OrderEngine, Watcher, Runtime):
            names = [n for n in dir(owner) if not n.startswith("__")]
            assert not [n for n in names if any(word in n.lower() for word in forbidden)], owner
        source = inspect.getsource(main_module)
        routes = [line for line in source.splitlines() if "@app." in line]
        assert routes and not [r for r in routes if any(word in r.lower() for word in forbidden)]
        cli = (BACKEND / "app" / "cli.py").read_text()
        assert 'choices=["provision", "pair", "revoke", "migrate", "register-merchant", "merchant-key", "merchants", "telegram-start", "suspend", "activate"]' in cli  # no record/profile commands


# ---------------------------------------------------------------------------
# Mixed batches, exactly-once, replay and stale windows (real durable engine)
# ---------------------------------------------------------------------------

class TestCommit:
    def test_mixed_batch_in_account_order(self, synth):
        a = order(synth, "da", 10)
        b = order(synth, "db", 10)
        c = chain()
        c.payment(4, a["code"])          # partial
        c.zero_internal()                # verified non-credit (synthetic profile)
        c.payment(6, a["code"])          # top-up settles
        c.payment(15, b["code"])         # overpayment
        c.zero_internal()
        c.payment(3, "no code here")     # unmatched positive stays in the ledger
        result = c.commit(synth)
        assert result["status"] == "committed" and result["non_credit"] == 2
        assert [p["classification"] for p in result["payments"]] == ["allocated", "allocated", "allocated",
                                                                      "invalid_comment"]
        assert synth.get_order(a["code"])["status"] == "paid"
        assert (synth.get_order(b["code"])["status"], synth.get_order(b["code"])["extra_nano"]) == ("paid", "5")
        assert synth.today(1) == {**synth.today(1), "count": 2, "total_nano": "20"}
        kinds = raw(synth, "SELECT batch_position, kind, incoming_value_nano, payment_id IS NOT NULL "
                           "FROM history_dispositions ORDER BY batch_position")
        assert [k[1] for k in kinds] == ["payment_recorded", "verified_non_credit", "payment_recorded",
                                         "payment_recorded", "verified_non_credit", "payment_recorded"]
        assert all((k[1] == "verified_non_credit") == (k[2] == "0") == (not k[3]) for k in kinds)
        assert synth.get_checkpoint(1) == c.head()
        [(members, manifest)] = raw(synth, "SELECT member_count, manifest_json FROM history_batches")
        assert members == 6 and len(json.loads(manifest)["members"]) == 6

    def test_non_credit_only_batch_advances_without_ledger_change(self, synth):
        c = chain()
        c.zero_internal()
        c.zero_internal()
        assert c.commit(synth)["non_credit"] == 2
        assert synth.list_payments(1) == [] and synth.get_checkpoint(1) == c.head()

    def test_production_blocks_non_credit_only_batch(self, engine):
        c = chain()
        c.zero_internal()
        with pytest.raises(HistoryBlocked, match="non_credit_profile_not_approved"):
            c.commit(engine)
        assert engine.get_checkpoint(1) == Checkpoint(None, None)
        assert count(engine, "history_assessments", "verdict = 'blocked'") == 1

    def test_exactly_once_duplicate_poll_batch_and_reopen(self, path, engine):
        o = order(engine)
        c = chain()
        c.payment(HALF, o["code"])
        window = c.window(Checkpoint(None, None))
        assert engine.commit_verified_history_batch(window)["status"] == "committed"
        assert engine.commit_verified_history_batch(window)["status"] == "replay"  # duplicate batch
        assert c.commit(engine)["status"] == "noop"  # duplicate poll
        engine.close()
        reopened = make_engine(path)
        try:
            assert reopened.commit_verified_history_batch(window)["status"] == "replay"
            assert c.commit(reopened)["status"] == "noop"
            assert len(reopened.list_payments(1)) == 1 and count(reopened, "history_dispositions") == 1
            assert reopened.get_order(o["code"])["status"] == "paid" and reopened.today(1)["count"] == 1
        finally:
            reopened.close()

    def test_stale_window_aborts_and_never_partially_applies(self, engine):
        c = chain()
        c.payment(5, None)
        first = c.window(Checkpoint(None, None))
        c.payment(6, None)
        later = c.window(Checkpoint(None, None))
        engine.commit_verified_history_batch(first)
        with pytest.raises(StaleHistoryBatch):
            engine.commit_verified_history_batch(later)
        assert len(engine.list_payments(1)) == 1
        assert c.commit(engine)["status"] == "committed" and len(engine.list_payments(1)) == 2

    def test_concurrent_commits_from_one_checkpoint_apply_once(self, engine):
        c = chain()
        c.payment(5, None)
        c.payment(6, None)
        windows = [c.window(Checkpoint(None, None)), c.window(Checkpoint(None, None), rows=c.rows[:1])]
        results = []
        barrier = threading.Barrier(2)

        def run(window):
            barrier.wait()
            try:
                results.append(engine.commit_verified_history_batch(window)["status"])
            except StaleHistoryBatch:
                results.append("stale")
        threads = [threading.Thread(target=run, args=(w,)) for w in windows]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert sorted(results) == ["committed", "stale"]
        assert count(engine, "history_batches") == 1
        assert len(engine.list_payments(1)) == count(engine, "history_dispositions")

    def test_payment_only_api_cannot_advance_and_sql_guards_checkpoint(self, engine):
        c = chain()
        c.payment(5, None)
        with pytest.raises(DomainError, match="history batch"):
            engine.process_batch(1, [], c.head())
        with pytest.raises(sqlite3.IntegrityError, match="history batch"):
            raw(engine, "UPDATE watcher_checkpoints SET tx_hash = 'h', tx_lt = '9'")
        assert engine.get_checkpoint(1) == Checkpoint(None, None)


# ---------------------------------------------------------------------------
# Atomic failure / crash injection
# ---------------------------------------------------------------------------

STAGES = ["after_evidence", "after_assessment", "after_batch", "after_payment", "after_order",
          "after_disposition", "after_checkpoint"]


class Crash(BaseException):
    pass


class TestCrashInjection:
    @pytest.mark.parametrize("stage", STAGES)
    def test_injected_failure_rolls_back_whole_boundary(self, tmp_path, stage):
        target = tmp_path / f"{stage}.db"
        eng = make_engine(target, registry=synthetic_registry(), codes=["TILL-AAAAAAAAAAAA"])
        provision(eng)
        o = order(eng, amount=10)
        c = chain()
        c.payment(4, o["code"])
        c.zero_internal()
        c.payment(6, o["code"])

        def hook(name):
            if name == stage:
                raise Crash(name)
        eng._history_fault = hook
        with pytest.raises(Crash):
            c.commit(eng)
        eng.close()
        eng = make_engine(target, registry=synthetic_registry())
        try:
            assert eng.get_checkpoint(1) == Checkpoint(None, None)
            counts = journal_counts(eng)
            assert counts["payments"] == counts["history_batches"] == counts["history_dispositions"] == 0
            assert eng.get_order(o["code"])["status"] == "pending"
            assert c.commit(eng)["status"] == "committed"
            assert eng.get_order(o["code"])["status"] == "paid"
            assert journal_counts(eng)["history_dispositions"] == 3 and len(eng.list_payments(1)) == 2
        finally:
            eng.close()

    def test_hard_process_crash_mid_commit_leaves_old_boundary(self, tmp_path):
        target = tmp_path / "hard.db"
        eng = make_engine(target)
        provision(eng)
        eng.close()
        script = f"""
import os, sys
sys.path[:0] = [{str(BACKEND)!r}, {str(BACKEND / 'tests')!r}]
from app.orders import OrderEngine
from history_support import SyntheticChain
engine = OrderEngine({str(target)!r})
c = SyntheticChain({WALLET!r})
c.payment(5, None); c.payment(6, None)
engine._history_fault = lambda stage: os._exit(17) if stage == "after_checkpoint" else None
c.commit(engine)
"""
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=60)
        assert proc.returncode == 17, proc.stderr.decode()[-2000:]
        eng = make_engine(target)
        try:
            assert eng.get_checkpoint(1) == Checkpoint(None, None)
            assert journal_counts(eng)["payments"] == 0 and journal_counts(eng)["history_batches"] == 0
        finally:
            eng.close()

    def test_crash_after_commit_before_broadcast_replays_once(self, tmp_path):
        database = tmp_path / "broadcast.db"
        with OrderEngine(database, clock=ManualClock(START)) as eng:
            provision_mock(eng)

        async def first():
            rt = Runtime(AppConfig(database_path=str(database), poll_interval=60), ManualClock(START))
            try:
                code = rt.engine.create_order(1, 1001, "alex", HALF, "draft-b")["code"]
                rt.chain.append_payment(WALLET, HALF, code, chain_time=NOW)

                async def broken():
                    raise RuntimeError("broadcast crashed")
                rt.broadcast = broken
                with pytest.raises(RuntimeError):
                    await rt.cycle()
                return code
            finally:
                await rt.shutdown()

        async def second(code):
            rt = Runtime(AppConfig(database_path=str(database), poll_interval=60), ManualClock(START))
            try:
                assert await rt.poll() is True and await rt.poll() is True
                assert len(rt.engine.list_payments(1)) == 1
                assert count(rt.engine, "history_dispositions") == 1
                assert rt.engine.get_order(code)["status"] == "paid"
            finally:
                await rt.shutdown()
        code = asyncio.run(first())
        asyncio.run(second(code))


# ---------------------------------------------------------------------------
# Blocked recovery and conflicting evidence
# ---------------------------------------------------------------------------

class TestRecoveryAndConflicts:
    def test_unsupported_restart_then_compatible_evidence_replays_once(self, path, engine):
        o = order(engine, amount=10)
        c = chain()
        c.payment(4, o["code"])
        bad = c.payment(6, o["code"], mutate=lambda r: r["description"].update(compute_ph={"skipped": True}))
        with pytest.raises(HistoryBlocked) as info:
            c.commit(engine)
        assert "unsupported transaction" in str(info.value) and info.value.evidence_ids
        blocked_before = raw(engine, "SELECT id, evidence_digest FROM history_evidence ORDER BY id")
        engine.close()
        eng = make_engine(path)
        try:
            with pytest.raises(HistoryBlocked):  # permanently unsupported: still blocked after restart
                c.commit(eng)
            assert eng.get_checkpoint(1) == Checkpoint(None, None) and eng.list_payments(1) == []
            c.rows[1]["description"]["compute_ph"] = {"skipped": False, "success": True}  # complete proof
            assert c.commit(eng)["status"] == "committed"
            assert eng.get_order(o["code"])["status"] == "paid" and len(eng.list_payments(1)) == 2
            after = raw(eng, "SELECT id, evidence_digest FROM history_evidence ORDER BY id")
            assert set(blocked_before) <= set(after)  # prior blocked evidence retained
            assert count(eng, "history_assessments", "verdict = 'blocked'") >= 1
            assert c.commit(eng)["status"] == "noop" and len(eng.list_payments(1)) == 2
            assert history.row_identity(bad)[1] in [r[0] for r in raw(eng, "SELECT tx_lt FROM history_dispositions")]
        finally:
            eng.close()

    def test_contradictory_known_value_latches_and_never_becomes_zero(self, synth):
        c = chain()
        c.payment(5, None, mutate=lambda r: r["description"].update(compute_ph={"skipped": True}))
        with pytest.raises(HistoryBlocked):
            c.commit(synth)
        # Same identity now reported as an exact-zero record: a known value contradiction.
        c.rows[0]["in_msg"]["value"] = "0"
        c.rows[0]["description"]["credit_ph"] = {"credit": "0"}
        c.rows[0]["description"]["compute_ph"] = {"skipped": False, "success": True}
        with pytest.raises(HistoryIntegrityError, match="evidence_fact_conflict"):
            c.commit(synth)
        assert count(synth, "history_dispositions") == 0 and synth.get_checkpoint(1) == Checkpoint(None, None)
        assert count(synth, "history_evidence") == 2  # conflicting variants both preserved
        assert count(synth, "history_window_observations", "reason_code = 'evidence_fact_conflict'") == 1

    @pytest.mark.parametrize("field,value", [("lt", "999999"), ("prev_trans_lt", "5")])
    def test_hash_lt_collisions_latch(self, engine, field, value):
        c = chain()
        c.payment(5, None)
        c.commit(engine)
        boundary = c.head()
        c.payment(6, None)
        twin = copy.deepcopy(c.rows[0])  # committed hash re-reported at another LT/predecessor
        twin["prev_trans_hash"], twin["prev_trans_lt"] = c.rows[1]["hash"], c.rows[1]["lt"]
        twin["lt"] = str(int(c.rows[1]["lt"]) + 1)
        if field == "prev_trans_lt":
            twin["lt"] = c.rows[0]["lt"]  # duplicate LT, different predecessor
        c.rows.append(twin)
        with pytest.raises((HistoryIntegrityError, HistoryBlocked)):
            c.commit(engine)
        assert engine.get_checkpoint(1) == boundary and len(engine.list_payments(1)) == 1

    def test_duplicate_hash_new_lt_is_integrity_conflict(self, engine):
        c = chain()
        c.payment(5, None)
        c.commit(engine)
        c.payment(6, None, label=None)
        c.rows[-1]["hash"] = c.rows[0]["hash"]
        with pytest.raises(HistoryIntegrityError):
            c.commit(engine)

    def test_anchor_metadata_variant_retained_without_double_credit(self, engine):
        c = chain()
        c.payment(5, None)
        c.commit(engine)
        c.rows[0]["mc_block_seqno"] = 123  # harmless provider metadata on the refetched checkpoint
        assert c.commit(engine)["status"] == "noop"
        assert c.commit(engine)["status"] == "noop"
        assert count(engine, "history_evidence") == 2  # one extra variant, deduplicated
        assert len(engine.list_payments(1)) == 1

    def test_anchor_value_conflict_latches(self, synth):
        c = chain()
        c.zero_internal()
        c.commit(synth)
        c.rows[0]["in_msg"]["value"] = "7"  # committed non-credit record now reports value
        c.rows[0]["description"]["credit_ph"] = {"credit": "7"}
        with pytest.raises(HistoryIntegrityError, match="anchor_conflict"):
            c.commit(synth)
        assert raw(synth, "SELECT kind, incoming_value_nano FROM history_dispositions") == [
            ("verified_non_credit", "0")]  # never automatically corrected
        assert synth.list_payments(1) == []

    def test_legacy_payment_recorded_before_journal_is_reused_not_duplicated(self, engine):
        c = chain()
        row = c.payment(9, None)
        verdict = history.assess_row(row, WALLET, PRODUCTION_REGISTRY)
        engine.process_batch(1, [verdict.payment])  # recorded by the payment-only API, no advance
        result = c.commit(engine)
        assert len(engine.list_payments(1)) == 1
        assert raw(engine, "SELECT payment_id FROM history_dispositions") == [(result["payments"][0]["id"],)]

    def test_ledger_content_conflict_latches(self, engine):
        c = chain()
        row = c.payment(9, None)
        verdict = history.assess_row(row, WALLET, PRODUCTION_REGISTRY)
        engine.process_batch(1, [replace(verdict.payment, comment="different")])
        with pytest.raises(HistoryIntegrityError, match="ledger_content_conflict"):
            c.commit(engine)


# ---------------------------------------------------------------------------
# Continuity (engine-side complete manifest validation)
# ---------------------------------------------------------------------------

class TestContinuity:
    def window_with(self, engine, mutate, *, registry_chain=None):
        c = registry_chain or chain()
        c.zero_internal()
        c.payment(5, None)
        c.zero_internal()
        window = c.window(engine.get_checkpoint(1))
        return mutate(c, window)

    @pytest.mark.parametrize("case", ["missing_first", "interior_gap", "head_mismatch", "wrong_receiver",
                                      "duplicate", "reordered", "anchor_identity", "empty_with_head"])
    def test_safe_looking_rows_never_bypass_continuity(self, synth, case):
        c = chain()
        c.zero_internal()
        c.commit(synth)
        boundary = c.head()
        c.zero_internal()
        c.zero_internal()
        c.zero_internal()
        window = c.window(boundary)
        rows = list(window.rows)
        if case == "missing_first":
            window = replace(window, rows=tuple(rows[1:]))
        elif case == "interior_gap":
            window = replace(window, rows=(rows[0], rows[2]))
        elif case == "head_mismatch":
            window = replace(window, rows=tuple(rows[:2]))
        elif case == "wrong_receiver":
            rows[1] = {**rows[1], "account": OTHER}
            window = replace(window, rows=tuple(rows))
        elif case == "duplicate":
            window = replace(window, rows=tuple(rows + [rows[-1]]))
        elif case == "reordered":
            window = replace(window, rows=tuple(reversed(rows)))
        elif case == "anchor_identity":
            window = replace(window, anchor=copy.deepcopy(rows[0]))
        elif case == "empty_with_head":
            window = replace(window, rows=())
        before = journal_counts(synth)
        with pytest.raises(HistoryBlocked, match="continuity"):
            synth.commit_verified_history_batch(window)
        assert synth.get_checkpoint(1) == boundary
        after = journal_counts(synth)
        assert after["history_dispositions"] == before["history_dispositions"]
        assert after["history_batches"] == before["history_batches"]
        assert after["history_window_observations"] == before["history_window_observations"] + 1

    def test_missing_checkpoint_and_window_shape(self, tmp_path):
        eng = make_engine(tmp_path / "nocp.db")
        try:
            eng.provision_seller("Synthetic seller", WALLET)
            c = chain()
            c.payment(5, None)
            with pytest.raises(DomainError, match="not initialised"):
                eng.commit_verified_history_batch(c.window(Checkpoint(None, None)))
            for bad in (None, "window", {"rows": []}):
                with pytest.raises(DomainError):
                    eng.commit_verified_history_batch(bad)
        finally:
            eng.close()

    def test_watcher_collection_gap_records_observation_without_identity(self, engine):
        client = MockChainClient()
        for amount in (5, 6, 7):
            client.append_payment(WALLET, amount, None, chain_time=NOW)

        class Gappy:
            simulated = True

            def fetch_page(self, account, limit=20, end_lt=None):
                rows = client.fetch_page(account, limit, end_lt)
                return [r for r in rows if r["in_msg"]["value"] != "6"]
        poller = Watcher(engine, Gappy(), page_size=20)
        assert poller.poll_once()["status"] == "error"
        assert "link mismatch" in poller.last_error
        assert engine.get_checkpoint(1) == Checkpoint(None, None)
        [(code, manifest)] = raw(engine, "SELECT reason_code, manifest_json FROM history_window_observations")
        assert code == "continuity_gap"
        assert len(json.loads(manifest)["entries"]) == 2  # only fetched rows; nothing synthesized
        assert count(engine, "history_dispositions") == 0


# ---------------------------------------------------------------------------
# Watcher / runtime integration and M6A supervision
# ---------------------------------------------------------------------------

class TestRuntime:
    def test_watcher_commits_only_through_history_boundary(self, engine, monkeypatch):
        client = MockChainClient()
        client.append_payment(WALLET, 5, None, chain_time=NOW)
        monkeypatch.setattr(OrderEngine, "process_batch",
                            lambda *a, **k: pytest.fail("watcher used payment-only process_batch"))
        poller = Watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "healthy" and summary["applied"] == 1
        [(provider, endpoint, simulated)] = raw(engine, "SELECT provider, endpoint, simulated FROM history_evidence")
        assert (provider, endpoint, simulated) == ("till-mock-chain", "mock:till-mock-chain", 1)

    def test_no_engine_lock_held_during_chain_io(self, engine):
        client = MockChainClient()
        client.append_payment(WALLET, 5, None, chain_time=NOW)
        free = []

        class Probe:
            simulated = True

            def fetch_page(self, *args):
                result = {}

                def check():
                    result["free"] = engine._lock.acquire(blocking=False)
                    if result["free"]:
                        engine._lock.release()
                t = threading.Thread(target=check)
                t.start()
                t.join(5)
                free.append(result.get("free"))
                return client.fetch_page(*args)
        assert Watcher(engine, Probe()).poll_once()["status"] == "healthy"
        assert free and all(free)

    def test_production_runtime_blocks_zero_value_record(self, tmp_path):
        database = tmp_path / "zero.db"
        with OrderEngine(database, clock=ManualClock(START)) as eng:
            provision_mock(eng)

        async def scenario():
            rt = Runtime(AppConfig(database_path=str(database), poll_interval=60), ManualClock(START))
            try:
                rt.chain.append_payment(WALLET, HALF, None, chain_time=NOW)
                rt.chain._client._chains[WALLET][-1]["in_msg"]["value"] = "0"
                rt.chain._client._chains[WALLET][-1]["description"]["credit_ph"] = {"credit": "0"}
                assert await rt.poll() is False
                diag = rt.watcher_diagnostics()
                assert diag["status"] == "error" and diag["blocked"] == "unsupported_record"
                assert rt.fault is None  # bounded retry, not a latched fault
                assert rt.engine.get_checkpoint(1) == Checkpoint(None, None)
                assert rt.engine.history_audit_summary(1)["recent_blocked"][0]["reason_code"] == \
                    "non_credit_profile_not_approved"
            finally:
                await rt.shutdown()
        asyncio.run(scenario())

    def test_integrity_conflict_reaches_fault_supervision_and_never_heals(self, tmp_path):
        database = tmp_path / "conflict.db"
        with OrderEngine(database, clock=ManualClock(START)) as eng:
            provision_mock(eng)

        async def scenario():
            rt = Runtime(AppConfig(database_path=str(database), poll_interval=60), ManualClock(START))
            try:
                rt.chain.append_payment(WALLET, HALF, None, chain_time=NOW)
                assert await rt.poll() is True and rt.watcher_status == "healthy"
                anchor = rt.chain._client._chains[WALLET][-1]
                original = copy.deepcopy(anchor)
                anchor["in_msg"]["value"] = str(HALF + 1)  # committed record's value changes
                assert await rt.poll() is False
                assert rt.fault is not None and "HistoryIntegrityError" in rt.fault
                assert rt.watcher_diagnostics()["blocked"] == "runtime_fault"
                anchor.clear()
                anchor.update(original)
                # Provider reverts, but the retained contradictory variant is a known
                # financial-fact conflict: it keeps blocking (no automatic correction) and
                # the latched fault never self-heals to healthy.
                assert await rt.poll() is False
                assert rt.watcher_status == "error" and rt.fault is not None
                assert len(rt.engine.list_payments(1)) == 1
                assert count(rt.engine, "history_evidence") == 2  # both variants preserved
            finally:
                await rt.shutdown()
        asyncio.run(scenario())

    def test_journal_storage_failure_is_latched(self, tmp_path):
        database = tmp_path / "storage.db"
        with OrderEngine(database, clock=ManualClock(START)) as eng:
            provision_mock(eng)

        async def scenario():
            rt = Runtime(AppConfig(database_path=str(database), poll_interval=60), ManualClock(START))
            try:
                rt.chain.append_payment(WALLET, HALF, None, chain_time=NOW)

                def explode(stage):
                    if stage == "after_batch":
                        raise sqlite3.DatabaseError("database disk image is malformed")
                rt.engine._history_fault = explode
                assert await rt.poll() is False
                assert rt.fault is not None and rt.watcher_status == "error"
                assert rt.engine.get_checkpoint(1) == Checkpoint(None, None)
            finally:
                await rt.shutdown()
        asyncio.run(scenario())


# ---------------------------------------------------------------------------
# Immutability and cross-table identity guards
# ---------------------------------------------------------------------------

class TestImmutability:
    @pytest.fixture
    def committed(self, synth):
        c = chain()
        c.payment(5, None)
        c.zero_internal()
        c.commit(synth)
        return synth, c

    @pytest.mark.parametrize("table", ["history_profile_approvals", "history_evidence", "history_assessments",
                                       "history_batches", "history_dispositions", "history_window_observations",
                                       "legacy_audit_boundary", "till_schema_meta", "payments"])
    def test_update_and_delete_rejected(self, committed, table):
        synth, c = committed
        if table == "history_window_observations":
            with pytest.raises(HistoryIntegrityError):  # committed identity re-presented: stored, latched
                synth.commit_verified_history_batch(replace(c.window(c.head()), rows=(c.rows[0],)))
        column = raw(synth, f"SELECT name FROM pragma_table_info('{table}') WHERE pk = 0 LIMIT 1")[0][0]
        assert count(synth, table) >= 1
        with pytest.raises(sqlite3.IntegrityError):
            raw(synth, f"UPDATE {table} SET {column} = {column}")
        with pytest.raises(sqlite3.IntegrityError):
            raw(synth, f"DELETE FROM {table}")

    def test_payment_cannot_be_created_for_non_credit_identity(self, committed):
        synth, _ = committed
        [(tx_hash, tx_lt)] = raw(synth, "SELECT tx_hash, tx_lt FROM history_dispositions "
                                        "WHERE kind = 'verified_non_credit'")
        insert = ("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                  "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                  "('testnet', 1, ?, ?, ?, '2026-11-23T08:00:00Z', '2026-11-23T08:00:00Z', 1, NULL, NULL, NULL, "
                  "'invalid_comment')")
        with pytest.raises(sqlite3.IntegrityError, match="non-credit"):
            raw(synth, insert, (WALLET, tx_hash, "99999999"))
        with pytest.raises(sqlite3.IntegrityError, match="non-credit"):
            raw(synth, insert, (WALLET, "f" * 64, tx_lt))
        with pytest.raises(DomainError):  # through the payment-only API as well
            synth.process_batch(1, [PaymentObservation(WALLET, tx_hash, tx_lt, "2026-11-23T08:00:00Z", 1, None)])

    def test_invalid_disposition_combinations_rejected(self, committed):
        synth, _ = committed
        [row] = raw(synth, "SELECT * FROM history_dispositions WHERE kind = 'payment_recorded'")
        columns = [r[1] for r in raw(synth, "PRAGMA table_info(history_dispositions)")]
        base = dict(zip(columns, row))
        base.pop("id")
        variants = [
            {"kind": "verified_non_credit", "incoming_value_nano": "0", "payment_id": None},  # payment identity
            {"incoming_value_nano": "6"},                       # value differs from ledger/assessment
            {"payment_id": None},                               # payment kind without ledger reference
            {"kind": "verified_non_credit", "incoming_value_nano": "5"},
            {"tx_hash": "e" * 64, "tx_lt": "777777"},           # identity does not match evidence
        ]
        for change in variants:
            values = {**base, **change, "batch_position": 9}
            names = ",".join(values)
            with pytest.raises(sqlite3.IntegrityError):
                raw(synth, f"INSERT INTO history_dispositions ({names}) VALUES ({','.join('?' * len(values))})",
                    tuple(values.values()))

    def test_eligible_assessment_requires_matching_approval(self, committed):
        synth, _ = committed
        [(evidence_id,)] = raw(synth, "SELECT id FROM history_evidence LIMIT 1")
        [(approval_id,)] = raw(synth, "SELECT id FROM history_profile_approvals "
                                      "WHERE disposition_kind = 'payment_recorded'")
        with pytest.raises(sqlite3.IntegrityError):
            raw(synth, "INSERT INTO history_assessments (evidence_id, assessor_version, verdict, reason_code, "
                       "explanation, support_json, profile_approval_id, disposition_kind, incoming_value_nano, "
                       "assessment_digest, created_at) VALUES (?, 'x', 'eligible', 'r', 'e', '[]', ?, "
                       "'verified_non_credit', '0', ?, '2026-11-23T08:00:00Z')",
                (evidence_id, approval_id, "a" * 64))


# ---------------------------------------------------------------------------
# Migration v1 -> v2
# ---------------------------------------------------------------------------

V1_TABLES = ("sellers", "customers", "seller_customers", "orders", "payments", "watcher_checkpoints",
             "pairing_codes", "sessions")


def create_v1(target: Path, populate: str) -> None:
    """A legacy schema-version-1 database built from the unchanged v1 schema script."""
    conn = sqlite3.connect(target, isolation_level=None)
    conn.executescript("BEGIN IMMEDIATE;\n" + db.SCHEMA_PATH.read_text() + "\nPRAGMA user_version = 1;\nCOMMIT;")
    ts = "2026-11-23T08:00:00Z"
    if populate != "empty":
        conn.execute("INSERT INTO sellers VALUES (1, 'Legacy', 'testnet', ?, ?)", (WALLET, ts))
        conn.execute("INSERT INTO customers VALUES (1001, 'alex', 1001, ?)", (ts,))
        conn.execute("INSERT INTO seller_customers VALUES (1, 1001, ?)", (ts,))
        conn.execute("INSERT INTO watcher_checkpoints VALUES (1, NULL, NULL, ?)", (ts,))
    if populate in ("partial", "terminal"):
        for code, draft in (("TILL-AAAAAAAAAAAA", "a"), ("TILL-BBBBBBBBBBBB", "b")):
            conn.execute("INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, amount_nano, "
                         "status, created_at, expires_at, telegram_sync_pending) VALUES "
                         "(?, ?, 1, 1001, 'alex', 10, 'pending', ?, '2026-11-23T08:10:00Z', 1)", (code, draft, ts))
        conn.execute("BEGIN")
        conn.execute("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                     "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                     "('testnet', 1, ?, 'legacyhash1', '41', ?, ?, 4, 'TILL-AAAAAAAAAAAA', 'TILL-AAAAAAAAAAAA', "
                     "'TILL-AAAAAAAAAAAA', 'allocated')", (WALLET, ts, ts))
        conn.execute("UPDATE orders SET status = 'underpaid' WHERE code = 'TILL-AAAAAAAAAAAA'")
        conn.execute("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                     "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                     "('testnet', 1, ?, 'legacyhash2', '42', ?, ?, 3, NULL, NULL, NULL, 'invalid_comment')",
                     (WALLET, ts, ts))
        conn.execute("UPDATE watcher_checkpoints SET tx_hash = 'legacyhead', tx_lt = '43' WHERE seller_id = 1")
        if populate == "terminal":
            conn.execute("UPDATE orders SET status = 'cancelled', cancelled_at = ? WHERE code = 'TILL-BBBBBBBBBBBB'",
                         (ts,))
        conn.execute("COMMIT")
    conn.close()


def dump(target: Path) -> dict:
    conn = sqlite3.connect(target)
    try:
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in V1_TABLES}
    finally:
        conn.close()


def user_version(target: Path) -> int:
    conn = sqlite3.connect(target)
    try:
        return conn.execute("PRAGMA user_version").fetchone()[0]
    finally:
        conn.close()


def v1_binary_open(target: Path) -> None:
    """The unchanged version-1 ``_ensure_schema`` acceptance rule (an older binary)."""
    version = user_version(target)
    if version == 1:
        return
    if version != 0:
        raise db.SchemaError(f"unsupported schema version {version}")


class TestMigration:
    @pytest.mark.parametrize("populate", ["empty", "provisioned", "partial", "terminal"])
    def test_v1_preserved_and_boundary_recorded(self, tmp_path, populate):
        target = tmp_path / f"{populate}.db"
        create_v1(target, populate)
        before = dump(target)
        eng = make_engine(target, migrate=True)
        try:
            assert user_version(target) == db.SCHEMA_VERSION == 6  # docs/72: v6 is current
            assert dump(target) == before  # payments, orders, receiver and checkpoint unchanged
            [boundary] = raw(eng, "SELECT origin, from_schema_version, payment_count, ledger_digest, "
                                  "checkpoints_json FROM legacy_audit_boundary")
            count_, digest, checkpoints = db._ledger_digest(eng._conn)
            assert boundary == ("migrated_v1", 1, count_, digest, json.dumps(checkpoints, separators=(",", ":")))
            # M6D: v1 -> v3 records the v2 journal boundary unchanged (to_schema_version = 2) and
            # discloses every existing checkpoint as legacy_unattested_boundary, never a fabricated
            # provisioning boundary.
            assert raw(eng, "SELECT to_schema_version FROM legacy_audit_boundary") == [(2,)]
            assert count(eng, "provisioning_boundary") == 0 and count(eng, "pre_boundary_evidence") == 0
            assert count(eng, "legacy_unattested_boundary") == (0 if populate == "empty" else 1)
            for table in ("history_evidence", "history_assessments", "history_batches",
                          "history_dispositions", "history_window_observations"):
                assert count(eng, table) == 0, table  # nothing fabricated for legacy history
            if populate in ("partial", "terminal"):
                assert eng.get_checkpoint(1) == Checkpoint("legacyhead", "43")
                assert eng.get_order("TILL-AAAAAAAAAAAA")["received_nano"] == "4"
                with pytest.raises(DomainError):  # legacy boundary cannot be advanced payment-only
                    eng.process_batch(1, [], Checkpoint("next", "44"))
        finally:
            eng.close()
        with pytest.raises(db.SchemaError):
            v1_binary_open(target)  # older binaries refuse the upgraded schema
        reopened = make_engine(target)  # verified v3 reopen needs no migration flag (M6D)
        reopened.close()
        assert dump(target) == before

    @pytest.mark.parametrize("fail_at", ["journal", "boundary"])
    def test_interrupted_migration_leaves_valid_v1(self, tmp_path, monkeypatch, fail_at):
        target = tmp_path / "interrupt.db"
        create_v1(target, "partial")
        before = dump(target)

        def boom(*a, **k):
            raise RuntimeError("interrupted")
        if fail_at == "journal":
            original = db._statements

            def partial(script):
                statements = original(script)
                if "history_dispositions" in script:
                    return statements[:5] + [statements[5]] + ["SELECT RAISE_FAILURE()"]
                return statements
            monkeypatch.setattr(db, "_statements", partial)
            expected = sqlite3.OperationalError
        else:
            monkeypatch.setattr(db, "_record_legacy_boundary", boom)
            expected = RuntimeError
        with pytest.raises(expected):
            make_engine(target, migrate=True)
        monkeypatch.undo()
        assert user_version(target) == 1 and dump(target) == before
        conn = sqlite3.connect(target)
        assert not conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'history_evidence'").fetchone()
        conn.close()
        make_engine(target, migrate=True).close()
        assert user_version(target) == db.SCHEMA_VERSION == 6  # docs/72: v6 is current and dump(target) == before

    def test_hard_crash_mid_migration_then_reopen(self, tmp_path):
        target = tmp_path / "crash.db"
        create_v1(target, "terminal")
        before = dump(target)
        script = f"""
import os, sys
sys.path.insert(0, {str(BACKEND)!r})
from app import db
db._record_legacy_boundary = lambda conn, version: os._exit(23)
db.connect({str(target)!r}, migrate_legacy=True)
"""
        proc = subprocess.run([sys.executable, "-c", script], capture_output=True, timeout=60)
        assert proc.returncode == 23, proc.stderr.decode()[-2000:]
        assert user_version(target) == 1 and dump(target) == before
        make_engine(target, migrate=True).close()
        assert user_version(target) == db.SCHEMA_VERSION == 6  # docs/72: v6 is current and dump(target) == before

    def test_backup_restore_round_trip(self, tmp_path):
        target = tmp_path / "live.db"
        backup = tmp_path / "backup.db"
        create_v1(target, "partial")
        src = sqlite3.connect(target)
        dst = sqlite3.connect(backup)
        src.backup(dst)
        src.close()
        dst.close()
        make_engine(target, migrate=True).close()
        assert user_version(target) == db.SCHEMA_VERSION == 6  # docs/72: v6 is current
        # Rollback = restore the whole consistent backup (never drop audit tables).
        target.unlink()
        for suffix in ("-wal", "-shm"):
            Path(str(target) + suffix).unlink(missing_ok=True)
        backup.rename(target)
        assert user_version(target) == 1
        v1_binary_open(target)
        before = dump(target)
        make_engine(target, migrate=True).close()
        assert dump(target) == before

    @pytest.mark.parametrize("damage", ["drop_trigger", "extra_table", "future_version", "foreign_v1"])
    def test_incompatible_schema_or_provenance_refuses_startup(self, tmp_path, damage):
        target = tmp_path / "damaged.db"
        if damage == "foreign_v1":
            conn = sqlite3.connect(target)
            conn.execute("CREATE TABLE sellers (x)")
            conn.execute("PRAGMA user_version = 1")
            conn.close()
        else:
            make_engine(target).close()
            conn = sqlite3.connect(target, isolation_level=None)
            if damage == "drop_trigger":
                conn.execute("DROP TRIGGER checkpoints_advance_requires_history_batch")
            elif damage == "extra_table":
                conn.execute("CREATE TABLE history_overrides (x)")
            else:
                conn.execute("PRAGMA user_version = 7")  # docs/72: 6 is now current; 7 is the future version
            conn.close()
        with pytest.raises(db.SchemaError):
            make_engine(target, migrate=damage == "foreign_v1")  # even an explicit migration refuses

    def test_v1_is_refused_unchanged_without_explicit_offline_migration(self, tmp_path):
        target = tmp_path / "implicit.db"
        create_v1(target, "partial")
        before = dump(target)
        with pytest.raises(db.SchemaError, match="migrate --backup-verified"):
            make_engine(target)
        assert user_version(target) == 1 and dump(target) == before
        env = {k: v for k, v in os.environ.items() if k != "DATABASE_PATH"}
        refused = subprocess.run([sys.executable, "-m", "app.cli", "migrate", "--database", str(target)],
                                 cwd=BACKEND, capture_output=True, timeout=60, env=env)
        assert refused.returncode != 0 and user_version(target) == 1
        missing = subprocess.run([sys.executable, "-m", "app.cli", "migrate", "--backup-verified", "--database",
                                  str(tmp_path / "absent.db")], cwd=BACKEND, capture_output=True, timeout=60, env=env)
        assert missing.returncode != 0 and not (tmp_path / "absent.db").exists()
        done = subprocess.run([sys.executable, "-m", "app.cli", "migrate", "--backup-verified", "--database",
                               str(target)], cwd=BACKEND, capture_output=True, timeout=60, env=env)
        assert done.returncode == 0, done.stderr.decode()[-2000:]
        assert user_version(target) == db.SCHEMA_VERSION == 6  # docs/72: v6 is current and dump(target) == before
        assert b"no evidence was backfilled" in done.stdout

    def test_legacy_boundary_starts_journal_after_declared_checkpoint(self, tmp_path):
        target = tmp_path / "after.db"
        create_v1(target, "provisioned")
        eng = make_engine(target, migrate=True)
        try:
            c = chain()
            c.payment(5, None)
            assert c.commit(eng)["status"] == "committed"
            assert count(eng, "history_dispositions") == 1
            [(origin,)] = raw(eng, "SELECT origin FROM legacy_audit_boundary")
            assert origin == "migrated_v1"
        finally:
            eng.close()


# Manager review: preserve M6A cancellation through engine assessment/commit.
@pytest.mark.parametrize("mode", ["stop", "deadline"])
@pytest.mark.parametrize("stage", ["assessment", "after_disposition", "after_checkpoint"])
def test_watcher_cancellation_inside_engine_leaves_whole_boundary_unchanged(engine, monkeypatch, mode, stage):
    mono = [100.0]
    client = MockChainClient()
    client.append_payment(WALLET, HALF, "TILL-23456789ABCD")
    poller = Watcher(engine, client, clock=engine.now, monotonic=lambda: mono[0], max_poll_seconds=10)

    def cancel():
        if mode == "stop":
            poller.request_stop()
        else:
            mono[0] += 11

    if stage == "assessment":
        original = journal.assess_row
        def assess(*args):
            result = original(*args)
            cancel()
            return result
        monkeypatch.setattr(journal, "assess_row", assess)
    else:
        engine._history_fault = lambda step: cancel() if step == stage else None
    before = journal_counts(engine)
    assert poller.poll_once()["status"] == "error"
    assert ("stopped" if mode == "stop" else "deadline") in poller.last_error
    assert engine.get_checkpoint(1) == Checkpoint(None, None)
    assert journal_counts(engine) == before


def test_evidence_fetch_time_is_distinct_from_engine_processing_time(engine):
    history_chain = chain()
    history_chain.payment(HALF, "TILL-23456789ABCD")
    fetched = "2026-11-23T07:59:59Z"
    source = replace(SOURCE, fetched_at=fetched)
    window = history_chain.window(Checkpoint(None, None), source=source)
    engine.commit_verified_history_batch(window)
    assert raw(engine, "SELECT first_fetched_at FROM history_evidence") == [(fetched,)]
    assert raw(engine, "SELECT committed_at FROM history_batches") == [("2026-11-23T08:00:00Z",)]
