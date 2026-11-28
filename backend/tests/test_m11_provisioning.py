"""M11 (docs/84): operator-approved provisioning of additional audited testnet merchants.

Real durable SQLite, the genuine merchant-A fixture rows and SYNTHETIC chains for every other receiver,
all served offline. No network, credentials, wallets, transfers or live services.
"""
from __future__ import annotations

import json
import os
import sqlite3
import stat
from pathlib import Path
from unittest.mock import patch

import pytest

from app import boundary, db, merchants, provision
from app.boundary import CaptureRefused
from app.merchants import MerchantError
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from boundary_support import HEAD_HASH, HEAD_LT
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import (START, WALLET_A, WALLET_B, WALLET_C, MultiChain, add_merchant, bootstrap, clock, dump,
                         raw, sha)

SEED_12 = "abandon ability able about above absent absorb abstract absurd abuse access accident"
PRIV_64 = "9f" * 32


@pytest.fixture
def live(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    return config, chain


def public_config(tmp_path, config) -> Path:
    path = tmp_path / "public.json"
    path.write_text(json.dumps({"TILL_MODE": "testnet-demo", "TON_NETWORK": "testnet",
                                "DATABASE_PATH": config.database_path,
                                "PUBLIC_BASE_URL": "https://checkout.example.org",
                                "ALLOWED_ORIGINS": "https://app.example.org",
                                "TILL_RECEIVER_ADDRESS": config.receiver_address,
                                "TILL_RECEIVER_OWNED": "true", "TILL_POLL_INTERVAL": "2"}))
    return path


# --------------------------------------------------------------------------- two phases

def test_plan_is_read_only_and_binds_receiver_head_plan_name_zone_and_state(live, tmp_path):
    config, chain = live
    before, listing = sha(config.database_path), sorted(os.listdir(tmp_path))
    plan = provision.plan_merchant(config, chain, "Noor  Bakery", WALLET_B, "Europe/London", clock=clock)
    assert sha(config.database_path) == before and sorted(os.listdir(tmp_path)) == listing
    approval = plan["approval"]
    assert approval["receiver"] == WALLET_B and approval["kind"] == "empty_account" and approval["head"] is None
    assert approval["display_name"] == "Noor Bakery" and approval["timezone"] == "Europe/London"
    assert approval["plan_digest"] == plan["capture"].plan_digest
    assert plan["confirmation"] == f"empty:{plan['approval_digest']}"
    assert plan["approval_digest"] == provision.approval_digest(approval)
    with OrderEngine(config.database_path) as engine, engine.transaction() as conn:
        assert approval["database_state"] == OrderEngine.merchant_state_digest(conn)
    # only the NEW receiver was read
    assert {account for account, _ in chain.calls} == {WALLET_A, WALLET_B}
    assert all(account == WALLET_B for account, _ in chain.calls[-2:])


def test_provision_commits_profile_boundary_checkpoint_and_credential_consistently(live, tmp_path):
    config, chain = live
    with OrderEngine(config.database_path) as engine:
        seller1 = {t: raw(config.database_path, f"SELECT * FROM {t} WHERE seller_id = 1")
                   for t in ("provisioning_boundary", "watcher_checkpoints", "merchant_profiles")}
    key_file = tmp_path / "noor.key"
    plan, result = add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London", key_file=str(key_file))
    merchant = result["merchant"]
    assert merchant["id"] == 2 and merchant["timezone"] == "Europe/London" and merchant["status"] == "active"
    assert result["merchant_key"] is None and stat.S_IMODE(key_file.stat().st_mode) == 0o600
    key = key_file.read_text().strip()
    assert merchants.is_key_shape(key)
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        assert engine.merchant_for_key_hash(merchants.key_hash(key)) == (2, "active")
        assert engine.get_checkpoint(2).tx_hash is None
        summary = engine.boundary_summary(2)
        assert summary["kind"] == "empty_account" and summary["plan_digest"] == plan["capture"].plan_digest
        assert engine.live_receiver_problem(2) is None
        assert engine.merchant(2)["wallet_address"] == WALLET_B
        assert engine.boundary_summary(1)["head_tx_lt"] == HEAD_LT
        assert engine.get_checkpoint(1).tx_hash == HEAD_HASH
    for table, rows in seller1.items():
        assert raw(config.database_path, f"SELECT * FROM {table} WHERE seller_id = 1") == rows
    # The released v3 guard is back, byte-identical, and still refuses raw live boundaries.
    with OrderEngine(config.database_path) as engine:
        assert raw(config.database_path, "SELECT sql FROM sqlite_master WHERE name = ?",
                   (OrderEngine.PRISTINE_TRIGGER,)) == [(engine._canonical_pristine_sql(),)]


def test_captured_head_merchant_excludes_all_pre_till_history(live):
    config, chain = live
    chain.pay(WALLET_C, 7_000, "TILL-AAAAAAAAAAAA")  # pre-Till credit: must never become a payment
    chain.pay(WALLET_C, 9_000, None)
    _, result = add_merchant(config, chain, "Cedar Cafe", WALLET_C, "Asia/Dubai")
    assert result["boundary"]["kind"] == "captured_head" and result["boundary"]["pre_boundary_rows"] == 2
    assert result["boundary"]["positive_credit_nano"] == "16000"
    assert merchants.is_key_shape(result["merchant_key"])
    assert raw(config.database_path, "SELECT count(*) FROM payments") == [(0,)]
    assert raw(config.database_path, "SELECT count(*) FROM pre_boundary_evidence e JOIN provisioning_boundary b "
                                     "ON b.id = e.boundary_id WHERE b.seller_id = 2") == [(2,)]
    head = chain.chains[WALLET_C][-1]["lt"]
    assert raw(config.database_path, "SELECT tx_lt FROM watcher_checkpoints WHERE seller_id = 2") == [(head,)]


def test_third_merchant_and_seller_one_compatibility(live):
    config, chain = live
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    add_merchant(config, chain, "Cedar Cafe", WALLET_C, "Asia/Tokyo")
    with OrderEngine(config.database_path) as engine:
        assert [m["id"] for m in engine.merchants()] == [1, 2, 3]
        assert [engine.live_receiver_problem(i) for i in (1, 2, 3)] == [None, None, None]
        assert engine.get_seller(1)["display_name"] == provision.TESTNET_SELLER_NAME
        assert engine.merchant_by_slug(engine.merchant(3)["onboarding_slug"]) == 3


# --------------------------------------------------------------------------- refusals before access

REFUSED_INPUTS = [
    ("Noor", SEED_12, "UTC", "seed_phrase_refused"),
    ("Noor", PRIV_64, "UTC", "private_key_refused"),
    ("Noor", "0x" + PRIV_64, "UTC", "private_key_refused"),
    (SEED_12, WALLET_B, "UTC", "seed_phrase_refused"),
    ("till_mk_" + "A" * 43, WALLET_B, "UTC", "private_key_refused"),
    ("Noor " + PRIV_64, WALLET_B, "UTC", "private_key_refused"),
    ("Noor", WALLET_B, "123456789:" + "A" * 35, "private_key_refused"),
    ("Noor", "not-a-wallet", "UTC", "invalid_wallet"),
    ("Noor", WALLET_B, "Mars/Olympus", "invalid_timezone"),
    ("", WALLET_B, "UTC", "invalid_display_name"),
    ("x" * 65, WALLET_B, "UTC", "invalid_display_name"),
    ("Noor", WALLET_A, "UTC", "wallet_in_use"),
    ("Noor", WALLET_A.upper().replace("0X", "0x"), "UTC", "wallet_in_use"),
]


@pytest.mark.parametrize("name,wallet,zone,code", REFUSED_INPUTS)
def test_invalid_secret_like_or_duplicate_inputs_refused_before_any_service_access(live, name, wallet, zone, code):
    config, chain = live
    chain.calls.clear()
    before = dump(config.database_path)
    for call in (lambda: provision.plan_merchant(config, chain, name, wallet, zone, clock=clock),
                 lambda: provision.provision_merchant(config, chain, name, wallet, zone, "empty:" + "0" * 64,
                                                      clock=clock)):
        with pytest.raises(MerchantError) as refused:
            call()
        assert refused.value.code == code
        for secret in (SEED_12, PRIV_64):
            assert secret not in str(refused.value)
    assert chain.calls == [] and dump(config.database_path) == before


def test_wallet_already_provisioned_for_another_merchant_is_refused(live):
    config, chain = live
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    chain.calls.clear()
    with pytest.raises(MerchantError) as refused:
        provision.plan_merchant(config, chain, "Other", WALLET_B, "UTC", clock=clock)
    assert refused.value.code == "wallet_in_use" and chain.calls == []


def test_mock_or_mismatched_databases_are_refused(tmp_path):
    from app.provision import provision_mock
    chain = MultiChain()
    (tmp_path / "live").mkdir()
    config = bootstrap(tmp_path / "live", chain)
    mock = tmp_path / "mock" / "live.db"
    mock.parent.mkdir()
    with OrderEngine(mock) as engine:
        provision_mock(engine)
    from dataclasses import replace
    mocked = replace(config, database_path=str(mock))
    with pytest.raises(CaptureRefused) as refused:
        provision.plan_merchant(mocked, chain, "Noor", WALLET_B, "UTC", clock=clock)
    assert refused.value.reason_code == "database_mismatch"
    missing = replace(config, database_path=str(tmp_path / "none.db"))
    with pytest.raises(CaptureRefused) as refused:
        provision.plan_merchant(missing, chain, "Noor", WALLET_B, "UTC", clock=clock)
    assert refused.value.reason_code == "database_missing" and not (tmp_path / "none.db").exists()
    from app.config import AppConfig
    with pytest.raises(ValueError, match="testnet-demo"):
        provision.plan_merchant(AppConfig(database_path=str(mock)), chain, "Noor", WALLET_B, "UTC", clock=clock)


def test_a_simulated_merchant_in_a_testnet_database_blocks_further_provisioning(live):
    config, chain = live
    with OrderEngine(config.database_path) as engine:
        engine.register_merchant("Sim", "0:" + "5" * 64, "UTC")  # engine seam: simulation_empty boundary
        assert engine.live_receiver_problem(2) == "boundary is simulated, not audited"
    with pytest.raises(CaptureRefused) as refused:
        provision.plan_merchant(config, chain, "Noor", WALLET_B, "UTC", clock=clock)
    assert refused.value.reason_code == "not_testnet"


# --------------------------------------------------------------------------- stale or unreviewed approvals

def _refused_untouched(config, call, code, *, key_file=None):
    before = dump(config.database_path)
    with pytest.raises((CaptureRefused, MerchantError)) as refused:
        call()
    assert getattr(refused.value, "reason_code", getattr(refused.value, "code", None)) == code
    assert dump(config.database_path) == before
    if key_file is not None:
        assert not Path(key_file).exists()
    assert not any(p.name.endswith(".lock") for p in Path(config.database_path).parent.iterdir())


def test_stale_or_unreviewed_approvals_leave_every_row_untouched(live, tmp_path):
    config, chain = live
    key = str(tmp_path / "k.key")
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London", clock=clock)
    good = plan["confirmation"]

    def provision_with(confirm=good, name="Noor Bakery", zone="Europe/London", wallet=WALLET_B):
        return lambda: provision.provision_merchant(config, chain, name, wallet, zone, confirm, clock=clock,
                                                    key_file=key)

    _refused_untouched(config, provision_with(confirm="not-a-confirmation"), "confirmation_invalid", key_file=key)
    _refused_untouched(config, provision_with(confirm="empty:" + "0" * 64), "plan_mismatch", key_file=key)
    _refused_untouched(config, provision_with(name="Noor Bakehouse"), "plan_mismatch", key_file=key)
    _refused_untouched(config, provision_with(zone="Europe/Paris"), "plan_mismatch", key_file=key)
    _refused_untouched(config, provision_with(wallet=WALLET_C), "plan_mismatch", key_file=key)
    chain.pay(WALLET_B, 5, None)  # the account moved after review
    _refused_untouched(config, provision_with(), "plan_mismatch", key_file=key)
    # A fresh review of the moved account, then another merchant lands first: the state binding refuses.
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London", clock=clock)
    add_merchant(config, chain, "Cedar Cafe", WALLET_C, "UTC")
    _refused_untouched(config, provision_with(confirm=plan["confirmation"]), "plan_mismatch", key_file=key)


def test_head_moving_during_commit_window_is_refused(live, tmp_path):
    config, chain = live
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London", clock=clock)

    def hook(step):
        if step == "recapture":
            chain.pay(WALLET_B, 5, None)

    _refused_untouched(config, lambda: provision.provision_merchant(
        config, chain, "Noor Bakery", WALLET_B, "Europe/London", plan["confirmation"], clock=clock, fault=hook,
        key_file=str(tmp_path / "k.key")), "head_moved", key_file=str(tmp_path / "k.key"))


class Injected(RuntimeError):
    pass


STEPS = ["lock", "recapture", "head_reread", "after_merchant_seller", "after_merchant_boundary",
         "after_merchant_evidence", "after_merchant_checkpoint", "before_merchant_commit"]


@pytest.mark.parametrize("step", STEPS)
def test_failed_provisioning_at_every_step_rolls_back_completely(live, tmp_path, step):
    config, chain = live
    chain.pay(WALLET_C, 7_000, None)  # captured_head: the evidence step runs
    plan = provision.plan_merchant(config, chain, "Cedar Cafe", WALLET_C, "UTC", clock=clock)
    key = tmp_path / "c.key"
    before = dump(config.database_path)

    def hook(name):
        if name == step:
            raise Injected(step)

    with pytest.raises(Injected):
        provision.provision_merchant(config, chain, "Cedar Cafe", WALLET_C, "UTC", plan["confirmation"],
                                     clock=clock, key_file=str(key), fault=hook)
    assert dump(config.database_path) == before and not key.exists()
    assert raw(config.database_path, "PRAGMA integrity_check") == [("ok",)]
    # Nothing half-done blocks the approved retry, and the retry is complete.
    result = provision.provision_merchant(config, chain, "Cedar Cafe", WALLET_C, "UTC", plan["confirmation"],
                                          clock=clock, key_file=str(key))
    assert result["merchant"]["id"] == 2 and key.exists()
    with OrderEngine(config.database_path) as engine:
        assert engine.live_receiver_problem(2) is None


def test_commit_failure_after_the_boundary_insert_still_restores_the_guard(live):
    config, chain = live
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", clock=clock)
    capture = plan["capture"]
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        with engine.transaction() as conn:
            state = OrderEngine.merchant_state_digest(conn)
        before = dump(config.database_path)
        with patch.object(OrderEngine, "_insert_boundary", side_effect=sqlite3.IntegrityError("synthetic")):
            with pytest.raises(Exception, match="schema_guard"):
                engine.provision_additional_merchant("Noor Bakery", "UTC", capture, capture.plan_digest,
                                                     expected_state=state)
        assert dump(config.database_path) == before
        assert engine.provision_additional_merchant("Noor Bakery", "UTC", capture, capture.plan_digest,
                                                    expected_state=state)["merchant"]["id"] == 2


def test_engine_refuses_simulation_or_unacknowledged_captures(live):
    config, chain = live
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", clock=clock)
    capture = plan["capture"]
    with OrderEngine(config.database_path) as engine:
        with engine.transaction() as conn:
            state = OrderEngine.merchant_state_digest(conn)
        with pytest.raises(Exception, match="plan_mismatch"):
            engine.provision_additional_merchant("Noor", "UTC", capture, "0" * 64, expected_state=state)
        with pytest.raises(Exception, match="state_changed"):
            engine.provision_additional_merchant("Noor", "UTC", capture, capture.plan_digest, expected_state="0" * 64)
        with pytest.raises(Exception, match="BoundaryCapture"):
            engine.provision_additional_merchant("Noor", "UTC", object(), capture.plan_digest, expected_state=state)
        with pytest.raises(MerchantError):
            engine.provision_additional_merchant(SEED_12, "UTC", capture, capture.plan_digest, expected_state=state)
    assert raw(config.database_path, "SELECT count(*) FROM sellers") == [(1,)]


# --------------------------------------------------------------------------- schema guards stay in force

def test_raw_live_boundaries_outside_the_operator_path_are_still_refused(live):
    config, chain = live
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC")
    conn = sqlite3.connect(config.database_path)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        conn.execute("INSERT INTO sellers (id, display_name, network, wallet_address, created_at) "
                     "VALUES (9, 'Raw', 'testnet', ?, '2026-11-27T21:00:00Z')", (WALLET_C,))
        row = conn.execute("SELECT * FROM provisioning_boundary WHERE seller_id = 2").fetchone()
        columns = [d[1] for d in conn.execute("PRAGMA table_info(provisioning_boundary)")][1:]
        values = dict(zip([d[1] for d in conn.execute("PRAGMA table_info(provisioning_boundary)")], row))
        values.update(seller_id=9, receiving_account=WALLET_C, boundary_digest="e" * 64)
        with pytest.raises(sqlite3.IntegrityError, match="pristine"):
            conn.execute(f"INSERT INTO provisioning_boundary ({', '.join(columns)}) "
                         f"VALUES ({', '.join('?' * len(columns))})", [values[c] for c in columns])
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE provisioning_boundary SET receiving_account = ? WHERE seller_id = 2", (WALLET_C,))
        with pytest.raises(sqlite3.IntegrityError, match="immutable"):
            conn.execute("UPDATE sellers SET wallet_address = ? WHERE id = 2", (WALLET_C,))
    finally:
        conn.close()


def test_a_tampered_pristine_guard_refuses_provisioning(live):
    config, chain = live
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", clock=clock)
    with OrderEngine(config.database_path) as engine:
        with engine.transaction() as conn:
            state = OrderEngine.merchant_state_digest(conn)
        with patch.object(OrderEngine, "_canonical_pristine_sql", return_value="CREATE TRIGGER other"):
            with pytest.raises(Exception, match="schema_guard"):
                engine.provision_additional_merchant("Noor", "UTC", plan["capture"], plan["capture"].plan_digest,
                                                     expected_state=state)
    assert raw(config.database_path, "SELECT count(*) FROM sellers") == [(1,)]


# --------------------------------------------------------------------------- operator CLI

def test_operator_cli_plan_then_confirmed_provision(live, tmp_path, capsys):
    from app.live import main
    config, chain = live
    public = public_config(tmp_path, config)
    args = ["--config", str(public), "--name", "Noor Bakery", "--wallet", WALLET_B, "--timezone", "Europe/London"]
    before = sha(config.database_path)
    with patch("app.watcher.ToncenterClient", return_value=chain), patch("app.live.secret_file") as secret:
        assert main(["merchant-plan", *args]) == 2  # authorization gate before any file
        assert "authorize-live-services" in capsys.readouterr().err
        assert main(["merchant-provision", *args, "--authorize-live-services"]) == 2
        assert "confirm-merchant" in capsys.readouterr().err
        chain.calls.clear()
        assert main(["merchant-plan", "--config", str(public), "--name", "Noor", "--wallet", SEED_12,
                     "--timezone", "UTC", "--authorize-live-services"]) == 2
        err = capsys.readouterr().err
        assert "seed_phrase_refused" in err and "abandon" not in err and chain.calls == []
        assert main(["merchant-plan", "--config", str(public), "--name", "Noor", "--wallet", WALLET_A,
                     "--timezone", "UTC", "--authorize-live-services"]) == 2
        assert "wallet_in_use" in capsys.readouterr().err and chain.calls == []
        assert main(["merchant-plan", *args, "--authorize-live-services"]) == 0
        out = capsys.readouterr().out
        assert sha(config.database_path) == before
        confirm = out.rsplit("--confirm-merchant ", 1)[1].strip()
        assert "Noor Bakery (Europe/London)" in out and "boundary kind: empty_account" in out
        assert main(["merchant-provision", *args, "--authorize-live-services", "--confirm-merchant",
                     "empty:" + "0" * 64]) == 2
        assert "plan_mismatch" in capsys.readouterr().err and sha(config.database_path) == before
        key = tmp_path / "noor.key"
        assert main(["merchant-provision", *args, "--authorize-live-services", "--confirm-merchant", confirm,
                     "--key-file", str(key)]) == 0
        out = capsys.readouterr().out
        assert "TESTNET merchant 2 provisioned" in out and "till_mk_" not in out and key.exists()
        assert main(["merchants", "--config", str(public)]) == 0
        listing = capsys.readouterr().out
        assert "Noor Bakery" in listing and "audited" in listing and "till_mk_" not in listing
        assert main(["pair", "--config", str(public), "--merchant", "2"]) == 0
        assert "merchant 2" in capsys.readouterr().out
        assert main(["merchant-key", "--config", str(public), "--merchant", "2", "--key-file", str(key)]) == 2
        assert main(["suspend", "--config", str(public), "--merchant", "2"]) == 0
        assert "suspended" in capsys.readouterr().out
        assert main(["activate", "--config", str(public), "--merchant", "2"]) == 0
        assert main(["revoke", "--config", str(public), "--merchant", "2"]) == 0
        secret.assert_not_called()  # no credential file was ever read


def test_cli_and_provisioning_accept_no_spending_authority():
    from app import live
    for module in (live, provision):
        text = Path(module.__file__).read_text()
        for forbidden in ("--seed", "--mnemonic", "--private-key", "--secret-key", "send_boc", "sendBoc"):
            assert forbidden not in text
