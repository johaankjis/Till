"""Combined mock-only HTTP/WebSocket/engine/adapter acceptance tests."""
from datetime import datetime, timezone
import json

from fastapi.testclient import TestClient
import pytest
from starlette.websockets import WebSocketDisconnect

from app.auth import Auth
from app.main import create_app
from app.orders import ManualClock, OrderEngine
from app.provision import provision_mock


@pytest.fixture
def demo(tmp_path):
    clock = ManualClock(datetime(2026, 11, 23, 8, tzinfo=timezone.utc))
    database = tmp_path / "demo.db"
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    app = create_app(database_path=str(database), clock=clock, poll_interval=3600)
    with TestClient(app) as client:
        response = client.post("/pair", json={"pairing_code": code})
        assert response.status_code == 200
        token = response.json()["session_token"]
        yield client, app.state.runtime, token, clock


def authenticate(ws, token):
    ws.send_json({"type": "authenticate", "token": token})
    return ws.receive_json()


def receive_until(ws, predicate):
    for _ in range(12):
        message = ws.receive_json()
        if predicate(message):
            return message
    raise AssertionError("Expected frame not received")


def prepare(ws):
    ws.send_json({"type": "prepare_charge"})
    return receive_until(ws, lambda m: m["type"] == "confirm")


def confirm(ws, draft):
    ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
    snapshot = receive_until(ws, lambda m: m["type"] == "snapshot" and m["open_orders"])
    return snapshot["open_orders"][0]


def headers(token):
    return {"Authorization": "Bearer " + token}


def test_hardcoded_confirm_telegram_partial_topup_paid_and_reconnect(demo):
    client, rt, token, _ = demo
    with client.websocket_connect("/ws", headers={"origin": "http://localhost:5173"}) as ws:
        initial = authenticate(ws, token)
        assert initial["simulation"] and initial["watcher"]["status"] == "healthy"
        assert initial["open_orders"] == []
        draft = prepare(ws)
        assert draft["amount_nano"] == "500000000"
        assert draft["customer"] == "alex"
        assert rt.engine.snapshot(1)["open_orders"] == []  # draft is not an order
        order = confirm(ws, draft)
        log = client.get("/demo/messages", headers=headers(token))
        assert log.status_code == 200 and log.json()["simulation"]
        text = json.dumps(log.json())
        assert order["code"] in text and "/pay/" in text
        page = client.get("/pay/" + order["code"])
        assert page.status_code == 200
        assert "SIMULATION" in page.text.upper()
        assert "amount=500000000" in page.text
        assert order["code"] in page.text
        public = client.get("/orders/" + order["code"]).json()
        assert "customer" not in public and "telegram_chat_id" not in public and "seller_id" not in public
        response = client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": "200000000"})
        assert response.status_code == 200
        assert response.json()["order"]["status"] == "underpaid"
        partial = receive_until(ws, lambda m: m["type"] == "snapshot" and m["open_orders"] and m["open_orders"][0]["status"] == "underpaid")
        assert partial["open_orders"][0]["remaining_nano"] == "300000000"
        assert "amount=300000000" in client.get("/pay/" + order["code"]).text
        response = client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": "300000000"})
        assert response.status_code == 200 and response.json()["order"]["status"] == "paid"
        paid = receive_until(ws, lambda m: m["type"] == "snapshot" and m["recent_terminal_orders"] and m["recent_terminal_orders"][0]["status"] == "paid")
        assert paid["today"] == {"count": 1, "total_nano": "500000000"}
        before = len(rt.transport.events)
        ws.send_json({"type": "confirm", "draft_id": draft["draft_id"]})
        replay = receive_until(ws, lambda m: m["type"] == "snapshot")
        assert replay["today"]["count"] == 1
        assert len(rt.transport.events) == before
        assert len(rt.engine.list_payments(1)) == 2
        assert "paid" in json.dumps(client.get("/demo/messages", headers=headers(token)).json()).lower()
        assert "ton://transfer/" not in client.get("/pay/" + order["code"]).text
    with client.websocket_connect("/ws") as ws:
        hydrated = authenticate(ws, token)
        assert hydrated["open_orders"] == []
        assert hydrated["recent_terminal_orders"][0]["code"] == order["code"]
        assert hydrated["recent_terminal_orders"][0]["status"] == "paid"


def test_simulated_overpayment_duplicate_and_cancellation(demo):
    client, rt, token, _ = demo
    with client.websocket_connect("/ws") as ws:
        authenticate(ws, token)
        order = confirm(ws, prepare(ws))
        response = client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": "700000000"})
        assert response.status_code == 200
        result = response.json()["order"]
        assert result["extra_nano"] == "200000000"
        assert rt.engine.today(1)["total_nano"] == "500000000"
        # No-op poll at the same head cannot count a transaction twice.
        rt.watcher.poll_once()
        assert len(rt.engine.list_payments(1)) == 1
        order2 = confirm(ws, prepare(ws))
        ws.send_json({"type": "cancel", "code": order2["code"]})
        receive_until(ws, lambda m: m["type"] == "snapshot" and any(o["code"] == order2["code"] and o["status"] == "cancelled" for o in m["recent_terminal_orders"]))
        response = client.post("/demo/transactions", headers=headers(token), json={"code": order2["code"], "amount_nano": "500000000"})
        assert response.json()["order"]["status"] == "cancelled"
        assert rt.engine.list_payments(1)[-1]["classification"] == "late"


def test_expiry_and_disconnected_draft_cannot_create_order(demo):
    client, rt, token, clock = demo
    with client.websocket_connect("/ws") as ws:
        authenticate(ws, token)
        abandoned = prepare(ws)
    with client.websocket_connect("/ws") as ws:
        authenticate(ws, token)
        ws.send_json({"type": "confirm", "draft_id": abandoned["draft_id"]})
        assert receive_until(ws, lambda m: m["type"] == "error")
        assert rt.engine.snapshot(1)["open_orders"] == []
        order = confirm(ws, prepare(ws))
        clock.advance(seconds=600)
        assert client.get("/orders/" + order["code"]).json()["status"] == "expired"
        result = client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": "500000000"})
        assert result.json()["order"]["status"] == "expired"
        assert rt.engine.list_payments(1)[-1]["classification"] == "late"


def test_auth_origin_and_mock_endpoint_boundaries(demo):
    client, rt, token, _ = demo
    assert client.get("/demo/messages").status_code == 401
    assert client.post("/demo/transactions", json={}).status_code == 401
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws", headers={"origin": "https://untrusted.invalid"}) as ws:
            authenticate(ws, token)
    with pytest.raises(WebSocketDisconnect):
        with client.websocket_connect("/ws") as ws:
            ws.send_json({"type": "prepare_charge"})
            ws.receive_json()
    for amount in [True, 0.5, "1e9", "0", "9223372036854775808"]:
        assert client.post("/demo/transactions", headers=headers(token), json={"code": "unused", "amount_nano": amount}).status_code == 400
    with client.websocket_connect("/ws") as ws:
        authenticate(ws, token)
        rt.auth.revoke_all()
        ws.send_json({"type": "request_snapshot"})
        with pytest.raises(WebSocketDisconnect):
            ws.receive_json()
    with pytest.raises(ValueError):
        create_app(mode="mainnet")


def test_restart_recovers_mock_history_checkpoint_and_existing_message(tmp_path):
    clock = ManualClock(datetime(2026, 11, 23, 8, tzinfo=timezone.utc))
    database = tmp_path / "restart.db"
    with OrderEngine(database, clock=clock) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    with TestClient(create_app(database_path=str(database), clock=clock, poll_interval=3600)) as client:
        token = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            order = confirm(ws, prepare(ws))
            assert client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": "200000000"}).status_code == 200
            before = client.get("/demo/messages", headers=headers(token)).json()["messages"]
            assert len(before) == 1
            message_id = before[0]["message_id"]
    with TestClient(create_app(database_path=str(database), clock=clock, poll_interval=3600)) as client:
        with client.websocket_connect("/ws") as ws:
            state = authenticate(ws, token)
            assert state["watcher"]["status"] == "healthy"
            assert state["open_orders"][0]["received_nano"] == "200000000"
            response = client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": "300000000"})
            assert response.status_code == 200 and response.json()["order"]["status"] == "paid"
            messages = client.get("/demo/messages", headers=headers(token)).json()["messages"]
            assert len(messages) == 1 and messages[0]["message_id"] == message_id
            assert "PAID" in messages[0]["text"]
            rt = client.app.state.runtime
            assert len(rt.engine.list_payments(1)) == 2
            checkpoint = rt.engine.get_checkpoint(1)
            assert checkpoint.tx_lt == rt.chain.history(rt.engine.get_seller(1)["wallet_address"])[-1]["lt"]


def test_missing_mock_history_does_not_reset_checkpoint(tmp_path):
    database = tmp_path / "lost-chain.db"
    with OrderEngine(database) as engine:
        provision_mock(engine)
        code = Auth(engine).issue_pairing_code()
    with TestClient(create_app(database_path=str(database), poll_interval=3600)) as client:
        token = client.post("/pair", json={"pairing_code": code}).json()["session_token"]
        with client.websocket_connect("/ws") as ws:
            authenticate(ws, token)
            order = confirm(ws, prepare(ws))
            client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": "500000000"})
            boundary = client.app.state.runtime.engine.get_checkpoint(1)
    (tmp_path / "lost-chain.db.mock-chain.json").unlink()
    with TestClient(create_app(database_path=str(database), poll_interval=3600)) as client:
        with client.websocket_connect("/ws") as ws:
            snapshot = authenticate(ws, token)
            assert snapshot["watcher"]["status"] == "error"
            assert snapshot["recent_terminal_orders"][0]["status"] == "paid"
            assert client.app.state.runtime.engine.get_checkpoint(1) == boundary
            ws.send_json({"type": "prepare_charge"})
            assert ws.receive_json()["type"] == "error"


def test_large_received_aggregate_is_rendered_and_acknowledged_exactly(demo):
    client, rt, token, _ = demo
    with client.websocket_connect("/ws") as ws:
        authenticate(ws, token)
        order = confirm(ws, prepare(ws))
        for amount in ["1", str(2**63 - 1)]:
            response = client.post("/demo/transactions", headers=headers(token), json={"code": order["code"], "amount_nano": amount})
            assert response.status_code == 200
        result = response.json()["order"]
        assert result["received_nano"] == str(2**63)
        assert result["extra_nano"] == str(2**63 - 500_000_000)
        assert result["status"] == "paid"
        stored = rt.engine.get_order(order["code"])
        assert not stored["telegram_sync_pending"] and stored["telegram_error"] is None
        page = client.get("/pay/" + order["code"])
        assert page.status_code == 200 and "ton://transfer/" not in page.text
