"""M11 (docs/84): per-account audited watchers and routing in the real testnet-demo composition.

Two (and three) independently provisioned receivers run in ``create_app`` with the explicitly
authorized testnet transports; their network methods are replaced by the offline ``MultiChain`` and the
Telegram transport by the in-memory mock. Every row after a boundary head is SYNTHETIC. No network,
credentials, wallets, transfers or live services; offline voice simulation drives Ask Till.
"""
from __future__ import annotations

import json
from contextlib import contextmanager, suppress
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import merchants
from app import merchant_contracts as mc
from app.auth import Auth
from app.main import create_app
from app.orders import ManualClock, OrderEngine
from app.telegram import MockTelegramTransport, TelegramHTTPTransport
from app.watcher import ToncenterClient
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import (START, WALLET_A, WALLET_B, WALLET_C, WEBHOOK_SECRET, MultiChain, add_merchant, bootstrap,
                         raw)

GRAM = 1_000_000_000
FORMAT = {"encoding": "s16le", "sample_rate": 16000, "channels": 1, "sample_width_bits": 16}
ALEX, LINA, OMAR = 7001, 7002, 7003  # synthetic Telegram ids (never real accounts)


def auth(token):
    return {"Authorization": f"Bearer {token}"}


class Live:
    """A running testnet-demo app over offline transports."""

    def __init__(self, client, app, config, chain, telegram, clock):
        self.client, self.app, self.config, self.chain = client, app, config, chain
        self.telegram, self.clock = telegram, clock
        self.sockets = []

    @property
    def rt(self):
        return self.app.state.runtime

    def poll(self):
        return self.client.portal.call(self.rt.poll)

    def cycle(self):
        return self.client.portal.call(self.rt.cycle)

    def pair(self, seller):
        code = Auth(self.rt.engine).issue_pairing_code(seller)  # == `python -m app.live pair --merchant N`
        response = self.client.post("/pair", json={"pairing_code": code})
        assert response.status_code == 200, response.text
        return response.json()

    def ws(self, token):
        manager = self.client.websocket_connect("/ws")
        socket = manager.__enter__()
        self.sockets.append(manager)
        socket.send_json({"type": "authenticate", "token": token})
        first = socket.receive_json()
        assert first["type"] == "snapshot", first
        return socket, first

    def start(self, slug_or_legacy, telegram_id, username):
        """A private-chat ``/start`` through the authenticated webhook (the real adapter)."""
        update = {"update_id": telegram_id, "message": {
            "message_id": 1, "text": f"/start {slug_or_legacy}",
            "from": {"id": telegram_id, "is_bot": False, "first_name": "Synthetic", "username": username},
            "chat": {"id": telegram_id, "type": "private"}}}
        response = self.client.post("/telegram/webhook", json=update,
                                    headers={"X-Telegram-Bot-Api-Secret-Token": WEBHOOK_SECRET})
        assert response.status_code == 200

    def close(self):
        for manager in reversed(self.sockets):
            with suppress(BaseException):
                manager.__exit__(None, None, None)
        self.sockets.clear()


@contextmanager
def running(config, chain, telegram=None, clock=None):
    telegram = telegram or MockTelegramTransport()
    clock = clock or ManualClock(START)
    with patch.object(ToncenterClient, "fetch_page", side_effect=chain.fetch_page), \
            patch.object(ToncenterClient, "fetch_account_state", side_effect=chain.fetch_account_state), \
            patch.object(ToncenterClient, "fetch_page_ascending", side_effect=chain.fetch_page_ascending), \
            patch.object(ToncenterClient, "watcher_min_interval", 0.0), \
            patch.object(TelegramHTTPTransport, "send_message", side_effect=telegram.send_message), \
            patch.object(TelegramHTTPTransport, "edit_message", side_effect=telegram.edit_message):
        app = create_app(config=config, clock=clock, chain_client=ToncenterClient(),
                         telegram_transport=TelegramHTTPTransport("fixture-not-a-real-token"),
                         webhook_secret=WEBHOOK_SECRET, live_services_authorized=True)
        with TestClient(app) as client:
            live = Live(client, app, config, chain, telegram, clock)
            try:
                yield live
            finally:
                live.close()


def receive(ws, kind, limit=30):
    for _ in range(limit):
        frame = ws.receive_json()
        if frame["type"] == kind:
            return frame
    raise AssertionError(kind)


def charge(ws, customer_id, amount):
    ws.send_json({"type": "prepare_charge", "customer_id": customer_id, "amount_nano": str(amount)})
    draft = receive(ws, "confirm")
    ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
    snapshot = receive(ws, "snapshot")
    return draft, snapshot


def ask(ws, text):
    ws.send_json({"type": "listen_start", "simulation": True, "audio_format": FORMAT, "simulation_text": text,
                  "assistant": True})
    ws.send_json({"type": "listen_stop"})
    for _ in range(40):
        frame = ws.receive_json()
        if frame["type"] in ("assistant_answer", "assistant_clarify", "voice_proposal", "voice_navigate"):
            return frame
        if frame["type"] == "error":
            raise AssertionError(frame)
    raise AssertionError("no assistant result")


def orders_of(engine, seller):
    with engine.transaction() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM orders WHERE seller_id = ? ORDER BY created_at, code",
                                              (seller,))]


@pytest.fixture
def two(tmp_path):
    """Merchant A (genuine bootstrap) and merchant B (independently provisioned), both TESTNET."""
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    _, result = add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    return config, chain, result


def test_two_audited_receivers_are_watched_charged_requested_reconciled_and_answered_separately(two):
    config, chain, provisioned = two
    with running(config, chain) as live:
        rt = live.rt
        assert sorted(rt.watches) == [1, 2] and rt.refused == {}
        assert live.poll() is True
        assert {WALLET_A, WALLET_B} <= chain.accounts_read()
        assert rt.watcher_status_for(1) == rt.watcher_status_for(2) == "healthy"
        health = live.client.get("/health").json()
        assert health["mode"] == "testnet-demo" and health["simulation"] is False
        assert live.client.post(mc.ROUTE_REGISTER, json={}).status_code == 404  # no HTTP testnet registration
        # Telegram: merchant slug for B, legacy s_1 for A; Alex is shared, Lina only B, Omar only A.
        slug_b = merchants.onboarding_payload(rt.engine.merchant(2)["onboarding_slug"])
        slug_a = merchants.onboarding_payload(rt.engine.merchant(1)["onboarding_slug"])
        live.start(slug_b, ALEX, "alex")
        live.start(mc.LEGACY_ONBOARDING_PAYLOAD, ALEX, "alex")
        live.start(slug_b, LINA, "lina_k")
        live.start(slug_a, OMAR, "omar")
        live.start("m_" + "z" * 12, 7999, "nobody")  # unknown slug: ignored
        roster = {sid: sorted(c["username"] for c in rt.engine.customer_roster(sid)) for sid in (1, 2)}
        assert roster == {1: ["alex", "omar"], 2: ["alex", "lina_k"]}
        token_a, token_b = live.pair(1)["session_token"], live.pair(2)["session_token"]
        ws_a, snap_a = live.ws(token_a)
        ws_b, snap_b = live.ws(token_b)
        assert snap_a["mode"] == snap_b["mode"] == "testnet-demo" and snap_a["simulation"] is False
        assert snap_a["merchant"]["id"] == 1 and snap_b["merchant"]["id"] == 2
        assert snap_b["merchant"]["display_name"] == "Noor Bakery" and snap_b["timezone"] == "Europe/London"
        assert {c["username"] for c in snap_b["customers"]} == {"alex", "lina_k"}
        # A foreign customer cannot be charged by B.
        ws_b.send_json({"type": "prepare_charge", "customer_id": OMAR, "amount_nano": "100"})
        assert receive(ws_b, "error")["message"] == "Invalid customer"
        charge(ws_a, ALEX, 2 * GRAM)
        charge(ws_b, ALEX, 3 * GRAM)
        charge(ws_b, LINA, 1 * GRAM)
        [order_a] = orders_of(rt.engine, 1)
        by_customer = {o["customer_id"]: o for o in orders_of(rt.engine, 2)}
        order_b, order_b2 = by_customer[ALEX], by_customer[LINA]
        # Requests go to the bound customer chat, named for the order's merchant, linking its own page.
        sends = [e for e in live.telegram.events if e["op"] == "send"]
        by_code = {code: e for e in sends for code in (order_a["code"], order_b["code"], order_b2["code"])
                   if code in e["text"]}
        assert by_code[order_a["code"]]["chat_id"] == ALEX and "to Till TESTNET DEMO" in by_code[order_a["code"]]["text"]
        assert by_code[order_b["code"]]["chat_id"] == ALEX and "to Noor Bakery" in by_code[order_b["code"]]["text"]
        assert by_code[order_b2["code"]]["chat_id"] == LINA
        page_b = live.client.get(f"/pay/{order_b['code']}").text
        assert WALLET_B.split(":")[1][:8] not in live.client.get(f"/pay/{order_a['code']}").text
        assert "Noor Bakery" in page_b
        # A transfer to B carrying A's code can never credit A.
        chain.pay(WALLET_B, 2 * GRAM, order_a["code"], seconds=10)
        chain.pay(WALLET_B, 3 * GRAM, order_b["code"], seconds=11)
        chain.pay(WALLET_A, 2 * GRAM, order_a["code"], seconds=12)
        assert live.cycle() is True
        assert rt.engine.get_order(order_b["code"])["status"] == "paid"
        assert rt.engine.get_order(order_a["code"])["status"] == "paid"
        pays_a, pays_b = rt.engine.list_payments(1), rt.engine.list_payments(2)
        assert {p["receiving_account"] for p in pays_a} == {WALLET_A} and len(pays_a) == 1
        assert {p["receiving_account"] for p in pays_b} == {WALLET_B} and len(pays_b) == 2
        foreign = [p for p in pays_b if p["referenced_code"] == order_a["code"]]
        assert len(foreign) == 1 and foreign[0]["classification"] == "unknown_code" and foreign[0]["order_code"] is None
        assert rt.engine.get_order(order_a["code"])["received_nano"] == str(2 * GRAM)  # only A's own transfer
        # Receipts edit each order's own message in its own chat.
        edits = {e["message_id"]: e for e in live.telegram.events if e["op"] == "edit" and e["text"].startswith("PAID")}
        receipts = {(e["chat_id"], e["text"].split("\n")[0]) for e in edits.values()}
        assert (ALEX, "PAID · 2 GRAM to Till TESTNET DEMO") in receipts
        assert (ALEX, "PAID · 3 GRAM to Noor Bakery") in receipts
        assert not any(order_b2["code"] in e["text"] for e in edits.values())
        # Histories, totals, problems and Ask Till per merchant.
        ws_a.send_json({"type": "list_orders"})
        assert [o["code"] for o in receive(ws_a, "orders_page")["orders"]] == [order_a["code"]]
        ws_b.send_json({"type": "list_orders"})
        assert {o["code"] for o in receive(ws_b, "orders_page")["orders"]} == {order_b["code"], order_b2["code"]}
        ws_a.send_json({"type": "get_order", "code": order_b["code"]})
        assert receive(ws_a, "error")["message"] == "Unknown order"
        today_a = live.client.get("/seller/today", headers=auth(token_a)).json()
        today_b = live.client.get("/seller/today", headers=auth(token_b)).json()
        assert (today_a["count"], today_a["total_nano"], today_a["timezone"]) == (1, str(2 * GRAM), "Asia/Dubai")
        assert (today_b["count"], today_b["total_nano"], today_b["timezone"]) == (1, str(3 * GRAM), "Europe/London")
        ws_b.send_json({"type": "request_snapshot"})
        problems = receive(ws_b, "snapshot")["problems"]
        assert any(p["kind"] == "unknown_code" and p["referenced_code"] == order_a["code"] for p in problems)
        sales_a = ask(ws_a, "How much did I make today?")
        sales_b = ask(ws_b, "How much did I make today?")
        assert sales_a["query"] == sales_b["query"] == "TODAY_SALES"
        assert "Total: 2 GRAM" in sales_a["lines"] and "Total: 3 GRAM" in sales_b["lines"]
        pending_b = ask(ws_b, "How many payments are still pending?")
        assert pending_b["query"] == "PENDING" and pending_b["lines"][0] == "Pending: 1 payment"
        assert [(i["code"], i["customer"]) for i in pending_b["items"]] == [(order_b2["code"], "lina_k")]
        pending_a = ask(ws_a, "How many payments are still pending?")
        assert pending_a["query"] == "PENDING" and pending_a["items"] == []
        # Readiness is per merchant: B sees its own audited boundary, never A's evidence.
        ready_b = live.client.get("/seller/readiness", headers=auth(token_b)).json()
        assert ready_b["provisioning_boundary"] == provisioned["boundary"]
        assert ready_b["providers"]["watcher"]["status"] == "healthy" and ready_b["simulation"] is False
        assert live.client.get("/seller/readiness").status_code == 401
        # Credential kinds stay separate and identity comes from the credential only.
        key_b = provisioned["merchant_key"]
        assert live.client.get("/seller/today", headers=auth(key_b)).status_code == 401
        assert live.client.get(mc.ROUTE_ME, headers=auth(token_b)).status_code == 401
        assert live.client.get(mc.ROUTE_ME, headers=auth(key_b)).json()["merchant"]["id"] == 2
        ws_b.send_json({"type": "cancel", "code": order_a["code"], "seller_id": 1})
        assert receive(ws_b, "error")["type"] == "error"
        assert rt.engine.get_order(order_a["code"])["status"] == "paid"


def test_duplicate_replay_and_restart_preserve_attribution(two):
    config, chain, _ = two
    with running(config, chain) as live:
        rt = live.rt
        live.start(merchants.onboarding_payload(rt.engine.merchant(2)["onboarding_slug"]), ALEX, "alex")
        live.start(mc.LEGACY_ONBOARDING_PAYLOAD, ALEX, "alex")
        ws_a, _ = live.ws(live.pair(1)["session_token"])
        ws_b, _ = live.ws(live.pair(2)["session_token"])
        charge(ws_a, ALEX, GRAM)
        charge(ws_b, ALEX, GRAM)
        [a], [b] = orders_of(rt.engine, 1), orders_of(rt.engine, 2)
        chain.pay(WALLET_B, GRAM, a["code"])  # foreign code on B
        chain.pay(WALLET_B, GRAM, b["code"])
        assert live.cycle() is True
        assert live.cycle() is True and live.cycle() is True  # replays apply nothing new
        snapshot = (raw(config.database_path, "SELECT * FROM payments ORDER BY id"),
                    raw(config.database_path, "SELECT * FROM watcher_checkpoints ORDER BY seller_id"))
    # Restart: the same history is re-read from each preserved checkpoint and nothing changes.
    with running(config, chain) as live:
        assert sorted(live.rt.watches) == [1, 2]
        assert live.poll() is True
        assert (raw(config.database_path, "SELECT * FROM payments ORDER BY id"),
                raw(config.database_path, "SELECT * FROM watcher_checkpoints ORDER BY seller_id")) == snapshot
        assert live.rt.engine.get_order(a["code"])["status"] == "pending"
        assert live.rt.engine.get_order(b["code"])["status"] == "paid"
        chain.pay(WALLET_A, GRAM, a["code"])
        assert live.poll() is True and live.rt.engine.get_order(a["code"])["status"] == "paid"
        assert [p["receiving_account"] for p in live.rt.engine.list_payments(1)] == [WALLET_A]


def test_transient_watcher_health_is_isolated_per_merchant(two):
    config, chain, _ = two
    with running(config, chain) as live:
        rt = live.rt
        live.start(merchants.onboarding_payload(rt.engine.merchant(2)["onboarding_slug"]), ALEX, "alex")
        live.start(mc.LEGACY_ONBOARDING_PAYLOAD, ALEX, "alex")
        token_a, token_b = live.pair(1)["session_token"], live.pair(2)["session_token"]
        chain.failing.add(WALLET_B)
        assert live.poll() is False
        assert rt.watcher_status_for(1) == "healthy" and rt.watcher_status_for(2) == "error"
        assert rt.fault is None and rt.watcher_diagnostics(2)["blocked"] == "provider_unavailable"
        assert live.cycle() is True  # the shared backoff is not slowed by B alone
        ws_a, snap_a = live.ws(token_a)
        ws_b, snap_b = live.ws(token_b)
        assert snap_a["watcher"]["status"] == "healthy" and snap_b["watcher"]["status"] == "error"
        charge(ws_a, ALEX, GRAM)
        ws_b.send_json({"type": "prepare_charge", "customer_id": ALEX, "amount_nano": "100"})
        assert "Watcher unavailable" in receive(ws_b, "error")["message"]
        ready_a = live.client.get("/seller/readiness", headers=auth(token_a)).json()
        ready_b = live.client.get("/seller/readiness", headers=auth(token_b)).json()
        assert ready_a["ready"] is True and ready_b["ready"] is False
        chain.failing.clear()
        assert live.poll() is True and rt.watcher_status_for(2) == "healthy"


def test_unverified_receivers_are_never_polled_and_never_charge(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    _, provisioned = add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        sim = engine.register_merchant("Sim Shop", WALLET_C, "UTC")  # simulated boundary in a testnet file
    with running(config, chain) as live:
        rt = live.rt
        assert sorted(rt.watches) == [1, 2] and rt.refused == {sim["id"]: "boundary is simulated, not audited"}
        assert live.poll() is True
        assert WALLET_C not in chain.accounts_read()
        assert rt.watcher_status_for(sim["id"]) == "error"
        diag = rt.watcher_diagnostics(sim["id"])
        assert diag["blocked"] == "receiver_unverified" and "merchant-provision" in diag["action"]
        token = live.pair(sim["id"])["session_token"]
        ws, snap = live.ws(token)
        assert snap["watcher"]["status"] == "error"
        ws.send_json({"type": "prepare_charge", "amount_nano": "100"})
        assert "Watcher unavailable" in receive(ws, "error")["message"]
        assert rt.watcher_status_for(1) == rt.watcher_status_for(2) == "healthy"


def test_suspension_stops_polling_and_access_and_keeps_attribution(two):
    config, chain, _ = two
    with running(config, chain) as live:
        rt = live.rt
        live.start(merchants.onboarding_payload(rt.engine.merchant(2)["onboarding_slug"]), ALEX, "alex")
        token_b = live.pair(2)["session_token"]
        ws_b, _ = live.ws(token_b)
        charge(ws_b, ALEX, GRAM)
        [b] = orders_of(rt.engine, 2)
        rt.engine.set_merchant_status(2, "suspended")  # == `python -m app.live suspend --merchant 2`
        with pytest.raises(WebSocketDisconnect):
            for _ in range(5):
                ws_b.send_json({"type": "request_snapshot"})
                ws_b.receive_json()
        assert live.client.get("/seller/today", headers=auth(token_b)).status_code == 401
        chain.pay(WALLET_B, GRAM, b["code"])
        chain.calls.clear()
        assert live.poll() is True and sorted(rt.watches) == [1]
        assert WALLET_B not in chain.accounts_read()
        assert rt.engine.get_order(b["code"])["status"] == "pending"
        slug_b = merchants.onboarding_payload(rt.engine.merchant(2)["onboarding_slug"])
        live.start(slug_b, LINA, "lina_k")
        assert rt.engine.roster_customer(2, LINA) is None  # a suspended merchant's link joins nobody
        rt.engine.set_merchant_status(2, "active")
        assert live.poll() is True and sorted(rt.watches) == [1, 2]
        assert rt.engine.get_order(b["code"])["status"] == "paid"
        assert [p["receiving_account"] for p in rt.engine.list_payments(2)] == [WALLET_B]
        assert rt.engine.list_payments(1) == []


def test_a_merchant_provisioned_while_running_is_validated_then_watched(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    with running(config, chain) as live:
        assert sorted(live.rt.watches) == [1]
        add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")  # operator CLI, server running
        assert live.poll() is True and sorted(live.rt.watches) == [1, 2]
        assert live.rt.watcher_status_for(2) == "healthy" and WALLET_B in chain.accounts_read()


def test_an_integrity_fault_in_one_merchants_watcher_latches_globally(two):
    from app import history
    config, chain, _ = two
    with running(config, chain) as live:
        rt = live.rt
        original = rt.watches[2].watcher.poll_once

        def broken():
            summary = original()
            rt.watches[2].watcher._last_failure = history.HistoryIntegrityError("synthetic integrity fault",
                                                                                reason_code="head_conflict")
            rt.watches[2].watcher._last_error = "history integrity conflict"
            return {**summary, "status": "error"}
        rt.watches[2].watcher.poll_once = broken
        live.poll()
        assert rt.fault is not None and rt.watcher_status_for(1) == rt.watcher_status_for(2) == "error"


def test_shared_telegram_identity_keeps_separate_memberships_orders_and_sales(tmp_path):
    chain = MultiChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    add_merchant(config, chain, "Cedar Cafe", WALLET_C, "Asia/Tokyo")
    with running(config, chain) as live:
        rt = live.rt
        assert sorted(rt.watches) == [1, 2, 3]
        tokens = {}
        for sid in (1, 2, 3):
            payload = mc.LEGACY_ONBOARDING_PAYLOAD if sid == 1 else \
                merchants.onboarding_payload(rt.engine.merchant(sid)["onboarding_slug"])
            live.start(payload, ALEX, "alex")
            tokens[sid] = live.pair(sid)["session_token"]
        amounts = {1: GRAM, 2: 2 * GRAM, 3: 4 * GRAM}
        wallets = {1: WALLET_A, 2: WALLET_B, 3: WALLET_C}
        for sid, amount in amounts.items():
            ws, _ = live.ws(tokens[sid])
            charge(ws, ALEX, amount)
            [order] = orders_of(rt.engine, sid)
            chain.pay(wallets[sid], amount, order["code"])
        assert live.cycle() is True
        for sid, amount in amounts.items():
            today = live.client.get("/seller/today", headers=auth(tokens[sid])).json()
            assert (today["count"], today["total_nano"]) == (1, str(amount))
            assert [p["receiving_account"] for p in rt.engine.list_payments(sid)] == [wallets[sid]]
        assert raw(config.database_path, "SELECT count(*) FROM customers WHERE telegram_id = ?", (ALEX,)) == [(1,)]
        assert raw(config.database_path, "SELECT count(*) FROM seller_customers WHERE customer_id = ?", (ALEX,)) == [(3,)]
        receipts = sorted(e["text"].split("\n")[0] for e in live.telegram.events
                          if e["op"] == "edit" and e["text"].startswith("PAID"))
        assert receipts == ["PAID · 1 GRAM to Till TESTNET DEMO", "PAID · 2 GRAM to Noor Bakery",
                            "PAID · 4 GRAM to Cedar Cafe"]
        assert json.dumps(live.client.get("/health").json()).count("wallet") == 0
