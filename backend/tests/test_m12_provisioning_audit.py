"""M12 (docs/88 §3.A): the persistent, append-only provisioning audit (schema v7).

Operator commands run through the real ``app.live`` CLI with the offline ``MultiChain`` standing in for the
testnet provider (genuine merchant-A rows, SYNTHETIC other receivers). Temporary files only; no network,
credentials, wallets or transfers.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from unittest.mock import patch

import pytest

from app import db, merchants, provision, provisioning_audit
from app.orders import ManualClock, OrderEngine
from boundary_support import HEAD_HASH, HEAD_LT, live_config_for
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import START, WALLET_A, WALLET_B, MultiChain, add_merchant, bootstrap, clock, dump, raw
from test_m11_provisioning import public_config
from test_m11_review_f1 import unverified_seller_one

SECRETISH = ("till_mk_", "key_hash")


def audit_rows(path):
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        return provisioning_audit.list_records(conn)
    finally:
        conn.close()


def all_text(path) -> str:
    """Every value of every row of the provisioning audit, as text."""
    return json.dumps(audit_rows(path))


def key_hashes(path):
    return [r[0] for r in raw(path, "SELECT key_hash FROM merchant_credentials")]


def cli(*args):
    from app.live import main
    return main(list(args))


@pytest.fixture
def operator(tmp_path, capsys):
    """Bootstrap merchant A through ``provision-plan`` + ``provision`` (the real CLI), offline."""
    chain = MultiChain()
    config = live_config_for(tmp_path)
    public = public_config(tmp_path, config)
    with patch("app.watcher.ToncenterClient", return_value=chain):
        assert cli("provision-plan", "--config", str(public), "--authorize-live-services") == 0
        confirm = capsys.readouterr().out.rsplit("--confirm-boundary ", 1)[1].strip()
        assert cli("provision", "--config", str(public), "--authorize-live-services", "--confirm-boundary",
                   confirm) == 0
        capsys.readouterr()
    return config, chain, public


def test_bootstrap_provision_is_audited_with_plan_head_and_config_provenance(operator, monkeypatch):
    config, chain, public = operator
    [row] = audit_rows(config.database_path)
    boundary_row = raw(config.database_path, "SELECT plan_digest, head_tx_lt, head_tx_hash, kind "
                                              "FROM provisioning_boundary WHERE seller_id = 1")[0]
    assert (row["id"], row["action"], row["seller_id"], row["network"], row["receiving_account"]) == \
        (1, "provision", 1, "testnet", WALLET_A)
    assert row["verification"] == "audited"
    assert (row["plan_digest"], row["head_tx_lt"], row["head_tx_hash"], row["boundary_kind"]) == boundary_row
    assert (row["head_tx_lt"], row["head_tx_hash"]) == (HEAD_LT, HEAD_HASH)
    assert row["config_sha256"] == hashlib.sha256(public.read_bytes()).hexdigest()
    assert row["config_network"] == "testnet"
    assert row["operator_flags"] == ["--authorize-live-services", "--confirm-boundary"]
    assert row["prev_digest"] == provisioning_audit.GENESIS and row["rule_version"] == provisioning_audit.RULE_VERSION
    assert row["app_commit"] is None or len(row["app_commit"]) in range(7, 41)


def test_every_operator_outcome_is_audited_in_order_and_nothing_secret_is_stored(operator, tmp_path, capsys):
    config, chain, public = operator
    args = ["--config", str(public), "--name", "Noor Bakery", "--wallet", WALLET_B, "--timezone", "Europe/London",
            "--authorize-live-services"]
    with patch("app.watcher.ToncenterClient", return_value=chain), patch("app.live.secret_file") as secret:
        assert cli("merchant-plan", *args) == 0
        confirm = capsys.readouterr().out.rsplit("--confirm-merchant ", 1)[1].strip()
        approval_digest = confirm.split(":", 1)[1]
        assert len(audit_rows(config.database_path)) == 1  # the plan is read-only: nothing recorded
        key = tmp_path / "noor.key"
        assert cli("merchant-provision", *args, "--confirm-merchant", confirm, "--key-file", str(key)) == 0
        assert "Provisioning audit recorded" in capsys.readouterr().out
        rotated = tmp_path / "noor-2.key"
        assert cli("merchant-key", "--config", str(public), "--merchant", "2", "--key-file", str(rotated)) == 0
        assert cli("suspend", "--config", str(public), "--merchant", "2") == 0
        assert cli("activate", "--config", str(public), "--merchant", "2") == 0
        assert cli("merchant-key", "--config", str(public), "--merchant", "1") == 0  # printed once
        printed = capsys.readouterr().out
        secret.assert_not_called()
    rows = audit_rows(config.database_path)
    assert [(r["id"], r["action"], r["seller_id"], r["verification"]) for r in rows] == [
        (1, "provision", 1, "audited"), (2, "merchant-provision", 2, "audited"), (3, "merchant-key", 2, "audited"),
        (4, "suspend", 2, "audited"), (5, "activate", 2, "audited"), (6, "merchant-key", 1, "audited")]
    provisioned = rows[1]
    assert provisioned["approval_digest"] == approval_digest and provisioned["receiving_account"] == WALLET_B
    assert provisioned["boundary_kind"] == "empty_account" and provisioned["head_tx_lt"] is None
    assert provisioned["operator_flags"] == ["--authorize-live-services", "--confirm-merchant", "--key-file",
                                             "--name", "--timezone", "--wallet"]
    assert rows[2]["operator_flags"] == ["--key-file", "--merchant"]
    assert [r["prev_digest"] for r in rows[1:]] == [r["record_digest"] for r in rows[:-1]]
    # Never a secret, key, token or key hash; no customer data.
    text = all_text(config.database_path)
    for value in [key.read_text().strip(), rotated.read_text().strip(), *key_hashes(config.database_path)]:
        assert value not in text
    printed_key = printed.rsplit("Till stores only its hash):", 1)[1].split()[0]
    assert printed_key.startswith("till_mk_") and printed_key not in text
    assert merchants.key_hash(printed_key) not in text
    assert not any(marker in text for marker in SECRETISH)
    # The listing command shows the rows and nothing secret.
    assert cli("audit", "--config", str(public)) == 0
    listing = capsys.readouterr().out
    assert listing.count("\n") == 7 and "merchant-provision" in listing and "till_mk_" not in listing
    assert cli("audit", "--config", str(public), "--merchant", "2") == 0
    assert capsys.readouterr().out.count("\n") == 5


def test_refusals_follow_the_documented_choice(operator, tmp_path, capsys):
    config, chain, public = operator
    args = ["--config", str(public), "--name", "Noor Bakery", "--wallet", WALLET_B, "--timezone", "UTC",
            "--authorize-live-services"]
    before = dump(config.database_path)
    with patch("app.watcher.ToncenterClient", return_value=chain):
        # A refused merchant-provision leaves every row untouched (M11 guarantee): no audit row either.
        assert cli("merchant-provision", *args, "--confirm-merchant", "empty:" + "0" * 64) == 2
        assert "plan_mismatch" in capsys.readouterr().err
    assert dump(config.database_path) == before
    # A refused key rotation for an UNVERIFIED receiver is recorded (database verified, open read-write).
    (tmp_path / "unverified").mkdir()
    unverified = unverified_seller_one(tmp_path / "unverified")
    public_u = public_config(tmp_path / "unverified", unverified)
    assert cli("merchant-key", "--config", str(public_u), "--merchant", "1") == 2
    assert "BLOCKED" in capsys.readouterr().err
    [row] = audit_rows(unverified.database_path)
    assert (row["action"], row["verification"], row["seller_id"]) == ("merchant-key", "refused:receiver_unverified", 1)
    assert raw(unverified.database_path, "SELECT count(*) FROM merchant_credentials") == [(0,)]
    # The safety actions stay available and are recorded with the truthful state.
    assert cli("suspend", "--config", str(public_u), "--merchant", "1") == 0
    assert [r["verification"] for r in audit_rows(unverified.database_path)] == \
        ["refused:receiver_unverified", "unverified"]


def test_the_audit_row_commits_or_rolls_back_with_its_change(operator):
    config, _, _ = operator
    context = provisioning_audit.OperatorContext(action="suspend", config_network="testnet")
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        def boom(stage):
            if stage == "after_provisioning_audit":
                raise RuntimeError("crash after the audit insert")
        engine._history_fault = boom
        with pytest.raises(RuntimeError):
            engine.set_merchant_status(1, "suspended", audit=context)
        engine._history_fault = None
        assert engine.merchant(1)["status"] == "active"
        assert len(engine.provisioning_audit()) == 1
        # An audit row that cannot be written refuses the change itself.
        with patch.object(provisioning_audit, "append", side_effect=sqlite3.IntegrityError("forced")):
            with pytest.raises(sqlite3.IntegrityError):
                engine.set_merchant_status(1, "suspended", audit=context)
        assert engine.merchant(1)["status"] == "active"
        # Engine calls without an operator context (tests, HTTP paths) record nothing.
        engine.set_merchant_status(1, "suspended")
        engine.set_merchant_status(1, "active")
        assert len(engine.provisioning_audit()) == 1


def test_a_failed_merchant_provision_leaves_no_audit_row(operator, tmp_path):
    config, chain, _ = operator
    context = provisioning_audit.OperatorContext(action="merchant-provision", config_network="testnet")
    before = dump(config.database_path)

    def fault(step):
        if step == "before_merchant_commit":
            raise RuntimeError("crash before commit")
    plan = provision.plan_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", clock=clock)
    with pytest.raises(RuntimeError):
        provision.provision_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", plan["confirmation"], clock=clock,
                                     fault=fault, audit=context)
    assert dump(config.database_path) == before
    result = provision.provision_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC", plan["confirmation"],
                                          clock=clock, audit=context)
    rows = audit_rows(config.database_path)
    assert [r["action"] for r in rows] == ["provision", "merchant-provision"]
    assert rows[1]["approval_digest"] == plan["approval_digest"] and result["merchant"]["id"] == 2


@pytest.mark.parametrize("sql", [
    "UPDATE provisioning_audit SET verification = 'audited' WHERE id = 1",
    "DELETE FROM provisioning_audit",
    "INSERT INTO provisioning_audit SELECT id + 1, recorded_at, action, seller_id, network, receiving_account, "
    "verification, boundary_kind, plan_digest, approval_digest, head_tx_lt, head_tx_hash, config_sha256, "
    "config_network, app_commit, operator_flags, rule_version, source_version, prev_digest, "
    "'1111111111111111111111111111111111111111111111111111111111111111' FROM provisioning_audit WHERE id = 1",
])
def test_the_audit_is_append_only_in_sql(operator, sql):
    config, _, _ = operator
    conn = sqlite3.connect(config.database_path)
    try:
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(sql)
    finally:
        conn.close()


@pytest.mark.parametrize("tamper", ["edit", "delete", "unlinked"])
def test_a_tampered_audit_refuses_startup(operator, tamper):
    config, _, _ = operator
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        engine.set_merchant_status(1, "suspended", audit=provisioning_audit.OperatorContext(action="suspend"))
    conn = sqlite3.connect(config.database_path, isolation_level=None)
    triggers = conn.execute("SELECT name, sql FROM sqlite_master WHERE type = 'trigger' "
                            "AND tbl_name = 'provisioning_audit'").fetchall()
    for name, _ in triggers:
        conn.execute(f"DROP TRIGGER {name}")
    if tamper == "edit":
        conn.execute("UPDATE provisioning_audit SET verification = 'legacy_unattested' WHERE id = 1")
    elif tamper == "delete":
        conn.execute("DELETE FROM provisioning_audit WHERE id = 1")
    else:
        conn.execute("UPDATE provisioning_audit SET prev_digest = '" + "a" * 64 + "' WHERE id = 2")
    for _, text in triggers:
        conn.execute(text)
    conn.close()
    with pytest.raises(db.SchemaError, match="provisioning audit does not verify"):
        OrderEngine(config.database_path)


def test_operator_context_refuses_values_that_could_carry_secrets():
    with pytest.raises(ValueError):
        provisioning_audit.OperatorContext(action="merchant-key", operator_flags=("--telegram-token-file",))
    with pytest.raises(ValueError):
        provisioning_audit.OperatorContext(action="merchant-key", config_sha256="not-a-digest")
    with pytest.raises(ValueError):
        provisioning_audit.OperatorContext(action="pair")
    assert provisioning_audit.flags_from_argv(
        ["merchant-key", "--config", "c.json", "--key-file=/secret/x", "--merchant", "2", "--telegram-token-file",
         "t"]) == ("--key-file", "--merchant")
    with pytest.raises(ValueError):
        provisioning_audit.refused("Has Spaces")


def test_app_commit_provenance(monkeypatch, tmp_path):
    monkeypatch.setenv("TILL_APP_COMMIT", "ABCDEF1234567")
    assert provisioning_audit.resolve_app_commit() == "abcdef1234567"
    monkeypatch.setenv("TILL_APP_COMMIT", "not hex; rm -rf")
    assert provisioning_audit.resolve_app_commit() is None
    monkeypatch.delenv("TILL_APP_COMMIT")
    repo = tmp_path / "checkout"
    (repo / ".git" / "refs" / "heads").mkdir(parents=True)
    (repo / ".git" / "HEAD").write_text("ref: refs/heads/main\n")
    (repo / ".git" / "refs" / "heads" / "main").write_text("1" * 40 + "\n")
    (repo / "backend" / "app").mkdir(parents=True)
    assert provisioning_audit.resolve_app_commit(repo / "backend" / "app" / "x.py") == "1" * 40
    (repo / ".git" / "HEAD").write_text("2" * 40 + "\n")
    assert provisioning_audit.resolve_app_commit(repo / "backend" / "app" / "x.py") == "2" * 40
    (repo / ".git" / "HEAD").write_text("garbage\n")
    assert provisioning_audit.resolve_app_commit(repo / "backend" / "app" / "x.py") is None


def test_merchant_provision_through_the_m11_helpers_still_records_nothing_without_a_context(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "UTC")
    assert audit_rows(config.database_path) == []
