"""M12 (docs/88 §2.1, §3.C): late-payment correctness, replay safety and ``order_detail.exceptions``.

Observation 3 (docs/87 §2): "three late-payment records for one expired order". These tests show, offline
and with SYNTHETIC events only, that

* every ``POST /demo/transactions`` (the developer LATE button and the manual mock form both call it)
  fabricates a NEW mock transfer with a new logical time and hash, so N clicks give N distinct late rows;
* repeated deliveries of ONE transfer (re-poll, restart/replay of the persisted mock chain, the same
  observation submitted twice, in-batch repeats, a provider listing that repeats a row) give ONE row;
* an expired order is never reopened by late payments, and late / after-paid / excess amounts never
  enter ``today`` or Ask Till sales;
* ``order_detail.exceptions`` is exactly the docs/88 §2.1 shape, merchant-scoped and read-only.

Temporary SQLite files, the mock chain, synthetic testnet chains; no network, keys or transfers.
"""
from __future__ import annotations

import copy
import sqlite3
from contextlib import contextmanager
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient

from app import merchants
from app.auth import Auth
from app.contracts import PaymentObservation
from app.main import create_app
from app.orders import DEFAULT_TTL_SECONDS, ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.provision import provision_mock
from app.watcher import Watcher
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import START, WALLET_B, MultiChain, add_merchant, bootstrap
from test_m11_routing import FORMAT, receive

GRAM = 1_000_000_000
EXCEPTION_KEYS = {"requested_nano", "applied_nano", "extra_nano", "late_nano", "late_count", "after_paid_nano",
                  "after_paid_count", "payments", "truncated"}
PAYMENT_KEYS = {"kind", "amount_nano", "chain_time", "observed_at", "tx_ref"}


def auth(token):
    return {"Authorization": f"Bearer {token}"}


def content(path) -> dict:
    conn = sqlite3.connect(path)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                             "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        return {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}
    finally:
        conn.close()


@contextmanager
def mock_app(tmp_path, clock=None):
    clock = clock or ManualClock(START)
    database = tmp_path / "m12-late.db"
    if not database.exists():
        with OrderEngine(database, clock=clock) as engine:
            provision_mock(engine)
            engine.upsert_customer(1, 1003, 1003, "bob")
    with OrderEngine(database, clock=clock) as engine:
        code = Auth(engine).issue_pairing_code()
    app = create_app(database_path=str(database), clock=clock, poll_interval=3600)
    with TestClient(app) as client:
        token = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        yield client, app.state.runtime, token, clock, database


def demo_pay(client, token, code, amount):
    response = client.post("/demo/transactions", json={"code": code, "amount_nano": str(amount)}, headers=auth(token))
    assert response.status_code == 200, response.text
    return response.json()


def ws_connect(client, token):
    manager = client.websocket_connect("/ws")
    socket = manager.__enter__()
    socket.send_json({"type": "authenticate", "token": token})
    assert receive(socket, "snapshot")["type"] == "snapshot"
    return manager, socket


def ask_today(socket):
    socket.send_json({"type": "listen_start", "simulation": True, "audio_format": FORMAT,
                      "simulation_text": "How much did I make today?", "assistant": True})
    socket.send_json({"type": "listen_stop"})
    for _ in range(40):
        frame = socket.receive_json()
        if frame["type"] == "assistant_answer":
            assert frame["query"] == "TODAY_SALES"
            return frame["lines"]
        assert frame["type"] != "error", frame
    raise AssertionError("no Ask Till answer")


def get_detail(socket, code):
    socket.send_json({"type": "get_order", "code": code})
    return receive(socket, "order_detail")


# =========================================================================== observation 3: the cause

def test_each_demo_transaction_is_a_new_distinct_transfer_three_clicks_give_three_late_rows(tmp_path):
    """The developer LATE button posts /demo/transactions once per click; each post fabricates a NEW mock
    transfer (next logical time, new hash). Three clicks on one expired order = three distinct late rows.
    The order stays expired and no sales total moves."""
    with mock_app(tmp_path) as (client, rt, token, clock, database):
        order = rt.engine.create_order(1, 1003, "bob", 2 * GRAM, "m12-obs3")
        clock.advance(seconds=DEFAULT_TTL_SECONDS + 1)
        rt.engine.expire_orders()
        assert rt.engine.get_order(order["code"])["status"] == "expired"
        manager, socket = ws_connect(client, token)
        try:
            sales_before = ask_today(socket)
            today_before = rt.engine.today(1)
            for click in range(3):
                result = demo_pay(client, token, order["code"], 2 * GRAM)
                assert result["order"]["status"] == "expired"  # never reopened
                clock.advance(seconds=1)
            rows = rt.engine.list_payments(1)
            assert [r["classification"] for r in rows] == ["late", "late", "late"]
            assert len({r["tx_hash"] for r in rows}) == 3 and len({r["tx_lt"] for r in rows}) == 3
            assert [int(r["tx_lt"]) for r in rows] == sorted(int(r["tx_lt"]) for r in rows)
            assert all(r["order_code"] is None and r["referenced_code"] == order["code"] for r in rows)
            # The three "late-payment records" the operator saw are these three problems.
            late = [p for p in rt.snapshot(1)["problems"] if p["kind"] == "late"]
            assert len(late) == 3 and {p["referenced_code"] for p in late} == {order["code"]}
            assert rt.engine.get_order(order["code"])["status"] == "expired"
            assert rt.engine.today(1) == today_before and today_before["count"] == 0
            assert ask_today(socket) == sales_before
            detail = get_detail(socket, order["code"])
            exceptions = detail["exceptions"]
            assert detail["order"]["status"] == "expired" and detail["reconciliation"] == {"kind": "standard"}
            assert (exceptions["late_count"], exceptions["late_nano"], exceptions["applied_nano"]) == \
                (3, str(6 * GRAM), "0")
            assert [p["tx_ref"] for p in exceptions["payments"]] == [r["tx_hash"][-8:] for r in rows]
        finally:
            manager.__exit__(None, None, None)


def test_replay_restart_and_repoll_of_the_same_transfers_add_no_row(tmp_path):
    """Re-polling the same mock history, and restarting the whole app (the persisted mock chain is replayed
    byte-identically from its file), never records a transfer twice."""
    clock = ManualClock(START)
    with mock_app(tmp_path, clock) as (client, rt, token, _, database):
        order = rt.engine.create_order(1, 1003, "bob", 2 * GRAM, "m12-replay")
        clock.advance(seconds=DEFAULT_TTL_SECONDS + 1)
        demo_pay(client, token, order["code"], 2 * GRAM)
        demo_pay(client, token, order["code"], GRAM)
        for _ in range(3):
            client.portal.call(rt.cycle)
        first = rt.engine.list_payments(1)
        assert [p["classification"] for p in first] == ["late", "late"]
    for _ in range(2):  # two full restarts: new engine, mock chain reloaded from its file, re-polled
        with mock_app(tmp_path, clock) as (client, rt, token, _, database):
            client.portal.call(rt.cycle)
            client.portal.call(rt.cycle)
            again = rt.engine.list_payments(1)
            assert again == first
            assert rt.engine.get_order(order["code"])["status"] == "expired"


def _obs(code, *, tx_hash, lt, amount=GRAM, when="2026-11-27T21:30:00Z", account=SYNTHETIC_RECEIVER):
    return PaymentObservation(account, tx_hash, str(lt), when, amount, code)


def test_the_same_identity_submitted_twice_or_repeated_in_a_batch_is_one_row(tmp_path):
    clock = ManualClock(START)
    with OrderEngine(tmp_path / "dup.db", clock=clock) as engine:
        provision_mock(engine)
        order = engine.create_order(1, 1001, "alex", 2 * GRAM, "m12-dup")
        clock.advance(seconds=DEFAULT_TTL_SECONDS + 1)
        one = _obs(order["code"], tx_hash="a" * 64, lt=101)
        engine.process_batch(1, [one])
        engine.process_batch(1, [one])              # duplicated mock submission
        engine.process_batch(1, [one, one])         # in-batch repeat
        rows = engine.list_payments(1)
        assert len(rows) == 1 and rows[0]["classification"] == "late"
        # A conflicting reuse of the identity is refused (never a second row, never an overwrite).
        from app.contracts import DomainError
        with pytest.raises(DomainError):
            engine.process_batch(1, [_obs(order["code"], tx_hash="a" * 64, lt=101, amount=3 * GRAM)])
        with pytest.raises(DomainError):
            engine.process_batch(1, [_obs(order["code"], tx_hash="b" * 64, lt=101)])  # same lt, other hash
        assert engine.list_payments(1) == rows
        # Distinct identities to the same expired order are separate late rows.
        engine.process_batch(1, [_obs(order["code"], tx_hash="c" * 64, lt=102),
                                 _obs(order["code"], tx_hash="d" * 64, lt=103)])
        assert [r["classification"] for r in engine.list_payments(1)] == ["late"] * 3
        assert engine.get_order(order["code"])["status"] == "expired"
        detail = engine.order_detail(1, order["code"])["exceptions"]
        assert (detail["late_count"], detail["late_nano"]) == (3, str(3 * GRAM))


def test_a_provider_listing_that_repeats_a_transfer_never_records_it_twice(tmp_path):
    """Testnet path (verified history): merchant B's provider page lists the same transfer twice. The watcher
    records it at most once; after the provider recovers, re-polls and a restarted watcher add nothing."""
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    clock = ManualClock(START)
    with OrderEngine(config.database_path, clock=clock) as engine:
        engine.upsert_customer(2, 7001, 7001, "alex")
        order = engine.create_order(2, 7001, "alex", GRAM, "m12-provider-dup")
        clock.advance(seconds=DEFAULT_TTL_SECONDS + 1)
        row = chain.pay(WALLET_B, GRAM, order["code"], seconds=DEFAULT_TTL_SECONDS + 5)
        chain.chain(WALLET_B).append(copy.deepcopy(row))  # the provider repeats the row
        watcher = Watcher(engine, chain, seller_id=2, clock=engine.now, verify_account_head=True,
                          min_request_interval=0)
        watcher.poll_once()
        assert len(engine.list_payments(2)) <= 1
        chain.chain(WALLET_B).pop()  # provider listing is correct again
        for _ in range(3):
            assert watcher.poll_once()["status"] == "healthy"
        restarted = Watcher(engine, chain, seller_id=2, clock=engine.now, verify_account_head=True,
                            min_request_interval=0)
        assert restarted.poll_once()["status"] == "healthy"
        rows = engine.list_payments(2)
        assert len(rows) == 1 and rows[0]["classification"] == "late"
        assert engine.get_order(order["code"])["status"] == "expired"
        assert engine.list_payments(1) == []  # never on merchant A


# =========================================================================== totals and exceptions

def test_excess_and_after_paid_are_explained_and_never_enter_sales(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, clock, database):
        order = rt.engine.create_order(1, 1003, "bob", 2 * GRAM, "m12-excess")
        manager, socket = ws_connect(client, token)
        try:
            demo_pay(client, token, order["code"], 3 * GRAM)        # 1 GRAM excess: paid
            clock.advance(seconds=1)
            demo_pay(client, token, order["code"], GRAM)            # after the order was paid
            today = rt.engine.today(1)
            assert (today["count"], today["total_nano"]) == (1, str(2 * GRAM))  # requested amount only
            assert "Total: 2 GRAM" in ask_today(socket)
            detail = get_detail(socket, order["code"])
            exceptions = detail["exceptions"]
            assert set(exceptions) == EXCEPTION_KEYS
            assert exceptions == {
                "requested_nano": str(2 * GRAM), "applied_nano": str(3 * GRAM), "extra_nano": str(GRAM),
                "late_nano": "0", "late_count": 0, "after_paid_nano": str(GRAM), "after_paid_count": 1,
                "payments": exceptions["payments"], "truncated": False}
            assert [p["kind"] for p in exceptions["payments"]] == ["allocated", "after_paid"]
            assert [p["amount_nano"] for p in exceptions["payments"]] == [str(3 * GRAM), str(GRAM)]
            assert all(set(p) == PAYMENT_KEYS and len(p["tx_ref"]) == 8 for p in exceptions["payments"])
            assert exceptions["applied_nano"] == detail["order"]["received_nano"]
            assert exceptions["extra_nano"] == detail["order"]["extra_nano"]
            assert detail["order"]["status"] == "paid"
        finally:
            manager.__exit__(None, None, None)


def test_order_without_payments_keeps_the_exact_m11_frame_and_partial_payment_is_explained(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, clock, database):
        quiet = rt.engine.create_order(1, 1003, "bob", 2 * GRAM, "m12-quiet")
        partial = rt.engine.create_order(1, 1003, "bob", 2 * GRAM, "m12-partial")
        manager, socket = ws_connect(client, token)
        try:
            assert set(get_detail(socket, quiet["code"])) == {"type", "order", "reconciliation"}
            assert rt.engine.order_detail(1, quiet["code"])["exceptions"]["payments"] == []
            demo_pay(client, token, partial["code"], GRAM // 2)
            detail = get_detail(socket, partial["code"])
            assert detail["order"]["status"] == "underpaid"
            assert detail["exceptions"]["applied_nano"] == str(GRAM // 2)
            assert detail["exceptions"]["extra_nano"] == "0" and detail["exceptions"]["late_count"] == 0
            assert [p["kind"] for p in detail["exceptions"]["payments"]] == ["allocated"]
        finally:
            manager.__exit__(None, None, None)


def test_payments_are_oldest_first_bounded_to_twenty_and_sums_cover_every_row(tmp_path):
    clock = ManualClock(START)
    with OrderEngine(tmp_path / "many.db", clock=clock) as engine:
        provision_mock(engine)
        order = engine.create_order(1, 1001, "alex", GRAM, "m12-many")
        clock.advance(seconds=DEFAULT_TTL_SECONDS + 1)
        observations = []
        for i in range(22):
            when = (START + timedelta(seconds=DEFAULT_TTL_SECONDS + 10 + (21 - i) // 2)).strftime("%Y-%m-%dT%H:%M:%SZ")
            observations.append(_obs(order["code"], tx_hash=f"{i:064x}", lt=1000 + i, amount=GRAM + i, when=when))
        engine.process_batch(1, observations)
        exceptions = engine.order_detail(1, order["code"])["exceptions"]
        assert exceptions["late_count"] == 22 and exceptions["truncated"] is True
        assert exceptions["late_nano"] == str(sum(GRAM + i for i in range(22)))
        assert len(exceptions["payments"]) == 20
        keys = [(p["chain_time"], p["tx_ref"]) for p in exceptions["payments"]]
        rows = sorted(engine.list_payments(1), key=lambda r: (r["chain_time"], int(r["tx_lt"])))
        assert keys == [(r["chain_time"], r["tx_hash"][-8:]) for r in rows[:20]]
        assert keys == sorted(keys, key=lambda k: k[0])


def test_exceptions_are_merchant_scoped_and_order_detail_writes_nothing(tmp_path):
    clock = ManualClock(START)
    path = tmp_path / "scope.db"
    with OrderEngine(path, clock=clock) as engine:
        provision_mock(engine)
        second = engine.register_merchant("Noor Bakery (SIMULATION)", "0:" + "2" * 64, "Europe/London",
                                          key_hash=merchants.key_hash(merchants.new_key()))
        engine.upsert_customer(second["id"], 1009, 1009, "lina_k")
        own = engine.create_order(1, 1001, "alex", GRAM, "m12-scope")
        # A transfer to merchant 2's receiver carrying merchant 1's code: unknown_code at merchant 2.
        engine.process_batch(second["id"], [_obs(own["code"], tx_hash="e" * 64, lt=201, account="0:" + "2" * 64)])
        assert engine.list_payments(second["id"])[0]["classification"] == "unknown_code"
        assert engine.order_detail(second["id"], own["code"]) is None
        before = content(path)
        detail = engine.order_detail(1, own["code"])
        assert detail["exceptions"]["payments"] == [] and detail["exceptions"]["applied_nano"] == "0"
        assert content(path) == before  # read-only (nothing was due to expire)
        clock.advance(seconds=DEFAULT_TTL_SECONDS + 1)
        assert engine.order_detail(1, own["code"])["order"]["status"] == "expired"  # the existing _expire_due only
        assert engine.order_detail(1, own["code"])["order"]["status"] == "expired"  # and never reopened


def test_ws_get_order_of_another_merchant_is_still_unknown(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, clock, database):
        key = merchants.new_key()
        second = rt.engine.register_merchant("Noor Bakery (SIMULATION)", "0:" + "2" * 64, "UTC",
                                             key_hash=merchants.key_hash(key))
        order = rt.engine.create_order(1, 1003, "bob", GRAM, "m12-ws-scope")
        demo_pay(client, token, order["code"], GRAM)
        code = Auth(rt.engine).issue_pairing_code(second["id"])
        token2 = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        manager, socket = ws_connect(client, token2)
        try:
            socket.send_json({"type": "get_order", "code": order["code"]})
            assert receive(socket, "error") == {"type": "error", "message": "Unknown order"}
        finally:
            manager.__exit__(None, None, None)
