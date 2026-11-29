"""M9 multi-merchant acceptance (docs/72 §11, backend-observable items) with two synthetic merchants
that have separate wallets and datasets, plus the §2 identity rules, the §4 wallet/time-zone
validation, the §5 HTTP API, §6 Telegram onboarding, §7 payment routing and the §9 operator CLI.

Synthetic data, mock chain, mock Telegram and temporary files only; no network, no paid API and no
real transaction. Merchant 1 is the migrated/provisioned "Sam's Coffee (SIMULATION)" (Asia/Dubai);
merchant 2 is "Noor Bakery (SIMULATION)" (Europe/London) on ``SYNTHETIC_RECEIVER_2``.
"""
from __future__ import annotations

import json
import logging
import os
import sqlite3
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app import merchant_contracts as mc
from app import merchants
from app.auth import Auth
from app.config import AppConfig
from app.main import CAPABILITIES, create_app
from app.mock_state import PersistentMockChain
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.payments import _encode_test_only
from app.provision import (FIXTURE_TELEGRAM_IDS, SYNTHETIC_RECEIVER_2, add_demo_customers, add_two_merchants,
                           provision_mock, telegram_start)
from app.telegram import BotAdapter

BACKEND = Path(__file__).resolve().parents[1]
#: 21:00 UTC = 01:00 next day in Dubai, 21:00 the same day in London: the two business days differ.
START = datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)
DUBAI_DAY, LONDON_DAY = "2026-11-28", "2026-11-27"
FORMAT = {"encoding": "s16le", "sample_rate": 16000, "channels": 1, "sample_width_bits": 16}
SEED_12 = "abandon ability able about above absent absorb abstract absurd abuse access accident"
SEED_24 = " ".join([SEED_12] * 2)
PRIV_64 = "9f" * 32
PRIV_128 = "a1" * 64
FRESH_WALLET = "0:" + "4" * 64
TOKEN_RE_FIELDS = ("session_token", "expires_at", "merchant")


def auth(token):
    return {"Authorization": f"Bearer {token}"}


class World:
    def __init__(self, client, rt, database, clock, keys, tokens):
        self.client, self.rt, self.database, self.clock = client, rt, database, clock
        self.keys, self.tokens = keys, tokens
        self._sockets = []

    def close_all(self):
        from contextlib import suppress
        for manager in reversed(self._sockets):
            with suppress(BaseException):
                manager.__exit__(None, None, None)
        self._sockets.clear()

    def pair(self, seller):
        code = self.client.post(mc.ROUTE_PAIRING_CODE, headers=auth(self.keys[seller]), json={}).json()["pairing_code"]
        response = self.client.post("/pair", json={"pairing_code": code})
        assert response.status_code == 200, response.text
        return response.json()

    def ws(self, seller=None, token=None):
        manager = self.client.websocket_connect("/ws")
        socket = manager.__enter__()
        self._sockets.append(manager)
        socket.send_json({"type": "authenticate", "token": token or self.tokens[seller]})
        first = socket.receive_json()
        assert first["type"] == "snapshot", first
        return socket, first


def build_world(tmp_path, *, bot_username=None, aliases=None):
    clock = ManualClock(START)
    database = tmp_path / "till.db"
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
        key1 = merchants.new_key()
        engine.set_merchant_key(1, merchants.key_hash(key1))  # == `python -m app.cli merchant-key --merchant 1`
    add_demo_customers(database)
    key_file = tmp_path / "m2.key"
    result = add_two_merchants(database, key_file=key_file)
    key2 = key_file.read_text().strip()
    assert result["merchant"]["id"] == 2
    config = AppConfig(database_path=str(database), poll_interval=3600, telegram_bot_username=bot_username)
    app = create_app(config=config, clock=clock, voice_aliases=aliases)
    return app, database, clock, {1: key1, 2: key2}


@pytest.fixture
def world(tmp_path):
    app, database, clock, keys = build_world(tmp_path)
    with TestClient(app) as client:
        w = World(client, app.state.runtime, database, clock, keys, {})
        w.tokens = {1: w.pair(1)["session_token"], 2: w.pair(2)["session_token"]}
        try:
            yield w
        finally:
            w.close_all()


def receive(ws, kind, limit=20):
    for _ in range(limit):
        frame = ws.receive_json()
        if frame["type"] == kind:
            return frame
    raise AssertionError(kind)


def charge(ws, customer_id, amount):
    ws.send_json({"type": "prepare_charge", "customer_id": customer_id, "amount_nano": str(amount)})
    draft = receive(ws, "confirm")
    ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
    receive(ws, "snapshot")
    return draft


def orders_of(rt, seller):
    with rt.engine.transaction() as conn:
        return [dict(r) for r in conn.execute("SELECT * FROM orders WHERE seller_id = ? ORDER BY created_at, code",
                                              (seller,))]


def closes_with(socket, code):
    with pytest.raises(WebSocketDisconnect) as closed:
        for _ in range(5):
            socket.send_json({"type": "request_snapshot"})
            socket.receive_json()
    assert closed.value.code == code


def detail(response):
    body = response.json()["detail"]
    assert set(body) == {"code", "message"} and body["code"] in mc.MERCHANT_ERROR_CODES
    return body


# =========================================================================== §11.1 register and pair

def test_register_through_the_console_and_pair_independently(world):
    c = world.client
    response = c.post(mc.ROUTE_REGISTER, json={"display_name": "  Kiosk   Three ", "wallet_address": FRESH_WALLET.upper()
                                               .replace("0X", "0x"), "timezone": "America/New_York"})
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"merchant", "merchant_key"}
    profile, key = body["merchant"], body["merchant_key"]
    assert tuple(profile) == mc.PROFILE_FIELDS
    assert profile["id"] == 3 and profile["display_name"] == "Kiosk Three" and profile["status"] == "active"
    assert profile["wallet_address"] == FRESH_WALLET and profile["wallet_short"] == "0:4444…4444"
    assert profile["timezone"] == "America/New_York" and profile["onboarding_link"] is None
    assert profile["onboarding_payload"].startswith("m_") and merchants.is_slug(profile["onboarding_payload"][2:])
    assert merchants.is_key_shape(key) and len(key) == mc.MERCHANT_KEY_LENGTH
    me = c.get(mc.ROUTE_ME, headers=auth(key))
    assert me.status_code == 200 and me.json() == {"merchant": profile}
    # Profile + credential + simulation_empty boundary + checkpoint exist together.
    assert world.rt.engine.get_checkpoint(3) is not None
    assert world.rt.engine.boundary_summary(3)["kind"] == "simulation_empty"
    assert world.rt.watcher_status_for(3) == "healthy"  # first poll ran during registration
    # The key is never stored in clear.
    dump = "\n".join(world.rt.engine._conn.iterdump())
    assert key not in dump and merchants.key_hash(key) in dump
    # Pair the new merchant's glasses through its console.
    code = c.post(mc.ROUTE_PAIRING_CODE, headers=auth(key), json={}).json()
    assert set(code) == {"pairing_code", "expires_at"} and len(code["pairing_code"]) == 6
    paired = c.post("/pair", json={"pairing_code": code["pairing_code"]}).json()
    assert tuple(paired) == TOKEN_RE_FIELDS
    assert paired["merchant"] == {"id": 3, "display_name": "Kiosk Three", "wallet_short": "0:4444…4444",
                                  "timezone": "America/New_York"}
    ws, snapshot = world.ws(token=paired["session_token"])
    assert snapshot["merchant"] == paired["merchant"] and snapshot["customers"] == []
    assert snapshot["timezone"] == "America/New_York" and snapshot["watcher"]["status"] == "healthy"


def test_merchant_one_is_paired_by_the_cli_path_and_merchant_two_by_the_console(world):
    code = Auth(world.rt.engine).issue_pairing_code()  # what `python -m app.cli pair` prints (default 1)
    paired = world.client.post("/pair", json={"pairing_code": code}).json()
    assert paired["merchant"] == {"id": 1, "display_name": "Sam's Coffee (SIMULATION)",
                                  "wallet_short": "0:1111…1111", "timezone": "Asia/Dubai"}
    ws1, s1 = world.ws(1)
    ws2, s2 = world.ws(2)
    assert s1["merchant"]["id"] == 1 and s2["merchant"] == {"id": 2, "display_name": mc.FIXTURE_MERCHANT_2_NAME,
                                                             "wallet_short": "0:2222…2222", "timezone": "Europe/London"}
    for snap in (s1, s2):
        assert mc.CAPABILITY in snap["capabilities"] and list(CAPABILITIES) == snap["capabilities"]
        assert snap["watcher"]["status"] == "healthy"


def test_onboarding_link_uses_the_configured_bot_username(tmp_path):
    app, *_ , keys = build_world(tmp_path, bot_username="@till_demo_bot")
    with TestClient(app) as client:
        profile = client.get(mc.ROUTE_ME, headers=auth(keys[2])).json()["merchant"]
        assert profile["onboarding_link"] == f"https://t.me/till_demo_bot?start={profile['onboarding_payload']}"
    with pytest.raises(ValueError, match="TILL_TELEGRAM_BOT_USERNAME"):
        AppConfig(telegram_bot_username="bad name!")
    assert AppConfig.from_env({"TILL_TELEGRAM_BOT_USERNAME": "till_bot"}).telegram_bot_username == "till_bot"


# =========================================================================== §4 wallet and configuration

@pytest.mark.parametrize("wallet, code", [
    (SEED_12, "seed_phrase_refused"), (SEED_24, "seed_phrase_refused"), ("  " + SEED_12.upper() + "  ", "seed_phrase_refused"),
    (PRIV_64, "private_key_refused"), (PRIV_128, "private_key_refused"), ("0x" + PRIV_64, "private_key_refused"),
    (PRIV_64.upper(), "private_key_refused"),
])
def test_key_material_is_refused_and_never_echoed_logged_or_stored(world, caplog, wallet, code):
    caplog.set_level(logging.DEBUG)
    response = world.client.post(mc.ROUTE_REGISTER, json={"display_name": "X", "wallet_address": wallet,
                                                          "timezone": "UTC"})
    assert response.status_code == 400
    assert detail(response) == {"code": code, "message": mc.KEY_MATERIAL_MESSAGE}
    secret_parts = [wallet.strip(), PRIV_64, PRIV_128] + [w for w in SEED_12.split() if len(w) > 4]
    for part in secret_parts:
        if part.lower() in wallet.lower():
            assert part.lower() not in response.text.lower()
            assert part.lower() not in caplog.text.lower()
            assert part.lower() not in "\n".join(world.rt.engine._conn.iterdump()).lower()
    assert [m["id"] for m in world.rt.engine.merchants()] == [1, 2]


def test_engine_refuses_key_material_without_echo_in_the_exception():
    for wallet in (SEED_12, PRIV_64):
        with pytest.raises(merchants.MerchantError) as refused:
            merchants.validate_wallet(wallet)
        assert wallet not in str(refused.value) and wallet not in repr(refused.value.args)


def test_wallet_forms(world):
    c = world.client
    friendly = _encode_test_only(FRESH_WALLET)
    ok = c.post(mc.ROUTE_REGISTER, json={"display_name": "Friendly", "wallet_address": friendly, "timezone": "UTC"})
    assert ok.status_code == 201 and ok.json()["merchant"]["wallet_address"] == FRESH_WALLET
    # Mainnet-flagged friendly form of the same account: refused (test-only tags only).
    import base64
    import binascii
    payload = bytes([0x11, 0]) + bytes.fromhex("5" * 64)
    mainnet = base64.urlsafe_b64encode(payload + binascii.crc_hqx(payload, 0).to_bytes(2, "big")).decode()
    bad_crc = friendly[:-2] + ("AA" if friendly[-2:] != "AA" else "BB")
    for wallet in (mainnet, bad_crc, "0:" + "5" * 63, "2:" + "5" * 64, "", None, 7, "hello world", "EQ" + "x" * 30):
        world.client.app.state.register_attempts.clear()  # the per-process rate limit is tested separately
        response = c.post(mc.ROUTE_REGISTER, json={"display_name": "X", "wallet_address": wallet, "timezone": "UTC"})
        assert response.status_code == 400 and detail(response)["code"] == "invalid_wallet", wallet


def test_wallet_in_use_display_name_timezone_and_unsupported_fields(world):
    c = world.client

    def register(**body):
        payload = {"display_name": "Valid", "wallet_address": FRESH_WALLET, "timezone": "UTC"}
        payload.update(body)
        return c.post(mc.ROUTE_REGISTER, json={k: v for k, v in payload.items() if v is not ...})
    for wallet in (SYNTHETIC_RECEIVER, SYNTHETIC_RECEIVER_2):
        response = register(wallet_address=wallet)
        assert response.status_code == 409 and detail(response)["code"] == "wallet_in_use"
    assert detail(register(display_name=""))["code"] == "invalid_display_name"
    assert detail(register(display_name="x" * 65))["code"] == "invalid_display_name"
    assert detail(register(timezone="Mars/Olympus"))["code"] == "invalid_timezone"


def test_register_rate_limit_and_unsupported_identity_fields(world):
    c = world.client
    body = {"display_name": "Valid", "wallet_address": FRESH_WALLET, "timezone": "UTC", "seller_id": 1}
    response = c.post(mc.ROUTE_REGISTER, json=body)
    assert response.status_code == 400 and detail(response)["code"] == "unsupported_field"
    for _ in range(mc.REGISTER_LIMIT - 1):
        assert c.post(mc.ROUTE_REGISTER, json={"display_name": "", "wallet_address": "", "timezone": ""}
                      ).status_code == 400
    limited = c.post(mc.ROUTE_REGISTER, json={"display_name": "V", "wallet_address": FRESH_WALLET, "timezone": "UTC"})
    assert limited.status_code == 429 and detail(limited)["code"] == "rate_limited"
    assert c.post(mc.ROUTE_REGISTER, content="{not json", headers={"Content-Type": "application/json"}).status_code == 429  # still limited, nothing parsed


def test_registration_is_404_in_testnet_demo(tmp_path):
    from test_m4_application import config_for, empty_capture, live_client
    from app.provision import provision_testnet
    from app.telegram import MockTelegramTransport
    from app.watcher import MockChainClient
    config = config_for(tmp_path)
    clock = ManualClock(START)
    with OrderEngine(config.database_path, clock=clock) as engine:
        provision_testnet(engine, config, empty_capture(config, clock))
        assert engine.merchant(1)["timezone"] == "Asia/Dubai"  # the audited boundary path creates the profile
    with live_client(config, clock, MockChainClient(), MockTelegramTransport()) as (client, rt):
        response = client.post(mc.ROUTE_REGISTER, json={"display_name": "X", "wallet_address": FRESH_WALLET,
                                                         "timezone": "UTC"})
        assert response.status_code == 404
        assert rt.engine.merchants()[0]["id"] == 1 and len(rt.engine.merchants()) == 1
        code = rt.auth.issue_pairing_code()
        paired = client.post("/pair", json={"pairing_code": code}).json()
        assert paired["merchant"]["id"] == 1


def test_profile_edit_and_wallet_immutability(world):
    c, key = world.client, world.keys[2]
    response = c.post(mc.ROUTE_PROFILE, headers=auth(key), json={"display_name": "Noor Bakery Two",
                                                                 "timezone": "Asia/Tokyo"})
    assert response.status_code == 200
    assert response.json()["merchant"]["display_name"] == "Noor Bakery Two"
    assert response.json()["merchant"]["timezone"] == "Asia/Tokyo"
    immutable = c.post(mc.ROUTE_PROFILE, headers=auth(key), json={"wallet_address": FRESH_WALLET})
    assert immutable.status_code == 400 and detail(immutable)["code"] == "wallet_immutable"
    assert detail(c.post(mc.ROUTE_PROFILE, headers=auth(key), json={"timezone": "Nowhere/Zone"}))["code"] == \
        "invalid_timezone"
    assert detail(c.post(mc.ROUTE_PROFILE, headers=auth(key), json={"display_name": None}))["code"] == \
        "invalid_display_name"
    assert detail(c.post(mc.ROUTE_PROFILE, headers=auth(key), json={"merchant_id": 1}))["code"] == "unsupported_field"
    assert world.rt.engine.merchant(2)["wallet_address"] == SYNTHETIC_RECEIVER_2
    assert world.rt.engine.merchant(1)["display_name"] == "Sam's Coffee (SIMULATION)"  # never the other merchant
    with pytest.raises(sqlite3.IntegrityError):
        world.rt.engine._conn.execute("UPDATE sellers SET wallet_address = ? WHERE id = 2", (FRESH_WALLET,))


# =========================================================================== §11.6 unauthorized access

UNAUTHORIZED_ROUTES = [("get", "/seller/today"), ("get", "/seller/readiness"), ("get", "/demo/messages"),
                       ("post", "/demo/transactions")]
CONSOLE_ROUTES = [("get", mc.ROUTE_ME), ("post", mc.ROUTE_PROFILE), ("post", mc.ROUTE_PAIRING_CODE),
                  ("post", mc.ROUTE_REVOKE_SESSIONS)]


def call(client, method, path, token):
    headers = {} if token is None else auth(token)
    return client.get(path, headers=headers) if method == "get" else client.post(path, headers=headers, json={})


@pytest.mark.parametrize("which", ["none", "bad", "merchant_key"])
def test_session_routes_and_socket_deny_everything_but_a_session(world, which):
    token = {"none": None, "bad": "x" * 43, "merchant_key": world.keys[1]}[which]
    for method, path in UNAUTHORIZED_ROUTES:
        assert call(world.client, method, path, token).status_code == 401, (path, which)
    with world.client.websocket_connect("/ws") as socket:
        socket.send_json({"type": "authenticate", "token": token})
        with pytest.raises(WebSocketDisconnect) as closed:
            socket.receive_json()
        assert closed.value.code == 4401
    logout = world.client.post(mc.ROUTE_LOGOUT, headers={} if token is None else auth(token), json={})
    assert logout.status_code == 401 and detail(logout)["code"] == "unauthorized"


@pytest.mark.parametrize("which", ["none", "bad", "session", "other_prefix"])
def test_console_routes_deny_everything_but_a_merchant_key(world, which):
    token = {"none": None, "bad": mc.MERCHANT_KEY_PREFIX + "A" * 43, "session": world.tokens[2],
             "other_prefix": "till_mx_" + world.keys[2][len(mc.MERCHANT_KEY_PREFIX):]}[which]
    for method, path in CONSOLE_ROUTES:
        response = call(world.client, method, path, token)
        assert response.status_code == 401 and detail(response)["code"] == "unauthorized", (path, which)


def test_revoked_and_logged_out_sessions_are_denied(world):
    c = world.client
    second = world.pair(2)["session_token"]  # a second pair of glasses for merchant 2
    socket, _ = world.ws(token=second)
    assert c.post(mc.ROUTE_LOGOUT, headers=auth(second), json={}).json() == {"ok": True}
    assert c.get("/seller/today", headers=auth(second)).status_code == 401
    closes_with(socket, 4401)
    assert c.get("/seller/today", headers=auth(world.tokens[2])).status_code == 200  # only that session
    socket2, _ = world.ws(2)
    revoked = c.post(mc.ROUTE_REVOKE_SESSIONS, headers=auth(world.keys[2]), json={}).json()
    assert revoked == {"revoked": 1}
    assert c.get("/seller/today", headers=auth(world.tokens[2])).status_code == 401
    closes_with(socket2, 4401)
    assert c.get("/seller/today", headers=auth(world.tokens[1])).status_code == 200  # never another merchant's
    assert c.post(mc.ROUTE_LOGOUT, headers=auth(second), json={}).status_code == 401


def test_a_suspended_merchant_is_denied_everywhere(world):
    c = world.client
    code = c.post(mc.ROUTE_PAIRING_CODE, headers=auth(world.keys[2]), json={}).json()["pairing_code"]
    socket, _ = world.ws(2)
    world.rt.engine.set_merchant_status(2, "suspended")
    response = c.get(mc.ROUTE_ME, headers=auth(world.keys[2]))
    assert response.status_code == 401 and detail(response)["code"] == "merchant_inactive"
    assert c.get("/seller/today", headers=auth(world.tokens[2])).status_code == 401
    closes_with(socket, 4401)
    assert c.post("/pair", json={"pairing_code": code}).status_code == 401
    slug = world.rt.engine.merchant(2)["onboarding_slug"]
    joined = telegram_start(world.rt.engine, "m_" + slug, 4242, "late_joiner")
    assert joined["action"] == "ignored"
    with pytest.raises(Exception, match="not active"):
        Auth(world.rt.engine).issue_pairing_code(2)
    world.client.portal.call(world.rt.poll)
    assert 2 not in world.rt.watches  # a suspended merchant is no longer polled
    assert c.get("/seller/today", headers=auth(world.tokens[1])).status_code == 200
    world.rt.engine.set_merchant_status(2, "active")
    assert c.get(mc.ROUTE_ME, headers=auth(world.keys[2])).status_code == 200


def test_pairing_codes_are_per_merchant(world):
    rt = world.rt
    code1 = rt.auth.issue_pairing_code(1)
    code2 = rt.auth.issue_pairing_code(2)
    code2b = rt.auth.issue_pairing_code(2)  # consumes only merchant 2's earlier code
    assert world.client.post("/pair", json={"pairing_code": code2}).status_code == 401
    assert world.client.post("/pair", json={"pairing_code": code2b}).json()["merchant"]["id"] == 2
    assert world.client.post("/pair", json={"pairing_code": code1}).json()["merchant"]["id"] == 1
    with rt.engine.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM pairing_codes WHERE consumed_at IS NULL").fetchone()[0] == 0


def test_wrong_codes_burn_every_open_code_after_five_and_the_global_limit_holds(world):
    rt = world.rt
    rt.auth._attempts.clear()
    code1, code2 = rt.auth.issue_pairing_code(1), rt.auth.issue_pairing_code(2)
    wrong = next(c for c in ("000000", "111111", "222222") if c not in (code1, code2))
    for _ in range(5):
        assert world.client.post("/pair", json={"pairing_code": wrong}).status_code == 401
    assert world.client.post("/pair", json={"pairing_code": code1}).status_code == 429
    world.clock.advance(seconds=61)
    assert world.client.post("/pair", json={"pairing_code": code1}).status_code == 401  # burned after 5 misses
    assert world.client.post("/pair", json={"pairing_code": code2}).status_code == 401


def test_body_identity_fields_are_ignored_and_foreign_customers_refused(world):
    ws2, _ = world.ws(2)
    ws2.send_json({"type": "prepare_charge", "customer_id": 1001, "amount_nano": "700000000", "seller_id": 1,
                   "merchant_id": 1})
    draft = receive(ws2, "confirm")
    ws2.send_json({"type": "confirm", "draft_id": draft["draft_id"], "seller_id": 1})
    receive(ws2, "snapshot")
    assert [o["amount_nano"] for o in orders_of(world.rt, 2)] == [700_000_000]
    assert all(o["amount_nano"] != 700_000_000 for o in orders_of(world.rt, 1))
    bob = 1003  # merchant 1 only
    ws2.send_json({"type": "prepare_charge", "customer_id": bob, "amount_nano": "100"})
    assert receive(ws2, "error")["message"] == "Invalid customer"


# =========================================================================== §11.2-3 isolation and shared customers

def test_each_merchant_sees_only_its_own_customers_orders_payments_and_history(world):
    ws1, s1 = world.ws(1)
    ws2, s2 = world.ws(2)
    roster1 = {c["username"] for c in s1["customers"]}
    roster2 = {c["username"] for c in s2["customers"]}
    assert {"alex", "maria_santos", "bob"} <= roster1 and "lina_k" not in roster1
    assert roster2 == {"alex", "maria_santos", "lina_k"}
    charge(ws1, 1001, 1_000_000_000)  # alex is a member of both merchants
    charge(ws2, 1001, 2_000_000_000)
    charge(ws2, FIXTURE_TELEGRAM_IDS["lina_k"], 300_000_000)
    [order1] = orders_of(world.rt, 1)
    order2 = orders_of(world.rt, 2)
    assert order1["customer_id"] == 1001 and {o["customer_id"] for o in order2} == {1001, 1009}
    ws1.send_json({"type": "request_snapshot"})
    snap1 = receive(ws1, "snapshot")
    ws2.send_json({"type": "request_snapshot"})
    snap2 = receive(ws2, "snapshot")
    assert [o["code"] for o in snap1["open_orders"]] == [order1["code"]]
    assert {o["code"] for o in snap2["open_orders"]} == {o["code"] for o in order2}
    # Cross-merchant get_order / cancel / history.
    ws2.send_json({"type": "get_order", "code": order1["code"]})
    assert receive(ws2, "error")["message"] == "Unknown order"
    ws2.send_json({"type": "cancel", "code": order1["code"]})
    assert receive(ws2, "error")["message"] == "Unknown order"
    assert world.rt.engine.get_order(order1["code"])["status"] == "pending"
    ws1.send_json({"type": "get_order", "code": order2[0]["code"]})
    assert receive(ws1, "error")["message"] == "Unknown order"
    ws2.send_json({"type": "list_orders"})
    assert {o["code"] for o in receive(ws2, "orders_page")["orders"]} == {o["code"] for o in order2}
    ws1.send_json({"type": "list_orders"})
    assert [o["code"] for o in receive(ws1, "orders_page")["orders"]] == [order1["code"]]
    ws2.send_json({"type": "get_order", "code": order2[0]["code"]})
    assert receive(ws2, "order_detail")["order"]["code"] == order2[0]["code"]
    # /demo/transactions cannot pay the other merchant's order.
    foreign = world.client.post("/demo/transactions", headers=auth(world.tokens[2]),
                                json={"code": order1["code"], "amount_nano": "1000000000"})
    assert foreign.status_code == 404


def test_payments_reconcile_to_the_correct_merchant_and_a_foreign_code_never_allocates(world):
    ws1, _ = world.ws(1)
    ws2, _ = world.ws(2)
    charge(ws1, 1001, 1_000_000_000)
    charge(ws2, 1001, 2_000_000_000)
    [a] = orders_of(world.rt, 1)
    [b] = orders_of(world.rt, 2)
    c = world.client
    # A payment to B's wallet carrying A's order code: classified for B, never allocated to A.
    world.rt.chain.append_payment(SYNTHETIC_RECEIVER_2, 1_000_000_000, a["code"],
                                  chain_time=int(world.clock().timestamp()))
    # A 1-nano own payment for B runs the serialized cycle that also ingests the foreign-code receipt.
    c.post("/demo/transactions", headers=auth(world.tokens[2]), json={"code": b["code"], "amount_nano": "1"})
    assert world.rt.engine.get_order(a["code"])["status"] == "pending"
    assert world.rt.engine.get_order(a["code"])["received_nano"] == "0"
    payments2 = world.rt.engine.list_payments(2)
    foreign = [p for p in payments2 if p["referenced_code"] == a["code"]]
    assert len(foreign) == 1 and foreign[0]["classification"] == "unknown_code" and foreign[0]["order_code"] is None
    assert foreign[0]["receiving_account"] == SYNTHETIC_RECEIVER_2 and world.rt.engine.list_payments(1) == []
    # Each merchant's own mock payment settles only its own order.
    paid_a = c.post("/demo/transactions", headers=auth(world.tokens[1]),
                    json={"code": a["code"], "amount_nano": "1000000000"}).json()
    paid_b = c.post("/demo/transactions", headers=auth(world.tokens[2]),
                    json={"code": b["code"], "amount_nano": "1999999999"}).json()
    assert paid_a["order"]["status"] == "paid" and paid_b["order"]["status"] == "paid"
    assert {p["receiving_account"] for p in world.rt.engine.list_payments(1)} == {SYNTHETIC_RECEIVER}
    assert {p["receiving_account"] for p in world.rt.engine.list_payments(2)} == {SYNTHETIC_RECEIVER_2}
    assert world.rt.chain.history(SYNTHETIC_RECEIVER)[-1]["in_msg"]["value"] == "1000000000"
    ws2.send_json({"type": "request_snapshot"})
    problems = receive(ws2, "snapshot")["problems"]
    assert any(p["kind"] == "unknown_code" and p["referenced_code"] == a["code"] for p in problems)
    ws1.send_json({"type": "request_snapshot"})
    assert not receive(ws1, "snapshot")["problems"]


def test_today_uses_each_merchants_time_zone(world):
    c = world.client
    ws1, s1 = world.ws(1)
    ws2, s2 = world.ws(2)
    assert (s1["business_date"], s1["timezone"]) == (DUBAI_DAY, "Asia/Dubai")
    assert (s2["business_date"], s2["timezone"]) == (LONDON_DAY, "Europe/London")
    charge(ws1, 1001, 3_000_000_000)
    charge(ws2, 1001, 5_000_000_000)
    [a], [b] = orders_of(world.rt, 1), orders_of(world.rt, 2)
    c.post("/demo/transactions", headers=auth(world.tokens[1]), json={"code": a["code"], "amount_nano": "3000000000"})
    c.post("/demo/transactions", headers=auth(world.tokens[2]), json={"code": b["code"], "amount_nano": "5000000000"})
    assert c.get("/seller/today", headers=auth(world.tokens[1])).json() == \
        {"business_date": DUBAI_DAY, "timezone": "Asia/Dubai", "count": 1, "total_nano": "3000000000"}
    assert c.get("/seller/today", headers=auth(world.tokens[2])).json() == \
        {"business_date": LONDON_DAY, "timezone": "Europe/London", "count": 1, "total_nano": "5000000000"}
    # Ask Till TODAY_SALES: each merchant's own total in its own time zone.
    sales1 = ask(ws1, "How much did I make today?")
    sales2 = ask(ws2, "How much did I make today?")
    assert sales1["query"] == sales2["query"] == "TODAY_SALES"
    assert sales1["lines"] == ["Paid today: 1 order", "Total: 3 GRAM", f"Business day {DUBAI_DAY} (Dubai)"]
    assert sales2["lines"] == ["Paid today: 1 order", "Total: 5 GRAM", f"Business day {LONDON_DAY} (London)"]
    status = ask(ws2, "Has Alex paid?")
    assert "Paid today: 1 (5 GRAM)" in status["lines"]
    # 3 hours later London is still on 27 Nov, Dubai already past midnight -> same sales day for Dubai.
    world.clock.advance(hours=3)  # 00:00 UTC: London rolls over to 28 Nov
    assert c.get("/seller/today", headers=auth(world.tokens[2])).json()["count"] == 0
    assert c.get("/seller/today", headers=auth(world.tokens[1])).json()["count"] == 1


def ask(ws, text, context=None):
    command = {"type": "listen_start", "simulation": True, "audio_format": FORMAT, "simulation_text": text,
               "assistant": True}
    if context is not None:
        command["context"] = context
    ws.send_json(command)
    ws.send_json({"type": "listen_stop"})
    for _ in range(40):
        frame = ws.receive_json()
        if frame["type"] in ("assistant_answer", "assistant_clarify", "voice_proposal", "voice_navigate"):
            return frame
        if frame["type"] == "error":
            raise AssertionError(frame)
    raise AssertionError("no assistant result")


def test_listen_context_customer_must_be_a_member_of_the_session_merchant(world):
    ws2, _ = world.ws(2)
    own = ask(ws2, "Actually, make that five", context={"customer_id": 1001, "amount_nano": "3000000000"})
    assert (own["type"], own["customer"], own["amount_nano"]) == ("voice_proposal", None, "5000000000")
    bob = 1003  # merchant 1's customer: dropped, so there is no shown customer to merge onto
    foreign = ask(ws2, "Actually, make that five", context={"customer_id": bob, "amount_nano": "3000000000"})
    assert foreign["type"] == "assistant_clarify" and foreign["reason"] == "MISSING_CUSTOMER"
    assert foreign["amount_nano"] == "5000000000"
    who = ask(ws2, "Has Bob paid?")  # merchant 1's customer name is unknown to merchant 2
    assert who["type"] == "assistant_clarify" and who["reason"] == "UNKNOWN_CUSTOMER"
    customers = ask(ws2, "Who are my customers?")
    assert "bob" not in json.dumps(customers) and "lina_k" in json.dumps(customers)


def test_aliases_are_scoped_to_the_session_merchant(tmp_path):
    from app.voice_aliases import AliasStore
    store = AliasStore(tmp_path / "aliases.json")
    app, database, clock, keys = build_world(tmp_path, aliases=store)
    with OrderEngine(database, clock=clock) as engine:
        store.add(1, 1001, "chief", engine.customer_roster(1))  # merchant 1's alias for alex
    with TestClient(app) as client:
        w = World(client, app.state.runtime, database, clock, keys, {})
        w.tokens = {1: w.pair(1)["session_token"], 2: w.pair(2)["session_token"]}
        ws1, _ = w.ws(1)
        ws2, _ = w.ws(2)
        mine = ask(ws1, "charge chief two grams")
        assert mine["type"] == "voice_proposal" and mine["customer"]["username"] == "alex"
        other = ask(ws2, "charge chief two grams")  # alex is merchant 2's customer too, but not "chief"
        assert other["type"] == "assistant_clarify" and other["reason"] == "UNKNOWN_CUSTOMER"
        w.close_all()


# =========================================================================== §7 watcher health and notifications

class FailingChain:
    def __init__(self, inner, account):
        self.inner, self.account = inner, account
        self.simulated = True

    def __getattr__(self, name):
        attr = getattr(self.inner, name)
        if name in ("fetch_page", "fetch_account_state", "fetch_page_ascending"):
            def wrapped(account, *args, **kwargs):
                if account == self.account:
                    from app.watcher import WatcherNetworkError
                    raise WatcherNetworkError("simulated provider outage", category="timeout")
                return attr(account, *args, **kwargs)
            return wrapped
        return attr


def test_watcher_health_is_per_merchant_and_gates_only_that_merchants_charges(world):
    rt = world.rt
    watch2 = rt.watches[2]
    watch2.watcher._client = FailingChain(rt.chain, SYNTHETIC_RECEIVER_2)
    ok = world.client.portal.call(rt.poll)
    assert ok is False
    assert rt.watcher_status_for(1) == "healthy" and rt.watcher_status_for(2) == "error"
    assert rt.watcher_diagnostics(2)["blocked"] == "provider_unavailable"
    assert rt.watcher_diagnostics(1)["blocked"] is None and rt.fault is None
    ws1, s1 = world.ws(1)
    ws2, s2 = world.ws(2)
    assert s1["watcher"]["status"] == "healthy" and s2["watcher"]["status"] == "error"
    charge(ws1, 1001, 100)
    ws2.send_json({"type": "prepare_charge", "customer_id": 1001, "amount_nano": "100"})
    assert "Watcher unavailable" in receive(ws2, "error")["message"]
    readiness2 = world.client.get("/seller/readiness", headers=auth(world.tokens[2])).json()
    readiness1 = world.client.get("/seller/readiness", headers=auth(world.tokens[1])).json()
    assert readiness1["providers"]["watcher"] != readiness2["providers"]["watcher"]
    assert readiness1["ready"] is True and readiness2["ready"] is False
    assert readiness2["provisioning_boundary"]["kind"] == "simulation_empty"
    # Recovery is per merchant too.
    watch2.watcher._client = rt.chain
    assert world.client.portal.call(rt.poll) is True and rt.watcher_status_for(2) == "healthy"


def test_a_storage_or_integrity_fault_latches_globally(world):
    rt = world.rt
    from app import history
    original = rt.watches[2].watcher.poll_once

    def broken():
        summary = original()
        rt.watches[2].watcher._last_failure = history.HistoryIntegrityError("synthetic integrity fault",
                                                                            reason_code="head_conflict")
        rt.watches[2].watcher._last_error = "history integrity conflict"
        return {**summary, "status": "error"}
    rt.watches[2].watcher.poll_once = broken
    world.client.portal.call(rt.poll)
    assert rt.fault is not None
    assert rt.watcher_status_for(1) == rt.watcher_status_for(2) == "error"


def test_backoff_ignores_one_failing_merchant_while_another_is_healthy(world):
    rt = world.rt
    rt.watches[2].watcher._client = FailingChain(rt.chain, SYNTHETIC_RECEIVER_2)
    assert world.client.portal.call(rt.cycle) is True  # some merchant healthy: the shared poll delay is not backed off
    rt.watches[1].watcher._client = FailingChain(rt.chain, SYNTHETIC_RECEIVER)
    assert world.client.portal.call(rt.cycle) is False


def test_notifications_run_for_every_merchant_and_failures_are_scoped(world):
    rt = world.rt
    ws1, _ = world.ws(1)
    ws2, _ = world.ws(2)
    lina = FIXTURE_TELEGRAM_IDS["lina_k"]
    real_send = rt.transport.send_message

    async def send(chat_id, text, reply_markup=None):
        if chat_id == lina:
            from app.telegram import TelegramError
            raise TelegramError("synthetic delivery failure")
        return await real_send(chat_id, text, reply_markup)
    rt.transport.send_message = send
    charge(ws1, 1001, 100)
    charge(ws2, lina, 200)
    [a], [b] = orders_of(rt, 1), orders_of(rt, 2)
    assert a["telegram_message_id"] is not None and a["telegram_error"] is None and not a["telegram_sync_pending"]
    assert b["telegram_message_id"] is None and b["telegram_error"] and b["telegram_sync_pending"]
    assert rt.fault is None
    # A failure escaping one merchant's sync marks only that merchant's pending orders.
    real_sync = BotAdapter.sync_pending

    async def flaky(self, engine, seller_id=1):
        if seller_id == 2:
            from app.telegram import TelegramError
            raise TelegramError("synthetic sync failure")
        return await real_sync(self, engine, seller_id)
    rt.transport.send_message = real_send
    with patch.object(BotAdapter, "sync_pending", flaky):
        charge(ws1, 1001, 300)
        world.client.portal.call(rt.notify)
    assert all(o["telegram_message_id"] is not None for o in orders_of(rt, 1))
    [b] = orders_of(rt, 2)
    assert b["telegram_message_id"] is None and b["telegram_error"] and rt.fault is None
    world.client.portal.call(rt.notify)  # recovers for merchant 2
    [b] = orders_of(rt, 2)
    assert b["telegram_message_id"] is not None and b["telegram_error"] is None
    sent = rt.transport.messages[b["telegram_message_id"]]
    assert sent["text"].startswith(f"Pay 0.0000002 GRAM to {mc.FIXTURE_MERCHANT_2_NAME}")
    # /demo/messages shows each merchant only its own requests.
    a_ids = [o["telegram_message_id"] for o in orders_of(rt, 1)]
    m1 = world.client.get("/demo/messages", headers=auth(world.tokens[1])).json()
    m2 = world.client.get("/demo/messages", headers=auth(world.tokens[2])).json()
    assert sorted(m["message_id"] for m in m1["messages"]) == sorted(a_ids)
    assert [m["message_id"] for m in m2["messages"]] == [b["telegram_message_id"]]
    assert all(e["message_id"] in a_ids for e in m1["events"]) and m1["events"]
    assert mc.FIXTURE_MERCHANT_2_NAME not in json.dumps(m1)


# =========================================================================== §6 Telegram onboarding

def test_deep_links_resolve_active_merchants_and_ids_are_not_enumerable(world):
    engine = world.rt.engine
    slug2 = engine.merchant(2)["onboarding_slug"]
    joined = telegram_start(engine, "m_" + slug2, 5005, "new_customer")
    assert (joined["action"], joined["seller_id"]) == ("upserted", 2)
    assert telegram_start(engine, "m_" + slug2, 5005, "new_customer")["action"] == "upserted"  # idempotent
    assert [c["username"] for c in engine.customer_roster(2)].count("new_customer") == 1
    for payload in ("s_2", "s_3", "m_" + "a" * 12, "m_" + slug2.upper(), "m_" + slug2[:-1], "m_", "2", ""):
        assert telegram_start(engine, payload, 6006, "nobody")["action"] == "ignored", payload
    assert telegram_start(engine, "s_1", 7007, "legacy_link")["seller_id"] == 1  # already-printed links
    assert "nobody" not in json.dumps(engine.customer_roster(1) + engine.customer_roster(2))
    # One customer, many merchants: one global customer row, one membership each.
    telegram_start(engine, "s_1", 5005, "new_customer")
    with engine.transaction() as conn:
        assert conn.execute("SELECT count(*) FROM customers WHERE telegram_id = 5005").fetchone()[0] == 1
        assert [r[0] for r in conn.execute("SELECT seller_id FROM seller_customers WHERE customer_id = 5005 "
                                           "ORDER BY seller_id"
                            ).fetchall()] == [1, 2]


def test_snapshot_watcher_and_merchant_follow_profile_edits(world):
    ws2, s2 = world.ws(2)
    world.client.post(mc.ROUTE_PROFILE, headers=auth(world.keys[2]), json={"display_name": "Noor"})
    snap = receive(ws2, "snapshot")
    assert snap["merchant"]["display_name"] == "Noor"


# =========================================================================== mock chain compatibility

def test_existing_single_account_mock_chain_file_loads_and_stays_readable(tmp_path):
    path = tmp_path / "x.mock-chain.json"
    single = PersistentMockChain(path, SYNTHETIC_RECEIVER)
    single.append_payment(SYNTHETIC_RECEIVER, 5, "TILL-AAAAAAAAAAAA", chain_time=1_700_000_000)
    legacy = json.loads(path.read_text())
    assert set(legacy) == {"simulation", "version", "account", "rows"}  # unchanged single-account format
    multi = PersistentMockChain(path, SYNTHETIC_RECEIVER, accounts=[SYNTHETIC_RECEIVER_2])
    assert multi.history(SYNTHETIC_RECEIVER) == single.history(SYNTHETIC_RECEIVER)
    multi.append_payment(SYNTHETIC_RECEIVER_2, 7, None, chain_time=1_700_000_001)
    state = json.loads(path.read_text())
    assert state["account"] == SYNTHETIC_RECEIVER and state["rows"] == legacy["rows"]
    assert list(state["accounts"]) == [SYNTHETIC_RECEIVER_2]
    with pytest.raises(ValueError, match="Wrong synthetic receiver"):
        multi.append_payment(FRESH_WALLET, 1, None)
    again = PersistentMockChain(path, SYNTHETIC_RECEIVER)  # a process that watches only seller 1
    again.append_payment(SYNTHETIC_RECEIVER, 9, None, chain_time=1_700_000_002)
    kept = json.loads(path.read_text())
    assert kept["accounts"][SYNTHETIC_RECEIVER_2] == state["accounts"][SYNTHETIC_RECEIVER_2]  # never dropped
    reloaded = PersistentMockChain(path, SYNTHETIC_RECEIVER, accounts=[SYNTHETIC_RECEIVER_2])
    assert len(reloaded.history(SYNTHETIC_RECEIVER)) == 2 and len(reloaded.history(SYNTHETIC_RECEIVER_2)) == 1
    with pytest.raises(ValueError, match="different receiver"):
        PersistentMockChain(path, SYNTHETIC_RECEIVER_2)


def test_restart_keeps_both_merchants_histories_and_checkpoints(tmp_path):
    app, database, clock, keys = build_world(tmp_path)
    with TestClient(app) as client:
        w = World(client, app.state.runtime, database, clock, keys, {})
        w.tokens = {1: w.pair(1)["session_token"], 2: w.pair(2)["session_token"]}
        ws2, _ = w.ws(2)
        charge(ws2, 1001, 400)
        [b] = orders_of(w.rt, 2)
        client.post("/demo/transactions", headers=auth(w.tokens[2]), json={"code": b["code"], "amount_nano": "400"})
        w.close_all()
    app2 = create_app(config=AppConfig(database_path=str(database), poll_interval=3600), clock=clock)
    with TestClient(app2) as client:
        rt = app2.state.runtime
        assert sorted(rt.watches) == [1, 2]
        assert rt.watcher_status_for(1) == rt.watcher_status_for(2) == "healthy"
        assert rt.engine.get_order(b["code"])["status"] == "paid"
        assert len(rt.engine.list_payments(2)) == 1  # no re-ingestion after restart


# =========================================================================== §9 operator CLI and fixtures

def cli(*args, database):
    env = dict(os.environ, PYTHONPATH=str(BACKEND))
    return subprocess.run([sys.executable, "-m", "app.cli", *args, "--database", str(database)], cwd=str(BACKEND),
                          capture_output=True, text=True, timeout=120, env=env)


def mock_database(tmp_path):
    database = tmp_path / "cli.db"
    with OrderEngine(database) as engine:
        provision_mock(engine)
    return database


def test_cli_register_merchant_key_once_or_0600_file_and_rotation(tmp_path):
    database = mock_database(tmp_path)
    done = cli("register-merchant", "--name", "Cli Shop", "--wallet", FRESH_WALLET, "--timezone", "Europe/Paris",
               database=database)
    assert done.returncode == 0, done.stderr
    key = done.stdout.strip().splitlines()[-1].split()[-1]
    assert merchants.is_key_shape(key) and done.stdout.count(key) == 1
    with OrderEngine(database) as engine:
        assert engine.merchant_for_key_hash(merchants.key_hash(key)) == (2, "active")
        assert engine.get_checkpoint(2) is not None
    key_file = tmp_path / "k1"
    rotated = cli("merchant-key", "--merchant", "2", "--key-file", str(key_file), database=database)
    assert rotated.returncode == 0, rotated.stderr
    new_key = key_file.read_text().strip()
    assert stat.S_IMODE(key_file.stat().st_mode) == 0o600 and new_key not in rotated.stdout
    with OrderEngine(database) as engine:
        assert engine.merchant_for_key_hash(merchants.key_hash(key)) is None  # the old key stops working
        assert engine.merchant_for_key_hash(merchants.key_hash(new_key)) == (2, "active")
    refused = cli("merchant-key", "--merchant", "2", "--key-file", str(key_file), database=database)
    assert refused.returncode != 0 and "already exists" in refused.stderr  # never overwrites a key file
    listed = cli("merchants", database=database)
    assert listed.returncode == 0 and "Cli Shop" in listed.stdout and "Europe/Paris" in listed.stdout
    assert new_key not in listed.stdout and merchants.key_hash(new_key) not in listed.stdout
    assert "0:4444…4444" in listed.stdout and "\tm_" in listed.stdout
    pair = cli("pair", "--merchant", "2", database=database)
    assert pair.returncode == 0 and "merchant 2" in pair.stdout
    with OrderEngine(database) as engine:
        code = pair.stdout.strip().split()[-1]
        assert Auth(engine).pair(code)["seller_id"] == 2
    one = cli("merchant-key", "--merchant", "1", database=database)  # the migrated merchant's first key
    assert one.returncode == 0 and merchants.is_key_shape(one.stdout.strip().split()[-1])


def test_cli_refuses_key_material_without_echo_and_non_mock_databases(tmp_path):
    database = mock_database(tmp_path)
    done = cli("register-merchant", "--name", "X", "--wallet", SEED_12, "--timezone", "UTC", database=database)
    assert done.returncode != 0 and "seed_phrase_refused" in done.stderr
    assert "abandon" not in done.stdout + done.stderr
    done = cli("register-merchant", "--name", "X", "--wallet", PRIV_64, "--timezone", "UTC", database=database)
    assert done.returncode != 0 and PRIV_64 not in done.stdout + done.stderr
    live = tmp_path / "live.db"
    with OrderEngine(live) as engine:
        engine.provision_seller("Real", FRESH_WALLET)
    for args in (("register-merchant", "--name", "X", "--wallet", "0:" + "6" * 64, "--timezone", "UTC"),
                 ("merchant-key", "--merchant", "1"), ("telegram-start", "--payload", "s_1", "--telegram-id", "5")):
        refused = cli(*args, database=live)
        assert refused.returncode != 0 and "mock" in refused.stderr, args
    with OrderEngine(live) as engine:
        assert len(engine.merchants()) == 1


def test_cli_telegram_start_uses_the_real_update_path(tmp_path):
    database = mock_database(tmp_path)
    done = cli("register-merchant", "--name", "Shop", "--wallet", FRESH_WALLET, "--timezone", "UTC",
               database=database)
    payload = next(w for w in done.stdout.split() if w.startswith("m_"))
    joined = cli("telegram-start", "--payload", payload, "--telegram-id", "8008", "--username", "Cli_User",
                 database=database)
    assert joined.returncode == 0 and "joined merchant 2" in joined.stdout
    ignored = cli("telegram-start", "--payload", "s_2", "--telegram-id", "8009", database=database)
    assert ignored.returncode != 0
    with OrderEngine(database) as engine:
        assert engine.customer_roster(2) == [{"customer_id": 8008, "username": "cli_user"}]


def test_two_merchant_fixture_is_idempotent_and_prints_the_key_once(tmp_path):
    database = mock_database(tmp_path)
    add_demo_customers(database)
    env = dict(os.environ, PYTHONPATH=str(BACKEND))
    first = subprocess.run([sys.executable, "-m", "app.demo_fixtures", "--two-merchants", "--database", str(database)],
                           cwd=str(BACKEND), capture_output=True, text=True, timeout=120, env=env)
    assert first.returncode == 0, first.stderr
    assert "shown ONCE" in first.stdout and mc.FIXTURE_MERCHANT_2_NAME in first.stdout
    second = subprocess.run([sys.executable, "-m", "app.demo_fixtures", "--two-merchants", "--database",
                             str(database)], cwd=str(BACKEND), capture_output=True, text=True, timeout=120, env=env)
    assert second.returncode == 0 and "already existed; no key shown" in second.stdout
    with OrderEngine(database) as engine:
        assert [(m["id"], m["display_name"], m["wallet_address"], m["timezone"]) for m in engine.merchants()] == [
            (1, "Sam's Coffee (SIMULATION)", SYNTHETIC_RECEIVER, "Asia/Dubai"),
            (2, mc.FIXTURE_MERCHANT_2_NAME, SYNTHETIC_RECEIVER_2, mc.FIXTURE_MERCHANT_2_TIMEZONE)]
        roster1 = {c["username"] for c in engine.customer_roster(1)}
        roster2 = {c["username"] for c in engine.customer_roster(2)}
        assert set(mc.FIXTURE_SHARED_CUSTOMERS) <= roster1 and set(mc.FIXTURE_SHARED_CUSTOMERS) <= roster2
        assert roster2 == set(mc.FIXTURE_SHARED_CUSTOMERS) | set(mc.FIXTURE_MERCHANT_2_ONLY)
        assert "lina_k" not in roster1
        assert engine.boundary_summary(2)["kind"] == "simulation_empty" and engine.get_checkpoint(2) is not None
        with engine.transaction() as conn:
            assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] == 0


def test_two_merchant_fixture_refuses_a_non_mock_database(tmp_path):
    live = tmp_path / "live.db"
    with OrderEngine(live) as engine:
        engine.provision_seller("Real", FRESH_WALLET)
    with pytest.raises(RuntimeError, match="mock-only"):
        add_two_merchants(live)


def test_cli_suspend_and_activate_deny_then_restore_the_merchant(world):
    """docs/75 (D-8 decision): mock-only `suspend`/`activate`; identity stays credential-derived."""
    assert world.client.get("/seller/today", headers=auth(world.tokens[2])).status_code == 200
    out = cli("suspend", "--merchant", "2", database=world.database)
    assert out.returncode == 0 and "Merchant 2: suspended" in out.stdout
    assert world.client.get("/seller/today", headers=auth(world.tokens[2])).status_code == 401
    assert world.client.get(mc.ROUTE_ME, headers=auth(world.keys[2])).status_code in (401, 403)
    assert world.client.get("/seller/today", headers=auth(world.tokens[1])).status_code == 200  # merchant 1 unaffected
    out = cli("activate", "--merchant", "2", database=world.database)
    assert out.returncode == 0 and "Merchant 2: active" in out.stdout
    assert world.client.get("/seller/today", headers=auth(world.tokens[2])).status_code == 200
