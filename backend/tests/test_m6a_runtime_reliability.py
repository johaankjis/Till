"""Milestone 6A runtime reliability regressions (docs/32 F1, F3, F4, F5, F6).

Mock/loopback only: fabricated chain records, in-memory Telegram doubles, local
SQLite. No network, credentials or live services. Timing is driven by injected
monotonic clocks, threading events and patched bounds, never by wall-clock luck.
"""
from __future__ import annotations

import asyncio
from contextlib import contextmanager
from datetime import datetime, timezone
import logging
import sqlite3
import threading
import time
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

import app.main as main_module
import app.runtime_supervision as supervision
from app import payments, watcher
from app.auth import Auth
from app.config import AppConfig
from app.contracts import Checkpoint
from app.main import Runtime, create_app
from app.orders import ManualClock, OrderEngine
from app.payments import _encode_test_only
from app.provision import provision_mock, provision_testnet
from app.runtime_supervision import PollPolicy, SingleFlight
from app.telegram import MockTelegramTransport, TelegramHTTPTransport
from app.watcher import MockChainClient, ToncenterClient
from test_adapters_support import FakeEngine, FULL_CODE, RECEIVER as ADAPTER_RECEIVER

LIVE_RECEIVER = "0:" + "2" * 64  # fabricated test address, never funded
HOOK = "fixture-webhook-secret-not-a-live-value-1234"
ORIGIN = "https://companion.example.org"
START = datetime(2026, 11, 23, 8, tzinfo=timezone.utc)


class FakeMonotonic:
    def __init__(self, value=1000.0):
        self.value = value

    def __call__(self):
        return self.value

    def advance(self, seconds):
        self.value += seconds


def empty_capture(config, clock):
    """M6D: testnet provisioning needs a complete audited capture; this one is an empty account."""
    from app.boundary import capture_boundary
    from app.watcher import MockChainClient
    return capture_boundary(MockChainClient(), config.canonical_receiver, clock=clock)


def receive(ws, kind, limit=12):
    for _ in range(limit):
        frame = ws.receive_json()
        if frame["type"] == kind:
            return frame
    raise AssertionError(kind)


def receive_until(ws, predicate, limit=12):
    for _ in range(limit):
        frame = ws.receive_json()
        if predicate(frame):
            return frame
    raise AssertionError("expected frame not received")


# -- mock-mode application helpers ----------------------------------------------

@contextmanager
def mock_app(tmp_path, *, poll_interval=3600, clock=None):
    clock = clock or ManualClock(START)
    database = tmp_path / "m6a.db"
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    app = create_app(database_path=str(database), clock=clock, poll_interval=poll_interval)
    with TestClient(app) as client:
        token = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        yield client, app.state.runtime, token, clock


def authenticate(ws, token):
    ws.send_json({"type": "authenticate", "token": token})
    return receive(ws, "snapshot")


def confirm_new_order(ws):
    ws.send_json({"type": "prepare_charge"})
    draft = receive(ws, "confirm")
    ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
    snapshot = receive_until(ws, lambda m: m["type"] == "snapshot" and m["open_orders"])
    return draft, snapshot["open_orders"][0]


def make_runtime(tmp_path, *, monotonic=None, poll_interval=0.5):
    """Construct a mock Runtime directly (call inside a running event loop)."""
    database = tmp_path / "direct.db"
    if not database.exists():
        with OrderEngine(database, clock=ManualClock(START)) as engine:
            provision_mock(engine)
    config = AppConfig(database_path=str(database), poll_interval=poll_interval)
    return Runtime(config, ManualClock(START), monotonic=monotonic)


class CountingChain:
    """Thread-safe chain double tracking calls and maximum concurrency."""

    def __init__(self, inner, *, gate=None, entered=None, delay=0.0, fail=0):
        self.inner, self.gate, self.entered, self.delay = inner, gate, entered, delay
        self.fail = fail
        self.calls = 0
        self.active = 0
        self.max_active = 0
        self._lock = threading.Lock()

    def fetch_page(self, account, limit=20, end_lt=None):
        with self._lock:
            self.calls += 1
            self.active += 1
            self.max_active = max(self.max_active, self.active)
            failing = self.fail > 0
            if failing:
                self.fail -= 1
        try:
            if self.entered is not None:
                self.entered.set()
            if self.gate is not None:
                assert self.gate.wait(10), "test gate never released"
            if self.delay:
                time.sleep(self.delay)
            if failing:
                raise watcher.WatcherNetworkError("testnet HTTP 429")
            return self.inner.fetch_page(account, limit, end_lt)
        finally:
            with self._lock:
                self.active -= 1


# -- F3: backoff policy and freshness ---------------------------------------------

def test_poll_policy_backoff_is_capped_and_resets_after_verified_success():
    policy = PollPolicy(2.5)
    assert [policy.record(False) for _ in range(5)] == [5.0, 10.0, 20.0, 20.0, 20.0]
    assert policy.failures == 5
    assert policy.record(True) == 2.5 and policy.failures == 0
    assert policy.record(False) == 5.0
    # Cap never undercuts the configured interval; a long test interval stays put.
    slow = PollPolicy(3600)
    assert slow.record(False) == 3600 and slow.record(False) == 3600
    # Documented staleness threshold: 3 intervals + 15 s allowance.
    assert PollPolicy(2.5).stale_after == 22.5
    assert PollPolicy(1.0).stale_after == 18.0


def test_health_is_fresh_only_after_verified_success_and_failure_has_no_grace(tmp_path):
    async def scenario():
        mono = FakeMonotonic()
        rt = make_runtime(tmp_path, monotonic=mono)
        try:
            assert rt.watcher_status == "catching_up"  # no initial catch-up yet: blocked
            assert await rt.poll() is True
            assert rt.watcher_status == "healthy"
            mono.advance(rt.policy.stale_after - 0.01)
            assert rt.watcher_status == "healthy"
            mono.advance(0.02)
            assert rt.watcher_status == "error"  # stale: stricter, never looser
            assert await rt.poll() is True
            assert rt.watcher_status == "healthy"
            # A known failed poll is an immediate error even though data is fresh.
            rt.watcher._client = CountingChain(rt.chain, fail=1)
            assert await rt.poll() is False
            assert rt.watcher_status == "error"
            assert rt.watcher_diagnostics()["blocked"] == "provider_unavailable"
            assert await rt.poll() is True
            assert rt.watcher_status == "healthy" and rt.watcher_diagnostics()["blocked"] is None
        finally:
            await rt.shutdown()
    asyncio.run(scenario())


def test_stale_watcher_blocks_new_charges_without_fake_settlement(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, _):
        mono = FakeMonotonic()
        rt.monotonic = mono
        rt._last_success_at = mono()
        with client.websocket_connect("/ws") as ws:
            assert authenticate(ws, token)["watcher"]["status"] == "healthy"
            ws.send_json({"type": "prepare_charge"})
            draft = receive(ws, "confirm")
            mono.advance(rt.policy.stale_after + 1)
            ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
            assert "Watcher unavailable" in receive(ws, "error")["message"]
            ws.send_json({"type": "prepare_charge"})
            assert "Watcher unavailable" in receive(ws, "error")["message"]
            ws.send_json({"type": "request_snapshot"})
            assert receive(ws, "snapshot")["watcher"]["status"] == "error"
        assert rt.engine.snapshot(1)["open_orders"] == []
        assert rt.engine.list_payments(1) == []


def test_supervised_loop_backs_off_on_failures_and_resets_after_catch_up(tmp_path):
    async def scenario():
        rt = make_runtime(tmp_path)
        try:
            rt.policy = PollPolicy(0.01, cap=0.04)
            rt.next_delay = 0.01
            chain = CountingChain(rt.chain, fail=3)
            rt.watcher._client = chain
            delays = []
            original = rt.policy.record

            def record(ok):
                delay = original(ok)
                delays.append((ok, delay))
                return delay
            rt.policy.record = record
            rt.supervisor = asyncio.create_task(rt.supervise())
            for _ in range(200):
                if len(delays) >= 5:
                    break
                await asyncio.sleep(0.01)
            assert delays[:5] == [(False, 0.02), (False, 0.04), (False, 0.04), (True, 0.01), (True, 0.01)]
            assert rt.watcher_status == "healthy"
            assert chain.max_active == 1
        finally:
            await rt.shutdown()
    asyncio.run(scenario())


# -- F1: unsupported record keeps blocking; bounded recovery from same checkpoint ----

def live_config(tmp_path):
    return AppConfig(mode="testnet-demo", database_path=str(tmp_path / "live.db"),
                     public_base_url="https://checkout.example.org", allowed_origins=(ORIGIN,),
                     receiver_address=_encode_test_only(LIVE_RECEIVER), receiver_owned=True, poll_interval=3600)


@contextmanager
def live_client(config, clock, chain, telegram):
    # M6D-R2: every live poll also reads the account state (no network: served by the fixture chain).
    with patch.object(ToncenterClient, "fetch_page", side_effect=chain.fetch_page), \
         patch.object(ToncenterClient, "fetch_account_state", side_effect=chain.fetch_account_state), \
         patch.object(ToncenterClient, "fetch_page_ascending", side_effect=chain.fetch_page_ascending), \
         patch.object(ToncenterClient, "watcher_min_interval", 0.0), \
         patch.object(TelegramHTTPTransport, "send_message", side_effect=telegram.send_message), \
         patch.object(TelegramHTTPTransport, "edit_message", side_effect=telegram.edit_message):
        app = create_app(config=config, clock=clock, chain_client=ToncenterClient(),
                         telegram_transport=TelegramHTTPTransport("fixture-not-a-real-token"),
                         webhook_secret=HOOK, live_services_authorized=True)
        with TestClient(app) as client:
            yield client, app.state.runtime


def onboard_and_order(client, rt, clock):
    update = {"message": {"text": "/start s_1", "from": {"id": 5001, "username": "tilldemo"},
                          "chat": {"id": 5001, "type": "private"}}}
    assert client.post("/telegram/webhook", headers={"X-Telegram-Bot-Api-Secret-Token": HOOK},
                       json=update).status_code == 200
    return rt.engine.create_order(1, 5001, "tilldemo", 500_000_000, "m6a-draft-1")["code"]


def unsupported(tx):
    tx["description"]["compute_ph"] = {"skipped": True}


def test_unsupported_record_blocks_restart_and_recovers_from_same_checkpoint_exactly_once(tmp_path, caplog):
    config = live_config(tmp_path)
    clock = ManualClock(START)
    chain, telegram = MockChainClient(), MockTelegramTransport()
    with OrderEngine(config.database_path, clock=clock) as engine:
        provision_testnet(engine, config, empty_capture(config, clock))  # M6D: audited empty_account boundary
    caplog.set_level(logging.WARNING, logger="till.runtime")
    with live_client(config, clock, chain, telegram) as (client, rt):
        code = onboard_and_order(client, rt, clock)
        token = Auth(rt.engine).issue_pairing_code()
        session = client.post("/pair", json={"pairing_code": token}).json()["session_token"]
        boundary = rt.engine.get_checkpoint(1)
        now = int(clock().timestamp())
        chain.append_payment(LIVE_RECEIVER, 200_000_000, code, chain_time=now)
        chain.append_payment(LIVE_RECEIVER, 100_000_000, code, chain_time=now, mutate=unsupported)
        chain.append_payment(LIVE_RECEIVER, 200_000_000, code, chain_time=now)
        for _ in range(3):  # bounded retries never skip, reset or partially apply
            assert client.portal.call(rt.poll) is False
            assert rt.engine.get_checkpoint(1) == boundary
            assert rt.engine.list_payments(1) == []
        diag = rt.watcher_diagnostics()
        assert diag["status"] == "error" and diag["blocked"] == "unsupported_record"
        assert diag["checkpoint_preserved"] is True and "no skip or reset" in diag["action"]
        assert "fixture-not-a-real-token" not in repr(diag) and "tilldemo" not in repr(diag)
        assert any("unsupported_record" in r.getMessage() for r in caplog.records)
        with client.websocket_connect("/ws", headers={"origin": ORIGIN}) as ws:
            ws.send_json({"type": "authenticate", "token": session})
            assert receive(ws, "snapshot")["watcher"]["status"] == "error"
            ws.send_json({"type": "prepare_charge"})
            assert "Watcher unavailable" in receive(ws, "error")["message"]
    # Restart: still blocked at the same preserved checkpoint, nothing recorded.
    with live_client(config, clock, chain, telegram) as (client, rt):
        assert rt.watcher_status == "error"
        assert rt.engine.get_checkpoint(1) == boundary
        assert rt.engine.list_payments(1) == []
        # Provider history becomes valid for the same identity (same hash/LT links).
        canonical = payments.canonical_address(LIVE_RECEIVER)
        chain._chains[canonical][1]["description"]["compute_ph"] = {"skipped": False, "success": True}
        assert client.portal.call(rt.poll) is True
        assert rt.watcher_status == "healthy" and rt.watcher_diagnostics()["blocked"] is None
        ledger = rt.engine.list_payments(1)
        assert len(ledger) == 3 and rt.engine.get_order(code)["status"] == "paid"
        head = chain.history(LIVE_RECEIVER)[-1]
        assert rt.engine.get_checkpoint(1).tx_lt == head["lt"]
        assert client.portal.call(rt.poll) is True  # dedup: no double count
        assert len(rt.engine.list_payments(1)) == 3
    with live_client(config, clock, chain, telegram) as (client, rt):
        assert rt.watcher_status == "healthy" and len(rt.engine.list_payments(1)) == 3


def test_permanently_unsupported_record_stays_blocked_under_capped_retries(tmp_path):
    config = live_config(tmp_path)
    clock = ManualClock(START)
    chain, telegram = MockChainClient(), MockTelegramTransport()
    with OrderEngine(config.database_path, clock=clock) as engine:
        provision_testnet(engine, config, empty_capture(config, clock))  # M6D: audited empty_account boundary
    with live_client(config, clock, chain, telegram) as (client, rt):
        code = onboard_and_order(client, rt, clock)
        boundary = rt.engine.get_checkpoint(1)
        chain.append_payment(LIVE_RECEIVER, 500_000_000, code, chain_time=int(clock().timestamp()),
                             mutate=unsupported)
        delays = []
        for _ in range(8):
            ok = client.portal.call(rt.poll)
            delays.append(rt.policy.record(ok))
        assert delays[-1] == rt.policy.cap  # capped, still retrying, never skipping
        assert rt.watcher_status == "error"
        assert rt.engine.get_checkpoint(1) == boundary
        assert rt.engine.list_payments(1) == []
        assert rt.engine.get_order(code)["status"] == "pending"


# -- F3/F4: single poller and no chain polls from commands --------------------------

def test_commands_never_poll_the_chain_and_pollers_never_overlap(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, _):
        chain = CountingChain(rt.chain, delay=0.02)
        rt.watcher._client = chain
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            _, order = confirm_new_order(ws)
            ws.send_json({"type": "cancel", "code": order["code"]})
            receive_until(ws, lambda m: m["type"] == "snapshot" and m["recent_terminal_orders"])
            assert chain.calls == 0

        async def many():
            return await asyncio.gather(*(rt.poll() for _ in range(4)), rt.cycle())
        assert all(client.portal.call(many))
        assert chain.calls == 5 and chain.max_active == 1


# -- F4: blocked network does not block public reads or commands --------------------

def test_blocked_chain_poll_keeps_public_reads_and_commands_responsive(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, _):
        gate, entered = threading.Event(), threading.Event()
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            _, order = confirm_new_order(ws)
            rt.watcher._client = CountingChain(rt.chain, gate=gate, entered=entered)
            pending = client.portal.start_task_soon(rt.poll)
            assert entered.wait(5)
            try:
                started = time.monotonic()
                assert client.get("/orders/" + order["code"]).status_code == 200
                assert client.get("/pay/" + order["code"]).status_code == 200
                assert client.get("/health").status_code == 200
                ws.send_json({"type": "request_snapshot"})
                assert receive(ws, "snapshot")["watcher"]["status"] == "healthy"  # fresh committed state
                ws.send_json({"type": "prepare_charge"})
                draft = receive(ws, "confirm")
                ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
                receive_until(ws, lambda m: m["type"] == "snapshot" and len(m["open_orders"]) == 2)
                assert time.monotonic() - started < 3
                assert not pending.done()
            finally:
                gate.set()
            assert pending.result(5) is True


class BlockingTelegram(MockTelegramTransport):
    def __init__(self):
        super().__init__()
        self.gate = threading.Event()
        self.active = 0
        self.max_active = 0

    async def _blocked(self, call):
        self.active += 1
        self.max_active = max(self.max_active, self.active)
        try:
            await asyncio.to_thread(self.gate.wait, 10)
            return await call()
        finally:
            self.active -= 1

    async def send_message(self, chat_id, text, reply_markup=None):
        return await self._blocked(lambda: MockTelegramTransport.send_message(self, chat_id, text, reply_markup))

    async def edit_message(self, chat_id, message_id, text, reply_markup=None):
        return await self._blocked(
            lambda: MockTelegramTransport.edit_message(self, chat_id, message_id, text, reply_markup))


def test_blocked_telegram_does_not_block_confirm_reads_and_late_delivery_is_broadcast(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, _), patch.object(main_module, "NOTIFY_WAIT", 0.05):
        blocking = BlockingTelegram()
        rt.bot._transport = blocking
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            started = time.monotonic()
            _, order = confirm_new_order(ws)
            assert time.monotonic() - started < 3
            assert client.get("/orders/" + order["code"]).status_code == 200
            ws.send_json({"type": "request_snapshot"})
            assert receive(ws, "snapshot")["open_orders"][0]["code"] == order["code"]
            assert rt.engine.get_order(order["code"])["telegram_sync_pending"]
            # Another command while the notifier is blocked coalesces, never overlaps.
            ws.send_json({"type": "cancel", "code": order["code"]})
            receive_until(ws, lambda m: m["type"] == "snapshot" and m["recent_terminal_orders"])
            blocking.gate.set()
            # Late completion publishes a fresh snapshot without a new command.
            receive_until(ws, lambda m: m["type"] == "snapshot", limit=4)
        for _ in range(100):
            if not rt.engine.get_order(order["code"])["telegram_sync_pending"]:
                break
            time.sleep(0.02)
        stored = rt.engine.get_order(order["code"])
        assert not stored["telegram_sync_pending"] and stored["telegram_error"] is None
        assert blocking.max_active == 1
        assert "CANCELLED" in blocking.messages[stored["telegram_message_id"]]["text"]
        assert len(blocking.messages) == 1  # one request message, edited in place


def test_single_flight_coalesces_requests_and_never_overlaps():
    async def scenario():
        gate = asyncio.Event()
        active = {"now": 0, "max": 0, "runs": 0}

        async def work():
            active["now"] += 1
            active["max"] = max(active["max"], active["now"])
            active["runs"] += 1
            await gate.wait()
            active["now"] -= 1
        flight = SingleFlight(work)
        first = flight.request()
        await asyncio.sleep(0)
        tickets = [flight.request() for _ in range(5)]
        assert await flight.wait(tickets[-1], 0.01) is False  # bounded wait gives up
        gate.set()
        assert await flight.wait(tickets[-1], 1) is True
        assert first == 1 and active["runs"] == 2 and active["max"] == 1
        errors = []

        async def failing():
            raise sqlite3.DatabaseError("disk image is malformed")
        broken = SingleFlight(failing, on_error=errors.append)
        assert await broken.wait(broken.request(), 1) is True
        assert len(errors) == 1  # observed, not silently dropped
    asyncio.run(scenario())


def test_stale_notification_ack_cannot_clear_newer_payment_state(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, _), patch.object(main_module, "NOTIFY_WAIT", 0.05):
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            _, order = confirm_new_order(ws)
        message_id = rt.engine.get_order(order["code"])["telegram_message_id"]
        blocking = BlockingTelegram()
        blocking.messages = rt.transport.messages
        blocking._next_id = rt.transport._next_id
        rt.bot._transport = blocking
        rt.chain.append_payment(rt.engine.get_seller(1)["wallet_address"], 200_000_000, order["code"],
                                chain_time=int(rt.engine.now().timestamp()))
        client.portal.call(rt.cycle)  # renders UNDERPAID; edit now blocked in flight
        rt.chain.append_payment(rt.engine.get_seller(1)["wallet_address"], 300_000_000, order["code"],
                                chain_time=int(rt.engine.now().timestamp()))
        client.portal.call(rt.poll)  # order becomes PAID while the UNDERPAID edit is in flight
        client.portal.call(rt.notify, 0)
        blocking.gate.set()
        for _ in range(100):
            stored = rt.engine.get_order(order["code"])
            if not stored["telegram_sync_pending"] and "PAID" in blocking.messages[message_id]["text"]:
                break
            time.sleep(0.02)
        stored = rt.engine.get_order(order["code"])
        assert stored["status"] == "paid" and not stored["telegram_sync_pending"]
        assert blocking.messages[message_id]["text"].startswith("PAID")
        assert blocking.max_active == 1


# -- F5: authorization versus transient close codes ----------------------------------

class FakeSocket:
    def __init__(self, *, delay=None, error=None):
        self.delay, self.error = delay, error
        self.sent, self.closed = [], []

    async def send_json(self, frame):
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        self.sent.append(frame)

    async def close(self, code=1000):
        self.closed.append(code)


def test_broadcast_close_codes_distinguish_auth_from_transient_failures(tmp_path):
    async def scenario():
        rt = make_runtime(tmp_path)
        try:
            with OrderEngine(tmp_path / "direct.db") as engine:
                code = Auth(engine).issue_pairing_code()
            token = rt.auth.pair(code)["session_token"]
            slow, broken, healthy = FakeSocket(delay=5), FakeSocket(error=RuntimeError("socket gone")), FakeSocket()
            for socket in (slow, broken, healthy):
                rt.clients[socket] = supervision.ClientChannel(socket, 1, token)
            with patch.object(supervision, "SEND_TIMEOUT", 0.02):
                started = time.monotonic()
                await rt.broadcast()
                assert time.monotonic() - started < 1  # slow client cannot stall others
            assert slow.closed == [1013] and broken.closed == [1011]
            assert healthy.sent and healthy.sent[-1]["type"] == "snapshot" and healthy.closed == []
            rt.auth.revoke_all()
            await rt.broadcast()
            assert healthy.closed == [4401] and healthy not in rt.clients
        finally:
            await rt.shutdown()
    asyncio.run(scenario())


def test_websocket_handshake_timeout_is_not_an_auth_rejection(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, _):
        with patch.object(main_module, "HANDSHAKE_TIMEOUT", 0.05):
            with client.websocket_connect("/ws") as ws:
                with pytest.raises(WebSocketDisconnect) as closed:
                    ws.receive_json()
                assert closed.value.code == 1013
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "authenticate", "token": "x" * 40})
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4401
        with pytest.raises(WebSocketDisconnect) as closed:
            with client.websocket_connect("/ws", headers={"origin": "https://untrusted.invalid"}):
                pass
        assert closed.value.code == 4403
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            rt.auth.revoke_all()
            ws.send_json({"type": "request_snapshot"})
            with pytest.raises(WebSocketDisconnect) as closed:
                ws.receive_json()
            assert closed.value.code == 4401


# -- F6: supervision, fault latching, cancellation and shutdown ----------------------

def run_supervised(tmp_path, inject, iterations=3):
    async def scenario():
        rt = make_runtime(tmp_path)
        try:
            assert await rt.cycle() is True
            rt.policy = PollPolicy(0.01, cap=0.02)
            rt.next_delay = 0.01
            calls = {"n": 0}
            original = rt.engine.expire_orders

            def expire(*args, **kwargs):
                calls["n"] += 1
                if calls["n"] == 1:
                    raise inject
                return original(*args, **kwargs)
            rt.engine.expire_orders = expire
            rt.supervisor = asyncio.create_task(rt.supervise())
            for _ in range(300):
                if calls["n"] >= iterations:
                    break
                await asyncio.sleep(0.01)
            assert not rt.supervisor.done()  # loop survived the injected failure
            return rt.watcher_status, rt.fault, rt.last_iteration_error
        finally:
            await rt.shutdown()
    return asyncio.run(scenario())


def test_transient_iteration_error_is_visible_then_recovers(tmp_path):
    status, fault, last = run_supervised(tmp_path, sqlite3.OperationalError("database is locked"))
    assert status == "healthy" and fault is None and last == "OperationalError"


def test_transient_iteration_error_blocks_until_next_verified_cycle(tmp_path):
    async def scenario():
        rt = make_runtime(tmp_path)
        try:
            assert await rt.cycle() is True
            rt.record_iteration_error(sqlite3.OperationalError("database is locked"))
            assert rt.watcher_status == "error" and rt.fault is None
            assert rt.watcher_diagnostics()["blocked"] == "watcher_internal"
            assert await rt.cycle() is True
            assert rt.watcher_status == "healthy"
        finally:
            await rt.shutdown()
    asyncio.run(scenario())


@pytest.mark.parametrize("error", [sqlite3.IntegrityError("constraint"), sqlite3.DatabaseError("malformed"),
                                   KeyError("unexpected bug"), RuntimeError("OrderEngine is closed")])
def test_storage_integrity_and_unknown_errors_latch_blocked_health(tmp_path, error):
    status, fault, _ = run_supervised(tmp_path, error)
    assert status == "error" and fault == f"runtime fault: {type(error).__name__}"


def test_dead_supervisor_and_cancellation_are_never_reported_healthy(tmp_path):
    async def scenario():
        rt = make_runtime(tmp_path)
        try:
            assert await rt.cycle() is True
            assert rt.watcher_status == "healthy"

            async def dies():
                raise SystemError("unexpected")
            rt.supervisor = asyncio.create_task(dies())
            await asyncio.sleep(0)
            await asyncio.sleep(0)
            assert rt.supervisor.done() and rt.watcher_status == "error"
            rt.supervisor = asyncio.create_task(rt.supervise())
            await asyncio.sleep(0)
            rt.supervisor.cancel()
            with pytest.raises(asyncio.CancelledError):
                await rt.supervisor  # cancellation propagates, not swallowed
            assert rt.watcher_status == "error"
        finally:
            await rt.shutdown()
    asyncio.run(scenario())


def test_shutdown_waits_for_delayed_poll_thread_before_closing_storage(tmp_path):
    async def scenario():
        rt = make_runtime(tmp_path)
        gate, entered = threading.Event(), threading.Event()
        rt.watcher._client = CountingChain(rt.chain, gate=gate, entered=entered)
        rt.supervisor = asyncio.create_task(rt.cycle())
        assert await asyncio.to_thread(entered.wait, 5)
        closing = asyncio.create_task(rt.shutdown())
        await asyncio.sleep(0.05)
        assert not closing.done() and not rt.engine_closed  # thread still uses SQLite
        assert rt.watcher_status == "error"
        gate.set()
        await asyncio.wait_for(closing, 5)
        assert rt.engine_closed and not rt.shutdown_incomplete
        assert rt._poll_future.done()
    asyncio.run(scenario())


def test_shutdown_leaves_storage_open_when_thread_outlives_join_bound(tmp_path):
    async def scenario():
        rt = make_runtime(tmp_path)
        gate, entered = threading.Event(), threading.Event()
        rt.watcher._client = CountingChain(rt.chain, gate=gate, entered=entered)
        task = asyncio.create_task(rt.poll())
        assert await asyncio.to_thread(entered.wait, 5)
        with patch.object(main_module, "SHUTDOWN_JOIN", 0.05):
            await rt.shutdown()
        assert rt.shutdown_incomplete and not rt.engine_closed
        gate.set()
        await asyncio.wait_for(task, 5)
        assert rt.engine.get_checkpoint(1) is not None  # storage still usable
        rt.engine.close()
    asyncio.run(scenario())


def test_lifespan_shutdown_with_supervised_loop_running(tmp_path):
    with mock_app(tmp_path, poll_interval=0.5) as (client, rt, token, _):
        assert rt.supervisor is not None and not rt.supervisor.done()
    assert rt.supervisor.done() and rt.engine_closed and not rt.shutdown_incomplete


# -- watcher/transport bounds (thread-backed polling must finish) ------------------

def poller_with_rows(count, **kwargs):
    engine = FakeEngine()
    engine.initialize_checkpoint(1, Checkpoint(None, None))
    client = MockChainClient()
    for index in range(count):
        client.append_payment(ADAPTER_RECEIVER, 100 + index, FULL_CODE)
    return engine, client, watcher.Watcher(engine, client, page_size=2, **kwargs)


def test_watcher_stop_request_fails_closed_between_pages():
    engine, client, poller = poller_with_rows(5)
    original = client.fetch_page

    def fetch(*args):
        poller.request_stop()
        return original(*args)
    client.fetch_page = fetch
    summary = poller.poll_once()
    assert summary["status"] == "error" and "stopped" in poller.last_error
    assert engine.process_calls == [] and engine.get_checkpoint(1) == Checkpoint(None, None)


def test_watcher_poll_deadline_fails_closed_without_partial_batch():
    mono = FakeMonotonic()
    engine, client, poller = poller_with_rows(5, max_poll_seconds=10, monotonic=mono)
    original = client.fetch_page

    def fetch(*args):
        mono.advance(6)
        return original(*args)
    client.fetch_page = fetch
    assert poller.poll_once()["status"] == "error" and "deadline" in poller.last_error
    assert engine.process_calls == []
    engine2, client2, fast = poller_with_rows(5, max_poll_seconds=10, monotonic=FakeMonotonic())
    assert fast.poll_once()["status"] == "healthy" and len(engine2.process_calls) == 1


def test_toncenter_total_deadline_unblocks_trickling_response():
    class Sock:
        def __init__(self):
            self.down = threading.Event()

        def shutdown(self, how):
            self.down.set()

    class Connection:
        def __init__(self, host, timeout):
            self.sock = Sock()

        def request(self, *args, **kwargs):
            pass

        def getresponse(self):
            assert self.sock.down.wait(5), "watchdog never fired"
            raise OSError("socket shut down")

        def close(self):
            pass
    client = ToncenterClient(timeout=0.05, total_timeout=0.1)
    with patch("app.watcher.http.client.HTTPSConnection", Connection):
        started = time.monotonic()
        with pytest.raises(watcher.WatcherNetworkError, match="total deadline"):
            client.fetch_page(ADAPTER_RECEIVER, 1)
        assert time.monotonic() - started < 2
    with pytest.raises(ValueError):
        ToncenterClient(timeout=10, total_timeout=5)
    with pytest.raises(ValueError):
        ToncenterClient(timeout=10, total_timeout=61)


# Manager review: failures caught inside the watcher must reach supervision.
@pytest.mark.parametrize("failure,latched", [
    (sqlite3.OperationalError("database is locked"), False),
    (sqlite3.OperationalError("disk I/O error"), True),
    (sqlite3.IntegrityError("constraint failed"), True),
    (RuntimeError("worker bug"), True),
])
def test_poll_thread_failure_classification_persists_after_recovery(tmp_path, failure, latched):
    async def scenario():
        rt = make_runtime(tmp_path)
        try:
            with patch.object(rt.engine, "get_seller", side_effect=failure):
                assert await rt.poll() is False
            assert (rt.fault is not None) is latched
            assert rt.watcher.last_failure is failure
            assert await rt.poll() is True
            assert rt.watcher.last_failure is None
            assert (rt.fault is not None) is latched
        finally:
            await rt.shutdown()
    asyncio.run(scenario())


@pytest.mark.parametrize("stop", [True, False])
def test_final_history_page_stop_or_deadline_never_commits(stop):
    mono = FakeMonotonic()
    engine, client, poller = poller_with_rows(1, max_poll_seconds=10, monotonic=mono)
    original = client.fetch_page
    def fetch(*args):
        rows = original(*args)
        if stop:
            poller.request_stop()
        else:
            mono.advance(11)
        return rows
    client.fetch_page = fetch
    assert poller.poll_once()["status"] == "error"
    assert engine.process_calls == []
    assert engine.get_checkpoint(1) == Checkpoint(None, None)


def test_payment_page_obeys_injected_application_clock(tmp_path):
    with mock_app(tmp_path) as (client, rt, token, clock):
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            _, order = confirm_new_order(ws)
            page = client.get("/pay/" + order["code"])
            assert "amount=500000000" in page.text
            clock.advance(minutes=10)
            page = client.get("/pay/" + order["code"])
            assert "amount=500000000" not in page.text


def test_toncenter_rejects_success_after_deadline():
    class Timer:
        def __init__(self, seconds, callback):
            self.callback = callback
        def start(self):
            self.callback()
        def cancel(self):
            pass
    class Response:
        status = 200
        def read(self, size):
            return b'{"transactions": []}'
    class Connection:
        sock = None
        def __init__(self, *args, **kwargs):
            pass
        def request(self, *args, **kwargs):
            pass
        def getresponse(self):
            return Response()
        def close(self):
            pass
    with patch("app.watcher.threading.Timer", Timer), patch("app.watcher.http.client.HTTPSConnection", Connection):
        with pytest.raises(watcher.WatcherNetworkError, match="total deadline"):
            ToncenterClient().fetch_page(ADAPTER_RECEIVER, 1)
