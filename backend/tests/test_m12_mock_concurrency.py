"""M12 (docs/88 §3.B): the persisted simulation mock chain under concurrent per-merchant polls.

Several merchants' watchers may poll at once (each on its own thread) while ``/demo/transactions`` enqueues
payments. The shared ``PersistentMockChain`` serializes every read, append and sidecar write: no lost,
duplicated or reordered transfer, and the persisted file always reloads identically. Mock chain and
temporary files only; no network.
"""
from __future__ import annotations

import threading
from unittest.mock import patch

from fastapi.testclient import TestClient

from app import main as main_module
from app.auth import Auth
from app.main import create_app
from app.mock_state import PersistentMockChain
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.provision import SYNTHETIC_RECEIVER_2, add_two_merchants, provision_mock
from test_m11_support import START, no_network  # noqa: F401  (autouse offline guard)

GRAM = 1_000_000_000
RECEIVER_3 = "0:" + "5" * 64


def test_concurrent_appends_and_reads_never_lose_or_duplicate_a_transfer(tmp_path):
    path = tmp_path / "chain.json"
    chain = PersistentMockChain(path, SYNTHETIC_RECEIVER, accounts=[SYNTHETIC_RECEIVER_2])
    errors: list[BaseException] = []
    stop = threading.Event()

    def writer(account, index):
        try:
            for i in range(25):
                chain.append_payment(account, GRAM + i, f"w{index}-{i}", chain_time=1_800_000_000 + i)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    def reader(account):
        try:
            while not stop.is_set():
                page = chain.fetch_page(account, 20)
                lts = [int(r["lt"]) for r in page]
                assert lts == sorted(lts, reverse=True) and len(set(lts)) == len(lts)
                chain.fetch_account_state(account)
        except BaseException as exc:  # pragma: no cover - reported below
            errors.append(exc)

    accounts = [SYNTHETIC_RECEIVER, SYNTHETIC_RECEIVER_2]
    writers = [threading.Thread(target=writer, args=(accounts[i % 2], i)) for i in range(8)]
    readers = [threading.Thread(target=reader, args=(a,)) for a in accounts for _ in range(2)]
    for t in readers + writers:
        t.start()
    for t in writers:
        t.join(60)
    stop.set()
    for t in readers:
        t.join(60)
    assert errors == []
    for account in accounts:
        history = chain.history(account)
        assert len(history) == 4 * 25
        lts = [int(r["lt"]) for r in history]
        assert lts == list(range(lts[0], lts[0] + 100))           # contiguous: no lost or reused logical time
        assert [r["prev_trans_hash"] for r in history[1:]] == [r["hash"] for r in history[:-1]]
        assert len({r["hash"] for r in history}) == 100
    reloaded = PersistentMockChain(path, SYNTHETIC_RECEIVER, accounts=[SYNTHETIC_RECEIVER_2])
    assert all(reloaded.history(a) == chain.history(a) for a in accounts)  # the sidecar is consistent


def test_concurrent_merchant_polls_and_demo_submissions_record_each_transfer_once(tmp_path):
    clock = ManualClock(START)
    database = tmp_path / "concurrent.db"
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
    add_two_merchants(database, engine_factory=lambda p: OrderEngine(p, clock=clock))
    with OrderEngine(database, clock=clock) as engine:
        third = engine.register_merchant("Cedar Cafe (SIMULATION)", RECEIVER_3, "UTC")
        engine.upsert_customer(third["id"], 1001, 1001, "alex")
        codes = {sid: Auth(engine).issue_pairing_code(sid) for sid in (1, 2, third["id"])}
    receivers = {1: SYNTHETIC_RECEIVER, 2: SYNTHETIC_RECEIVER_2, third["id"]: RECEIVER_3}
    # A tiny budget makes the merchants' polls overlap on their own threads.
    with patch.object(main_module, "MERCHANT_POLL_BUDGET", 0.001):
        app = create_app(database_path=str(database), clock=clock, poll_interval=3600)
        with TestClient(app) as client:
            rt = app.state.runtime
            tokens = {sid: client.post("/pair", json={"pairing_code": code}).json()["session_token"]
                      for sid, code in codes.items()}
            assert sorted(rt.watches) == [1, 2, 3]
            orders = {sid: [rt.engine.create_order(sid, 1001, "alex", GRAM, f"m12-conc-{sid}-{i}")["code"]
                            for i in range(6)] for sid in receivers}
            errors: list[BaseException] = []
            done = threading.Event()

            def poller():
                try:
                    while not done.is_set():
                        client.portal.call(rt.poll)
                except BaseException as exc:  # pragma: no cover - reported below
                    errors.append(exc)

            def enqueue(sid):
                try:
                    for code in orders[sid][:4]:  # direct enqueue, exactly what /demo/transactions does
                        rt.chain.append_payment(receivers[sid], GRAM, code,
                                                chain_time=int(rt.engine.now().timestamp()))
                except BaseException as exc:  # pragma: no cover - reported below
                    errors.append(exc)

            threads = [threading.Thread(target=poller) for _ in range(2)]
            threads += [threading.Thread(target=enqueue, args=(sid,)) for sid in receivers]
            for t in threads:
                t.start()
            for sid in receivers:  # and through the HTTP route, concurrently with the above
                for code in orders[sid][4:]:
                    response = client.post("/demo/transactions", json={"code": code, "amount_nano": str(GRAM)},
                                           headers={"Authorization": f"Bearer {tokens[sid]}"})
                    assert response.status_code == 200, response.text
            for t in threads[2:]:
                t.join(60)
            done.set()
            for t in threads[:2]:
                t.join(60)
            assert errors == []

            def all_paid():
                return all(rt.engine.get_order(code)["status"] == "paid"
                           for codes_ in orders.values() for code in codes_)
            for _ in range(200):
                if all_paid():
                    break
                client.portal.call(rt.poll)
            assert all_paid()
            # Drain: let every poll still running on its merchant thread finish (start no new one).
            for watch in rt.watches.values():
                if watch.future is not None:
                    watch.future.result(timeout=30)
            client.portal.call(rt.poll)
            for watch in rt.watches.values():
                if watch.future is not None:
                    watch.future.result(timeout=30)
            for sid, receiver in receivers.items():
                payments = rt.engine.list_payments(sid)
                assert len(payments) == 6 == len({p["tx_hash"] for p in payments})
                assert {p["order_code"] for p in payments} == set(orders[sid])
                assert all(p["classification"] == "allocated" for p in payments)
                assert len(rt.chain.history(receiver)) == 6
            assert rt.engine.today(1)["count"] == 6
    reloaded = PersistentMockChain(str(database) + ".mock-chain.json", SYNTHETIC_RECEIVER,
                                   accounts=[SYNTHETIC_RECEIVER_2, RECEIVER_3])
    assert all(len(reloaded.history(r)) == 6 for r in receivers.values())
