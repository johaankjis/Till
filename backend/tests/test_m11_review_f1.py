"""M11 review F-1 (docs/84): one receiver-evidence rule for EVERY testnet seller, seller 1 included.

A testnet database whose seller 1 holds the configured receiver but only a ``simulation_empty``
boundary (initialized outside the audited provisioning path) must not be polled, must not charge, gets no
pairing code or console key, and reports ``ready: false``. The genuine migrated M6C legacy disclosure of
seller 1 keeps serving. Offline: genuine merchant-A rows and SYNTHETIC chains, temporary files only.
"""
from __future__ import annotations

import pytest

from app import provision
from app.boundary import CaptureRefused
from app.contracts import Checkpoint
from app.orders import ManualClock, OrderEngine
from boundary_support import live_config_for
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import START, WALLET_A, WALLET_B, MultiChain, add_merchant, bootstrap, clock
from test_m11_provisioning import public_config
from test_m11_audit_repairs import build_legacy_testnet
from test_m11_routing import receive, running

GRAM = 1_000_000_000


def unverified_seller_one(tmp_path):
    """Seller 1 = the configured receiver with a simulation_empty boundary (never audited)."""
    config = live_config_for(tmp_path)
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        engine.provision_seller(provision.TESTNET_SELLER_NAME, WALLET_A)
        engine.initialize_checkpoint(1, Checkpoint(None, None))  # records simulation_empty
        engine.upsert_customer(1, 7001, 7001, "alex")
        assert engine.receiver_audit_state(1) == engine.UNVERIFIED
        assert engine.boundary_summary(1)["kind"] == "simulation_empty"
    return config


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def test_unverified_seller_one_is_not_polled_cannot_charge_and_is_not_ready(tmp_path):
    config = unverified_seller_one(tmp_path)
    chain = MultiChain()
    with running(config, chain) as live:
        rt = live.rt
        assert rt.watches == {} and set(rt.refused) == {1}
        assert rt.primary_seller == 1 and rt.watcher_status == "error"
        assert live.poll() is False
        assert WALLET_A not in chain.accounts_read()  # never polled
        assert rt.watcher_diagnostics(1)["blocked"] == "receiver_unverified"
        token = live.pair(1)["session_token"]  # an existing session can still read, never charge
        ws, snapshot = live.ws(token)
        assert snapshot["watcher"]["status"] == "error"
        ws.send_json({"type": "prepare_charge", "customer_id": 7001, "amount_nano": str(GRAM)})
        assert "Watcher unavailable" in receive(ws, "error")["message"]
        ws.send_json({"type": "confirm", "draft_id": "forged-draft-id"})
        assert receive(ws, "error")["type"] == "error"
        with rt.engine.transaction() as conn:
            assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
        report = live.client.get("/seller/readiness", headers=auth(token)).json()
        assert report["ready"] is False
        assert report["providers"]["payments"]["configured"] is False
        blocking = [r["id"] for r in report["requirements"] if r["blocking"]]
        assert "receiver_unverified" in blocking


def test_unverified_seller_one_gets_no_credentials_from_the_operator_cli(tmp_path, capsys):
    from app.live import main
    config = unverified_seller_one(tmp_path)
    public = public_config(tmp_path, config)
    key_file = tmp_path / "one.key"
    for args in (["pair"], ["pair", "--merchant", "1"], ["merchant-key", "--merchant", "1"],
                 ["merchant-key", "--merchant", "1", "--key-file", str(key_file)]):
        assert main([args[0], "--config", str(public), *args[1:]]) == 2, args
        assert "BLOCKED" in capsys.readouterr().err
    assert not key_file.exists()
    with OrderEngine(config.database_path) as engine, engine.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM pairing_codes").fetchone()[0] == 0
        assert conn.execute("SELECT count(*) FROM merchant_credentials").fetchone()[0] == 0
    # Safety actions stay available, and the listing is truthful.
    assert main(["revoke", "--config", str(public)]) == 0
    assert main(["suspend", "--config", str(public), "--merchant", "1"]) == 0
    assert main(["activate", "--config", str(public), "--merchant", "1"]) == 0
    capsys.readouterr()
    assert main(["merchants", "--config", str(public)]) == 0
    assert "\tUNVERIFIED\t" in capsys.readouterr().out


def test_unverified_seller_one_blocks_additional_merchants(tmp_path):
    config = unverified_seller_one(tmp_path)
    with pytest.raises(CaptureRefused) as refused:
        provision.plan_merchant(config, MultiChain(), "Noor Bakery", WALLET_B, "UTC", clock=clock)
    assert refused.value.reason_code == "not_testnet"


def test_legacy_unattested_seller_one_still_serves_pairs_and_charges(tmp_path, capsys):
    from app.live import main
    config = build_legacy_testnet(tmp_path)
    chain = MultiChain()
    public = public_config(tmp_path, config)
    assert main(["pair", "--config", str(public)]) == 0
    assert "pairing code" in capsys.readouterr().out
    assert main(["merchant-key", "--config", str(public), "--merchant", "1", "--key-file",
                 str(tmp_path / "one.key")]) == 0
    with running(config, chain) as live:
        rt = live.rt
        assert sorted(rt.watches) == [1] and rt.refused == {}
        assert live.poll() is True and rt.watcher_status_for(1) == "healthy"
        rt.engine.upsert_customer(1, 7001, 7001, "alex")
        token = live.pair(1)["session_token"]
        ws, _ = live.ws(token)
        ws.send_json({"type": "prepare_charge", "customer_id": 7001, "amount_nano": str(GRAM)})
        draft = receive(ws, "confirm")
        ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
        receive(ws, "snapshot")
        with rt.engine.transaction() as conn:
            [code] = [r[0] for r in conn.execute("SELECT code FROM orders WHERE seller_id = 1")]
        chain.pay(WALLET_A, GRAM, code)
        assert live.poll() is True and rt.engine.get_order(code)["status"] == "paid"
        report = live.client.get("/seller/readiness", headers=auth(token)).json()
        assert report["ready"] is True and report["providers"]["payments"]["configured"] is True
        assert "receiver_unverified" not in [r["id"] for r in report["requirements"]]


def test_audited_merchants_stay_ready_and_ready_matches_payments_configured(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC")
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        engine.register_merchant("Sim Shop", "0:" + "c" * 64, "UTC")
    with running(config, chain) as live:
        assert live.poll() is True
        for sid in (1, 2, 3):
            token = live.pair(sid)["session_token"]
            report = live.client.get("/seller/readiness", headers=auth(token)).json()
            configured = report["providers"]["payments"]["configured"]
            assert configured is (sid != 3)
            assert report["ready"] == (configured and not any(r["blocking"] for r in report["requirements"]))
            assert report["ready"] is (sid != 3)


def test_ready_follows_payments_configured_even_while_the_watcher_is_healthy(tmp_path):
    """Defence in depth: if the per-merchant receiver facts say unverified, ``ready`` is false regardless of
    the (healthy) watcher requirement computed earlier from the configuration."""
    from unittest.mock import patch
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC")
    with running(config, chain) as live:
        assert live.poll() is True and live.rt.watcher_status_for(2) == "healthy"
        token = live.pair(2)["session_token"]
        assert live.client.get("/seller/readiness", headers=auth(token)).json()["ready"] is True
        with patch.object(OrderEngine, "receiver_audit_state", return_value=OrderEngine.UNVERIFIED):
            report = live.client.get("/seller/readiness", headers=auth(token)).json()
        assert report["providers"]["watcher"]["status"] == "healthy"
        assert report["providers"]["payments"]["configured"] is False and report["ready"] is False
