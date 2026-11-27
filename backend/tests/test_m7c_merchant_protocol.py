"""M7C (docs/49 §2, docs/52): additive merchant protocol over the WebSocket.

(a) parameterized ``prepare_charge``, (b) ``snapshot.customers`` and ``capabilities``,
(c) ``list_orders`` -> ``orders_page``, (d) ``get_order`` -> ``order_detail``, plus the
mock-only ``python -m app.demo_fixtures`` roster command (the operator ``app.cli`` command
list stays pinned by the audit-guard tests).

Evidence distinction: the v4 delayed-confirmation case replays the GENUINE docs/42
Toncenter bodies and the v5 allocation-correction case uses the durable docs/43 Stage 2
fixture with a SYNTHETIC approval; everything else is synthetic mock data. No network,
credentials, real database or deployment is touched; every database is a temporary file.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient

from app import main as app_main
from app.auth import Auth
from app.main import create_app, decode_cursor, encode_cursor
from app.orders import ManualClock, OrderEngine
from app.provision import DEMO_CUSTOMERS, add_demo_customers, provision_mock, provision_testnet
from app.voice_contracts import MAX_ORDER_NANO

BACKEND = Path(__file__).resolve().parents[1]
START = datetime(2026, 11, 23, 8, tzinfo=timezone.utc)  # 12:00 Asia/Dubai
SELLER2_WALLET = "0:" + "3" * 64
VIP = "merchant_vip_customer_dubai_2026"
CHAT_KEYS = ("telegram_chat_id", "telegram_message_id", "chat_id")
UNKNOWN_DRAFT = {"type": "error", "message": "Unknown or discarded draft"}  # M8 wording (docs/57)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

@pytest.fixture
def demo(tmp_path):
    clock = ManualClock(START)
    database = tmp_path / "demo.db"
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    add_demo_customers(database)
    with OrderEngine(database, clock=clock) as engine:
        # A second seller with its own customer and order: never visible to seller 1.
        engine.provision_seller("Other Seller", SELLER2_WALLET, seller_id=2)
        engine.upsert_customer(2, 2001, 2001, "other_shop_customer")
        engine.create_order(2, 2001, "other_shop_customer", 700_000_000, "seller2-draft")
        # A seller-1 member without a username is never selectable.
        engine.upsert_customer(1, 1005, 1005, None)
    app = create_app(database_path=str(database), clock=clock, poll_interval=3600)
    with TestClient(app) as client:
        token = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        yield client, app.state.runtime, token, clock


def connect(client, token):
    ws = client.websocket_connect("/ws", headers={"origin": "http://localhost:5173"})
    socket = ws.__enter__()
    socket.send_json({"type": "authenticate", "token": token})
    first = socket.receive_json()
    assert first["type"] == "snapshot"
    return ws, socket, first


def receive(ws, kind):
    for _ in range(12):
        message = ws.receive_json()
        if message["type"] == kind:
            return message
    raise AssertionError(kind)


def next_frame(ws):
    return ws.receive_json()


def prepare(ws, **params):
    ws.send_json({"type": "prepare_charge", **params})
    return ws.receive_json()


def confirm_frame(ws, draft_id):
    ws.send_json({"type": "confirm", "draft_id": draft_id})
    return ws.receive_json()


def orders_of(rt):
    with rt.engine.transaction() as conn:
        return [dict(r) for r in conn.execute(
            "SELECT code, draft_id, seller_id, customer_id, customer_username, amount_nano FROM orders "
            "WHERE seller_id = 1 ORDER BY created_at, code")]


def unhealthy(rt):
    rt._last_poll_ok = False
    assert rt.watcher_status == "error"


# ---------------------------------------------------------------------------
# (b) snapshot.customers and the capability marker
# ---------------------------------------------------------------------------

class TestSnapshotRoster:
    def test_every_snapshot_carries_roster_and_capabilities(self, demo):
        client, rt, token, _ = demo
        ws, sock, initial = connect(client, token)
        try:
            expected = sorted([{"customer_id": 1001, "username": "alex"}] +
                              [{"customer_id": i, "username": u} for i, u in DEMO_CUSTOMERS],
                              key=lambda c: c["username"])
            assert initial["customers"] == expected
            assert [c["username"] for c in initial["customers"]] == \
                ["alex", "bob", "maria_coffee_roasters", VIP]
            assert initial["capabilities"] == ["prepare_params", "customers", "list_orders", "get_order",
                                             "voice_proposal", "voice_navigate", "assistant", "merchants"]  # M9
            for customer in initial["customers"]:
                assert set(customer) == {"customer_id", "username"}
            text = json.dumps(initial["customers"])
            assert "other_shop_customer" not in text and "1005" not in text  # isolation / null username
            sock.send_json({"type": "request_snapshot"})
            requested = receive(sock, "snapshot")
            assert requested["customers"] == expected and requested["capabilities"] == initial["capabilities"]
            sock.send_json({"type": "discard_draft"})
            assert receive(sock, "snapshot")["customers"] == expected
            # Broadcast after an order is created also carries it.
            draft = prepare(sock)
            sock.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
            broadcast = receive(sock, "snapshot")
            assert broadcast["open_orders"] and broadcast["customers"] == expected
        finally:
            ws.__exit__(None, None, None)

    def test_roster_is_bounded_to_50_and_ordered(self, tmp_path):
        with OrderEngine(tmp_path / "r.db", clock=ManualClock(START)) as engine:
            provision_mock(engine)
            for i in range(60):
                engine.upsert_customer(1, 5000 + i, 5000 + i, f"user_{59 - i:02d}")
            roster = engine.customer_roster(1)
            assert len(roster) == 50
            names = [c["username"] for c in roster]
            assert names == sorted(names) and names[0] == "alex" and names[1] == "user_00"

    def test_roster_never_includes_chat_ids(self, demo):
        _, rt, _, _ = demo
        snapshot = rt.snapshot(1)
        for customer in snapshot["customers"]:
            assert not any(key in customer for key in CHAT_KEYS)
            # Synthetic chat ids equal the ids here, so check by key rather than by value.
            assert list(customer) == ["customer_id", "username"]


# ---------------------------------------------------------------------------
# (a) prepare_charge {customer_id?, amount_nano?}
# ---------------------------------------------------------------------------

class TestParameterlessCompatibility:
    def test_simulation_frame_is_unchanged_and_repeat_reuses_the_draft(self, demo):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            first = prepare(sock)
            assert set(first) == {"type", "draft_id", "amount_nano", "asset", "customer", "alternatives"}
            assert (first["type"], first["amount_nano"], first["asset"], first["customer"], first["alternatives"]) \
                == ("confirm", "500000000", "GRAM", "alex", [])
            again = prepare(sock)
            assert again == first  # pre-M7C behaviour: the same default draft is re-offered
            assert confirm_frame(sock, first["draft_id"])["type"] == "snapshot"
            [order] = orders_of(rt)
            assert (order["customer_id"], order["customer_username"], order["amount_nano"], order["draft_id"]) \
                == (1001, "alex", 500_000_000, first["draft_id"])
        finally:
            ws.__exit__(None, None, None)

    def test_parameterless_after_parameterized_gets_a_fresh_default_draft(self, demo):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            custom = prepare(sock, customer_id=1003, amount_nano="1000000000")
            default = prepare(sock)
            assert default["draft_id"] != custom["draft_id"]
            assert (default["customer"], default["amount_nano"]) == ("alex", "500000000")
            assert confirm_frame(sock, custom["draft_id"]) == UNKNOWN_DRAFT
            assert orders_of(rt) == []
        finally:
            ws.__exit__(None, None, None)

    def test_live_mode_exactly_one_customer_rule_is_unchanged(self, tmp_path):
        from test_m4_application import config_for, empty_capture, live_client, pair
        from app.telegram import MockTelegramTransport
        from app.watcher import MockChainClient
        config = config_for(tmp_path)
        clock = ManualClock(START)
        with OrderEngine(config.database_path, clock=clock) as engine:
            provision_testnet(engine, config, empty_capture(config, clock))
            engine.upsert_customer(1, 5001, 5001, "tilldemo")
        with live_client(config, clock, MockChainClient(), MockTelegramTransport()) as (client, rt):
            token = pair(client, rt)
            with client.websocket_connect("/ws", headers={"origin": "https://companion.example.org"}) as ws:
                ws.send_json({"type": "authenticate", "token": token})
                snapshot = receive(ws, "snapshot")
                assert snapshot["customers"] == [{"customer_id": 5001, "username": "tilldemo"}]
                draft = prepare(ws)
                assert (draft["customer"], draft["amount_nano"]) == ("tilldemo", "500000000")
                rt.engine.upsert_customer(1, 5002, 5002, "second_customer")
                ws.send_json({"type": "discard_draft"})
                receive(ws, "snapshot")
                refused = prepare(ws)
                assert refused["type"] == "error" and "exactly one registered customer" in refused["message"]
                # Missing customer_id falls back to the same rule for that field only...
                refused = prepare(ws, amount_nano="2000000000")
                assert refused["type"] == "error" and "exactly one registered customer" in refused["message"]
                # ...while an explicit registered customer works in live mode too.
                chosen = prepare(ws, customer_id=5002, amount_nano="2000000000")
                assert (chosen["customer"], chosen["amount_nano"]) == ("second_customer", "2000000000")
                ws.send_json({"type": "confirm", "draft_id": chosen["draft_id"]})
                order = receive(ws, "snapshot")["open_orders"][0]
                assert (order["customer_id"], order["customer"], order["amount_nano"]) == \
                    (5002, "second_customer", "2000000000")


class TestParameterizedPrepare:
    def test_chosen_customer_and_amount_are_server_resolved_and_confirmed_exactly(self, demo):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            draft = prepare(sock, customer_id=1004, amount_nano="19999999999")
            assert (draft["type"], draft["customer"], draft["amount_nano"], draft["asset"], draft["alternatives"]) \
                == ("confirm", VIP, "19999999999", "GRAM", [])
            # The client can never change terms at confirm time: extra fields are ignored.
            sock.send_json({"type": "confirm", "draft_id": draft["draft_id"], "amount_nano": "1",
                            "customer_id": 1001, "customer": "alex"})
            created = receive(sock, "snapshot")["open_orders"][0]
            assert (created["customer_id"], created["customer"], created["amount_nano"]) == \
                (1004, VIP, "19999999999")
            [order] = orders_of(rt)
            assert (order["customer_id"], order["customer_username"], order["amount_nano"], order["draft_id"]) \
                == (1004, VIP, 19_999_999_999, draft["draft_id"])
            # Idempotent per draft: a replay creates nothing, even from a new connection.
            assert confirm_frame(sock, draft["draft_id"])["type"] == "snapshot"
        finally:
            ws.__exit__(None, None, None)
        ws, sock, _ = connect(client, token)
        try:
            assert confirm_frame(sock, draft["draft_id"])["type"] == "snapshot"
            assert len(orders_of(rt)) == 1
        finally:
            ws.__exit__(None, None, None)

    def test_missing_field_falls_back_to_the_default_for_that_field_only(self, demo):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            only_customer = prepare(sock, customer_id=1002)
            assert (only_customer["customer"], only_customer["amount_nano"]) == ("maria_coffee_roasters", "500000000")
            only_amount = prepare(sock, amount_nano="1000000000")
            assert (only_amount["customer"], only_amount["amount_nano"]) == ("alex", "1000000000")
            assert only_amount["draft_id"] != only_customer["draft_id"]
            maximum = prepare(sock, amount_nano=str(MAX_ORDER_NANO))
            assert maximum["amount_nano"] == "20000000000"
            minimum = prepare(sock, amount_nano="1")
            assert minimum["amount_nano"] == "1"
            confirm_frame(sock, minimum["draft_id"])
            [order] = orders_of(rt)
            assert (order["customer_id"], order["amount_nano"]) == (1001, 1)
        finally:
            ws.__exit__(None, None, None)

    def test_simulation_customer_comes_from_the_database(self, demo):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            # alex is also a real roster row in mock mode; a param resolves it via the DB.
            chosen = prepare(sock, customer_id=1001, amount_nano="2000000000")
            assert (chosen["customer"], chosen["amount_nano"]) == ("alex", "2000000000")
            # Renaming the customer in the DB changes what a parameterized prepare resolves.
            rt.engine.upsert_customer(1, 1003, 1003, "bob_renamed")
            renamed = prepare(sock, customer_id=1003)
            assert renamed["customer"] == "bob_renamed"
        finally:
            ws.__exit__(None, None, None)

    @pytest.mark.parametrize("value", [
        "1002", True, False, 0, -1, 2**63, 1.5, None, [1002], {"id": 1002},
        9999,   # not a customer at all
        2001,   # another seller's customer
        1005,   # this seller's member without a username
    ])
    def test_invalid_customer_is_an_error_and_leaves_no_usable_draft(self, demo, value):
        self._assert_invalid(demo, {"customer_id": value}, "Invalid customer")

    @pytest.mark.parametrize("value", [
        "0", "-1", "-500000000", str(MAX_ORDER_NANO + 1), "99999999999999999999", "01", "+1", " 1", "1 ",
        "1.0", "1e9", "0x10", "", "５", 500000000, 0, True, False, None, 1.5, ["1"],
    ])
    def test_invalid_amount_is_an_error_and_leaves_no_usable_draft(self, demo, value):
        self._assert_invalid(demo, {"amount_nano": value}, "Invalid amount")

    def test_invalid_amount_with_valid_customer_still_refuses(self, demo):
        self._assert_invalid(demo, {"customer_id": 1002, "amount_nano": "0"}, "Invalid amount")

    @staticmethod
    def _assert_invalid(demo, params, message):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            for previous in ({}, {"customer_id": 1003, "amount_nano": "1000000000"}):
                earlier = prepare(sock, **previous)
                assert earlier["type"] == "confirm"
                refused = prepare(sock, **params)
                # Fixed text; the input is never echoed.
                assert refused == {"type": "error", "message": message}
                assert confirm_frame(sock, earlier["draft_id"]) == UNKNOWN_DRAFT
            assert orders_of(rt) == []
        finally:
            ws.__exit__(None, None, None)

    @pytest.mark.parametrize("replace", ["prepare", "discard_draft", "listen_start"])
    def test_prepare_discard_and_listen_start_replace_the_draft(self, demo, replace):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            draft = prepare(sock, customer_id=1002, amount_nano="5000000000")
            if replace == "prepare":
                newer = prepare(sock, customer_id=1002, amount_nano="5000000000")
                assert newer["draft_id"] != draft["draft_id"]  # every parameterized draft is fresh
            else:
                if replace == "discard_draft":
                    sock.send_json({"type": "discard_draft"})
                    receive(sock, "snapshot")
                else:
                    from test_m3_application import listen
                    listen(sock)
                    sock.send_json({"type": "listen_stop"})
                    sock.send_json({"type": "discard_draft"})  # end the voice proposal too
                    receive(sock, "snapshot")
            assert confirm_frame(sock, draft["draft_id"]) == UNKNOWN_DRAFT
            assert orders_of(rt) == []
        finally:
            ws.__exit__(None, None, None)

    def test_unhealthy_watcher_refuses_prepare_and_confirm_but_not_reads(self, demo):
        client, rt, token, clock = demo
        rt.engine.create_order(1, 1002, "maria_coffee_roasters", 1_000_000_000, "earlier")
        ws, sock, _ = connect(client, token)
        try:
            draft = prepare(sock, customer_id=1002, amount_nano="1000000000")
            unhealthy(rt)
            for params in ({}, {"customer_id": 1002}, {"amount_nano": "1"}):
                refused = prepare(sock, **params)
                assert refused == {"type": "error", "message": "Watcher unavailable; charge disabled"}
            assert confirm_frame(sock, draft["draft_id"]) == \
                {"type": "error", "message": "Watcher unavailable; charge disabled"}
            sock.send_json({"type": "list_orders"})
            page = receive(sock, "orders_page")
            assert len(page["orders"]) == 1
            sock.send_json({"type": "get_order", "code": page["orders"][0]["code"]})
            assert receive(sock, "order_detail")["reconciliation"] == {"kind": "standard"}
            assert len(orders_of(rt)) == 1
        finally:
            ws.__exit__(None, None, None)

    def test_voice_proposal_only_prefills_and_confirm_takes_only_the_prepared_draft(self, demo):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            from test_m3_application import proposal as voice_proposal
            parameterized = prepare(sock, customer_id=1002, amount_nano="3000000000")
            result = voice_proposal(sock)  # listen_start also discards the parameterized draft
            assert (result["type"], result["customer"], result["amount_nano"]) == \
                ("voice_proposal", {"customer_id": 1001, "username": "alex"}, "12000000000")
            receive(sock, "voice_metrics")
            assert confirm_frame(sock, result["voice_id"]) == UNKNOWN_DRAFT
            assert confirm_frame(sock, parameterized["draft_id"]) == UNKNOWN_DRAFT
            assert orders_of(rt) == []
            draft = prepare(sock, customer_id=result["customer"]["customer_id"], amount_nano=result["amount_nano"])
            sock.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
            receive(sock, "snapshot")
            [order] = orders_of(rt)
            assert (order["customer_username"], order["amount_nano"]) == ("alex", 12_000_000_000)
        finally:
            ws.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# (c) list_orders -> orders_page
# ---------------------------------------------------------------------------

def seed_history(rt, clock):
    """Seven seller-1 orders over three Dubai business days (two share a second)."""
    codes = []
    plan = [(-2, 0), (-2, 1), (-1, 0), (-1, 0), (-1, 5), (0, 0), (0, 3)]
    base = clock()
    for index, (day, minute) in enumerate(plan):
        clock.set(base + timedelta(days=day, minutes=minute))
        order = rt.engine.create_order(1, 1002 if index % 2 else 1001,
                                       "maria_coffee_roasters" if index % 2 else "alex",
                                       100_000_000 * (index + 1), f"hist-{index}")
        codes.append((order["created_at"], order["code"]))
    clock.set(base + timedelta(minutes=5))  # today's two orders are still open
    return [code for _, code in sorted(codes, reverse=True)]


class TestListOrders:
    def test_pages_cover_every_order_once_newest_first_across_days(self, demo):
        client, rt, token, clock = demo
        expected = seed_history(rt, clock)
        ws, sock, _ = connect(client, token)
        try:
            seen, before, pages = [], None, 0
            while True:
                request = {"type": "list_orders", "limit": 3}
                if before is not None:
                    request["before"] = before
                sock.send_json(request)
                page = receive(sock, "orders_page")
                assert page["before"] == before
                pages += 1
                seen += [o["code"] for o in page["orders"]]
                for order in page["orders"]:
                    assert not any(key in order for key in CHAT_KEYS)
                    assert order["seller_id"] == 1
                before = page["next_before"]
                if before is None:
                    break
                assert isinstance(before, str)
            assert seen == expected and pages == 3
            dates = [rt.engine.get_order(c)["created_at"][:10] for c in seen]
            assert len(set(dates)) == 3 and dates == sorted(dates, reverse=True)
            # Old orders have expired (applied on read, as in snapshot/get_order).
            sock.send_json({"type": "list_orders", "limit": 20})
            everything = receive(sock, "orders_page")
            assert everything["next_before"] is None
            assert [o["status"] for o in everything["orders"]].count("pending") == 2
            assert {o["code"] for o in everything["orders"]} == set(expected)
        finally:
            ws.__exit__(None, None, None)

    def test_same_second_rows_are_ordered_by_code_and_never_skipped(self, demo):
        client, rt, token, clock = demo
        expected = seed_history(rt, clock)
        ws, sock, _ = connect(client, token)
        try:
            seen, before = [], None
            while True:
                sock.send_json({"type": "list_orders", "limit": 1, **({"before": before} if before else {})})
                page = receive(sock, "orders_page")
                seen += [o["code"] for o in page["orders"]]
                before = page["next_before"]
                if before is None:
                    break
            assert seen == expected
        finally:
            ws.__exit__(None, None, None)

    @pytest.mark.parametrize("limit,expected", [(0, 1), (-5, 1), (1, 1), (7, 7), (20, 20), (100, 20)])
    def test_limit_is_clamped(self, demo, limit, expected):
        client, rt, token, clock = demo
        seed_history(rt, clock)
        for i in range(20):
            rt.engine.create_order(1, 1001, "alex", 1, f"bulk-{i}")  # 27 orders in all
        ws, sock, _ = connect(client, token)
        try:
            sock.send_json({"type": "list_orders", "limit": limit})
            page = receive(sock, "orders_page")
            assert len(page["orders"]) == expected and page["next_before"] is not None
        finally:
            ws.__exit__(None, None, None)

    def test_default_limit_and_empty_history(self, demo):
        client, rt, token, clock = demo
        ws, sock, _ = connect(client, token)
        try:
            sock.send_json({"type": "list_orders"})
            assert receive(sock, "orders_page") == {"type": "orders_page", "before": None, "orders": [],
                                                    "next_before": None}
            for i in range(12):
                rt.engine.create_order(1, 1001, "alex", 1, f"d-{i}")
            sock.send_json({"type": "list_orders"})
            page = receive(sock, "orders_page")
            assert len(page["orders"]) == 10 and page["next_before"] is not None
        finally:
            ws.__exit__(None, None, None)

    @pytest.mark.parametrize("request_fields,message", [
        ({"limit": "5"}, "Invalid page request"),
        ({"limit": True}, "Invalid page request"),
        ({"limit": 2.5}, "Invalid page request"),
        ({"before": 5}, "Invalid cursor"),
        ({"before": ""}, "Invalid cursor"),
        ({"before": "not a cursor!"}, "Invalid cursor"),
        ({"before": "QUJD"}, "Invalid cursor"),  # base64 of "ABC"
        ({"before": encode_cursor(("2026-11-23T08:00:00Z", "TILL-000000000000"))}, "Invalid cursor"),
        ({"before": encode_cursor(("2026-13-99", "TILL-ABCDEFGHJKMN"))}, "Invalid cursor"),
        ({"before": "A" * 65}, "Invalid cursor"),
        ({"before": encode_cursor(("2026-11-23T08:00:00Z", "TILL-ABCDEFGHJKMN")) + "="}, "Invalid cursor"),
    ])
    def test_invalid_requests_are_errors(self, demo, request_fields, message):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            sock.send_json({"type": "list_orders", **request_fields})
            assert receive(sock, "error") == {"type": "error", "message": message}
        finally:
            ws.__exit__(None, None, None)

    def test_cursor_round_trip_is_strict(self):
        cursor = encode_cursor(("2026-11-23T08:00:00Z", "TILL-ABCDEFGHJKMN"))
        assert decode_cursor(cursor) == ("2026-11-23T08:00:00Z", "TILL-ABCDEFGHJKMN")
        assert encode_cursor(None) is None
        for bad in (cursor.lower(), cursor[:-1], cursor + "A"):
            with pytest.raises(Exception):
                decode_cursor(bad)

    def test_seller_isolation(self, demo):
        client, rt, token, clock = demo
        seed_history(rt, clock)
        ws, sock, _ = connect(client, token)
        try:
            sock.send_json({"type": "list_orders", "limit": 20})
            page = receive(sock, "orders_page")
            assert all(o["seller_id"] == 1 for o in page["orders"])
            assert "other_shop_customer" not in json.dumps(page)
            with rt.engine.transaction() as conn:
                other = conn.execute("SELECT code, created_at FROM orders WHERE seller_id = 2").fetchone()
            # A cursor positioned at seller 2's row still lists only seller 1.
            sock.send_json({"type": "list_orders", "limit": 20,
                            "before": encode_cursor(("2099-01-01T00:00:00Z", other["code"]))})
            assert all(o["seller_id"] == 1 for o in receive(sock, "orders_page")["orders"])
        finally:
            ws.__exit__(None, None, None)


# ---------------------------------------------------------------------------
# (d) get_order -> order_detail
# ---------------------------------------------------------------------------

class TestGetOrder:
    def test_standard_order_detail(self, demo):
        client, rt, token, _ = demo
        order = rt.engine.create_order(1, 1004, VIP, 2_500_000_000, "detail-1")
        ws, sock, _ = connect(client, token)
        try:
            sock.send_json({"type": "get_order", "code": order["code"]})
            detail = receive(sock, "order_detail")
            assert set(detail) == {"type", "order", "reconciliation"}
            assert detail["reconciliation"] == {"kind": "standard"}
            assert (detail["order"]["code"], detail["order"]["customer"], detail["order"]["amount_nano"]) == \
                (order["code"], VIP, "2500000000")
            assert not any(key in detail["order"] for key in CHAT_KEYS)
        finally:
            ws.__exit__(None, None, None)

    @pytest.mark.parametrize("code", [None, 5, "", "TILL-", "till-abcdefghjkmn", "TILL-ABCDEFGHJKMN", "x" * 5000])
    def test_unknown_or_malformed_code(self, demo, code):
        client, rt, token, _ = demo
        ws, sock, _ = connect(client, token)
        try:
            sock.send_json({"type": "get_order", "code": code})
            assert receive(sock, "error") == {"type": "error", "message": "Unknown order"}
        finally:
            ws.__exit__(None, None, None)

    def test_another_sellers_order_is_unknown(self, demo):
        client, rt, token, _ = demo
        with rt.engine.transaction() as conn:
            other = conn.execute("SELECT code FROM orders WHERE seller_id = 2").fetchone()["code"]
        ws, sock, _ = connect(client, token)
        try:
            sock.send_json({"type": "get_order", "code": other})
            assert receive(sock, "error") == {"type": "error", "message": "Unknown order"}
        finally:
            ws.__exit__(None, None, None)

    def test_get_order_cannot_change_anything(self, demo, tmp_path):
        client, rt, token, _ = demo
        order = rt.engine.create_order(1, 1001, "alex", 1, "ro")
        ws, sock, _ = connect(client, token)
        try:
            with rt.engine.transaction() as conn:
                before = [tuple(r) for r in conn.execute("SELECT * FROM orders ORDER BY code")]
            for extra in ({}, {"status": "paid"}, {"reconciliation": {"kind": "allocation_correction"}}):
                sock.send_json({"type": "get_order", "code": order["code"], **extra})
                assert receive(sock, "order_detail")["order"]["status"] == "pending"
            for command in ("apply_allocation_correction", "approve_correction", "correct_order"):
                sock.send_json({"type": command, "code": order["code"]})
                assert receive(sock, "error") == {"type": "error", "message": "Unsupported command"}
            with rt.engine.transaction() as conn:
                assert [tuple(r) for r in conn.execute("SELECT * FROM orders ORDER BY code")] == before
        finally:
            ws.__exit__(None, None, None)


class TestReconciliationKinds:
    def test_v4_delayed_confirmation_on_the_genuine_r2_replay(self, tmp_path):
        import test_m6d_r2_history_head as r2
        config = r2.provision_incident_database(tmp_path)
        clock = ManualClock(r2.CREATED)
        engine, order = r2.incident_order(config, clock)
        fake = r2.FakeTime()
        provider = r2.ReplayProvider(fake)
        try:
            clock.set(datetime(2026, 11, 25, 20, 13, 10, tzinfo=timezone.utc))
            engine.expire_orders()
            assert engine.order_detail(1, r2.ORDER_CODE)["reconciliation"] == {"kind": "standard"}
            clock.set(r2.PROCESSING)
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                assert r2.live_watcher(engine, fake).poll_once()["status"] == "healthy"
            detail = engine.order_detail(1, r2.ORDER_CODE)
            assert detail["reconciliation"] == {"kind": "delayed_confirmation", "chain_time": r2.CHAIN_TIME,
                                                "processed_at": "2026-11-25T21:05:00Z"}
            assert (detail["order"]["status"], detail["order"]["received_nano"]) == ("paid", str(r2.AMOUNT))
            assert not any(key in detail["order"] for key in CHAT_KEYS)
            page = engine.list_orders_page(1)
            assert [o["code"] for o in page["orders"]] == [r2.ORDER_CODE]
            assert engine.order_detail(2, r2.ORDER_CODE) is None  # seller-scoped
        finally:
            engine.close()

    def test_v4_partial_delayed_confirmation_keeps_its_kind(self, tmp_path):
        import test_m6d_r2_history_head as r2
        from app.watcher import Watcher
        clock = ManualClock(r2.MOCK_START)
        with OrderEngine(tmp_path / "p.db", clock=clock) as engine:
            provision_mock(engine)
            chain = r2.LaggingChain()
            poller = Watcher(engine, chain, clock=engine.now)
            order = engine.create_order(1, 1001, "alex", 10, "d1")
            clock.advance(900)
            engine.expire_orders()
            chain.pay(4, order["code"], r2.MOCK_T + 30)
            assert poller.poll_once()["status"] == "healthy"
            detail = engine.order_detail(1, order["code"])
            assert detail["order"]["status"] == "expired" and detail["order"]["received_nano"] == "4"
            assert detail["reconciliation"]["kind"] == "delayed_confirmation"
            assert detail["reconciliation"]["chain_time"] == "2026-11-25T12:00:30Z"

    def test_v5_allocation_correction_on_the_stage2_fixture(self, tmp_path):
        import test_m43_late_allocation_correction as m43
        path = m43.migrated(tmp_path)
        record = m43.approve(m43.plan_of(path))
        with m43.engine_at(path, m43.APPLY) as engine:
            before = engine.order_detail(1, m43.ORDER)
            assert before["reconciliation"] == {"kind": "standard"}
            assert before["order"]["status"] == "expired"
            m43.apply(engine, record)
            snapshot_before = m43.content(path)
            detail = engine.order_detail(1, m43.ORDER)
            assert detail["reconciliation"] == {"kind": "allocation_correction", "chain_time": m43.CHAIN,
                                                "observed_at": m43.OBSERVED,
                                                "corrected_at": "2026-11-26T10:00:00Z"}
            assert (detail["order"]["status"], detail["order"]["received_nano"]) == ("paid", str(m43.AMOUNT))
            assert not any(key in detail["order"] for key in CHAT_KEYS)
            page = engine.list_orders_page(1, limit=20)
            assert m43.ORDER in [o["code"] for o in page["orders"]]
        assert m43.content(path) == snapshot_before  # the reads wrote nothing


# ---------------------------------------------------------------------------
# Mock-only fixtures command
# ---------------------------------------------------------------------------

def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def directory_state(directory: Path) -> dict:
    return {p.name: digest(p) for p in sorted(directory.iterdir()) if p.is_file()}


def run_cli(*args):
    """``python -m app.demo_fixtures`` (the first ``fixtures`` argument names the command)."""
    assert args[0] == "fixtures"
    return subprocess.run([sys.executable, "-m", "app.demo_fixtures", *args[1:]], cwd=BACKEND, capture_output=True,
                          text=True, timeout=60)


class TestFixturesCommand:
    def test_operator_cli_command_list_is_unchanged(self):
        cli = (BACKEND / "app" / "cli.py").read_text()
        assert 'choices=["provision", "pair", "revoke", "migrate", "register-merchant", "merchant-key", "merchants", "telegram-start", "suspend", "activate"]' in cli

    def test_registers_demo_customers_idempotently(self, tmp_path):
        database = tmp_path / "mock.db"
        with OrderEngine(database) as engine:
            provision_mock(engine)
        first = run_cli("fixtures", "--database", str(database))
        assert first.returncode == 0, first.stderr
        assert "SIMULATION only" in first.stdout and f"@{VIP}" in first.stdout
        second = run_cli("fixtures", "--database", str(database))
        assert second.returncode == 0 and second.stdout == first.stdout
        with OrderEngine(database) as engine:
            assert [c["username"] for c in engine.customer_roster(1)] == \
                ["alex", "bob", "maria_coffee_roasters", VIP]
            with engine.transaction() as conn:
                assert conn.execute("SELECT count(*) FROM orders").fetchone()[0] == 0
                assert conn.execute("SELECT count(*) FROM payments").fetchone()[0] == 0
                assert conn.execute("SELECT count(*) FROM seller_customers").fetchone()[0] == 4

    def test_refuses_a_testnet_demo_database_without_writing(self, tmp_path):
        from test_m4_application import config_for, empty_capture
        config = config_for(tmp_path)
        with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
            provision_testnet(engine, config, empty_capture(config, ManualClock(START)))
        path = Path(config.database_path)
        before = directory_state(tmp_path)
        result = run_cli("fixtures", "--database", str(path))
        assert result.returncode != 0
        assert "mock-only" in result.stderr
        assert directory_state(tmp_path) == before  # database and every sidecar byte-identical
        with pytest.raises(RuntimeError, match="mock-only"):
            add_demo_customers(path)
        assert directory_state(tmp_path) == before

    def test_refuses_the_genuine_testnet_provisioned_database(self, tmp_path):
        import test_m6d_r2_history_head as r2
        config = r2.provision_incident_database(tmp_path)
        path = Path(config.database_path)
        before = directory_state(tmp_path)
        with pytest.raises(RuntimeError, match="mock-only"):
            add_demo_customers(path)
        assert directory_state(tmp_path) == before

    def test_refuses_missing_foreign_and_unprovisioned_files(self, tmp_path):
        missing = tmp_path / "absent.db"
        result = run_cli("fixtures", "--database", str(missing))
        assert result.returncode != 0 and "not found" in result.stderr
        assert not missing.exists()
        foreign = tmp_path / "foreign.db"
        conn = sqlite3.connect(foreign)
        conn.execute("CREATE TABLE t (x)")
        conn.commit()
        conn.close()
        before = digest(foreign)
        with pytest.raises(RuntimeError, match="Refusing fixtures"):
            add_demo_customers(foreign)
        assert digest(foreign) == before
        unprovisioned = tmp_path / "empty.db"
        OrderEngine(unprovisioned).close()  # schema only: no seller, no checkpoint
        before = digest(unprovisioned)
        with pytest.raises(RuntimeError, match="mock-only"):
            add_demo_customers(unprovisioned)
        assert digest(unprovisioned) == before

    def test_engine_level_guard_also_refuses(self, tmp_path):
        # Defence in depth: even past the read-only precheck, require_mock_seller runs.
        database = tmp_path / "mock.db"
        with OrderEngine(database) as engine:
            provision_mock(engine)
        calls = []

        def factory(path):
            calls.append(path)
            engine = OrderEngine(path)
            engine.get_checkpoint = lambda seller: None  # type: ignore[method-assign]
            return engine
        with pytest.raises(RuntimeError, match="Mock mode requires"):
            add_demo_customers(database, engine_factory=factory)
        assert calls
        with OrderEngine(database) as engine:
            assert [c["username"] for c in engine.customer_roster(1)] == ["alex"]
