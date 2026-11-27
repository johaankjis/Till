"""Adapter tests: Telegram transports (mock + mocked HTTP) and the bot adapter.

Live evidence distinction: no test contacts the real Bot API. The HTTP
transport tests mock ``urllib`` and assert the injected-token contract — the
token appears only in the request URL and never in any exception or the
environment.
"""

from __future__ import annotations

import json
from unittest.mock import patch

import pytest

from app import telegram
from app.contracts import DomainError
from test_adapters_support import (
    CUSTOMER_CHAT_ID, FakeEngine, FULL_CODE, RECEIVER, make_order, run,
)

TOKEN = "123456:test-token-secret-value"
BASE = "https://till.example"


def start_update(text, telegram_id=90001, chat_id=CUSTOMER_CHAT_ID, username="Alex"):
    return {
        "update_id": 7,
        "message": {
            "message_id": 55,
            "date": 1790000000,
            "text": text,
            "from": {"id": telegram_id, "is_bot": False, "username": username},
            "chat": {"id": chat_id, "type": "private"},
        },
    }


class FakeHTTPResponse:
    def __init__(self, body):
        self._body = body

    def read(self, amount=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        return False


class TestMockTelegramTransport:
    def test_send_records_message_and_event(self):
        transport = telegram.MockTelegramTransport()
        result = run(transport.send_message(1001, "hello", {"inline_keyboard": []}))
        assert isinstance(result["message_id"], int)
        assert result["chat"]["id"] == 1001
        assert len(transport.messages) == 1
        assert transport.events == [
            {"op": "send", "chat_id": 1001, "text": "hello",
             "reply_markup": {"inline_keyboard": []}, "ok": True, "error": None,
             "message_id": result["message_id"]}
        ]

    def test_edit_updates_the_same_message(self):
        transport = telegram.MockTelegramTransport()
        sent = run(transport.send_message(1001, "first"))
        run(transport.edit_message(1001, sent["message_id"], "second", None))
        message = transport.messages[sent["message_id"]]
        assert message["text"] == "second"
        assert message["edits"] == 1
        assert [event["op"] for event in transport.events] == ["send", "edit"]

    def test_scripted_failures_raise_and_are_recorded(self):
        transport = telegram.MockTelegramTransport()
        transport.fail_next_send()
        transport.fail_next_edit(2)
        with pytest.raises(telegram.TelegramError, match="send failure"):
            run(transport.send_message(1001, "hello"))
        sent = run(transport.send_message(1001, "hello"))
        with pytest.raises(telegram.TelegramError, match="edit failure"):
            run(transport.edit_message(1001, sent["message_id"], "x"))
        with pytest.raises(telegram.TelegramError, match="edit failure"):
            run(transport.edit_message(1001, sent["message_id"], "x"))
        run(transport.edit_message(1001, sent["message_id"], "x"))
        assert [event["ok"] for event in transport.events] == [False, True, False, False, True]

    def test_edit_rejects_unknown_or_foreign_messages(self):
        transport = telegram.MockTelegramTransport()
        sent = run(transport.send_message(1001, "hello"))
        with pytest.raises(telegram.TelegramError):
            run(transport.edit_message(1002, sent["message_id"], "x"))
        with pytest.raises(telegram.TelegramError):
            run(transport.edit_message(1001, 999999, "x"))


class TestTelegramHTTPTransport:
    def make_transport(self, **kwargs):
        return telegram.TelegramHTTPTransport(TOKEN, **kwargs)

    def patched_urlopen(self):
        return patch("app.telegram._telegram_urlopen")

    def test_send_message_hits_documented_api_with_bounded_timeout(self):
        transport = self.make_transport()
        capture = {}

        def fake_urlopen(request, timeout=None):
            capture["url"] = request.full_url
            capture["timeout"] = timeout
            capture["data"] = json.loads(request.data)
            return FakeHTTPResponse(json.dumps({"ok": True, "result": {"message_id": 42}}).encode())

        with self.patched_urlopen() as urlopen:
            urlopen.side_effect = fake_urlopen
            result = run(transport.send_message(
                1001, "Pay 0.5 GRAM", {"inline_keyboard": [[{"text": "Pay", "url": "https://x"}]]}
            ))
        assert result == {"message_id": 42}
        assert capture["url"] == f"https://api.telegram.org/bot{TOKEN}/sendMessage"
        assert capture["timeout"] == 10.0
        assert capture["data"] == {
            "chat_id": 1001,
            "text": "Pay 0.5 GRAM",
            "reply_markup": {"inline_keyboard": [[{"text": "Pay", "url": "https://x"}]]},
        }

    def test_edit_message_explicitly_removes_the_previous_pay_keyboard(self):
        transport = self.make_transport()
        capture = {}

        def fake_urlopen(request, timeout=None):
            capture["url"] = request.full_url
            capture["data"] = json.loads(request.data)
            return FakeHTTPResponse(json.dumps({"ok": True, "result": {"message_id": 42}}).encode())

        with self.patched_urlopen() as urlopen:
            urlopen.side_effect = fake_urlopen
            run(transport.edit_message(1001, 77, "updated"))
        assert capture["url"] == f"https://api.telegram.org/bot{TOKEN}/editMessageText"
        assert capture["data"] == {"chat_id": 1001, "message_id": 77, "text": "updated",
                                   "reply_markup": {"inline_keyboard": []}}

    def test_token_is_never_discovered_from_the_environment(self, monkeypatch):
        monkeypatch.setenv("TELEGRAM_BOT_TOKEN", "env-token-value")
        monkeypatch.setenv("BOT_TOKEN", "env-token-value")
        transport = self.make_transport()
        capture = {}

        def fake_urlopen(request, timeout=None):
            capture["url"] = request.full_url
            return FakeHTTPResponse(json.dumps({"ok": True, "result": {"message_id": 1}}).encode())

        with self.patched_urlopen() as urlopen:
            urlopen.side_effect = fake_urlopen
            run(transport.send_message(1001, "hello"))
        assert "env-token-value" not in capture["url"]
        assert TOKEN in capture["url"]

    @pytest.mark.parametrize("body", [
        b'{"ok": false, "description": "chat not found"}',
        b'{"ok": true, "result": 5}',
        b"not json",
        b'{"ok": true}',
    ])
    def test_rejected_responses_raise_generic_errors(self, body):
        transport = self.make_transport()
        with self.patched_urlopen() as urlopen:
            urlopen.return_value = FakeHTTPResponse(body)
            with pytest.raises(telegram.TelegramError) as excinfo:
                run(transport.send_message(1001, "hello"))
        assert TOKEN not in str(excinfo.value)
        assert TOKEN not in str(excinfo.value.args)

    def test_http_and_url_errors_never_expose_the_token(self):
        import urllib.error

        transport = self.make_transport()
        for raiser in (
            lambda request, timeout: (_ for _ in ()).throw(
                urllib.error.HTTPError(request.full_url, 429, "Too Many Requests", {}, None)
            ),
            lambda request, timeout: (_ for _ in ()).throw(
                urllib.error.URLError("connection refused")
            ),
            lambda request, timeout: (_ for _ in ()).throw(OSError("socket error")),
        ):
            with self.patched_urlopen() as urlopen:
                urlopen.side_effect = raiser
                with pytest.raises(telegram.TelegramError) as excinfo:
                    run(transport.send_message(1001, "hello"))
            assert TOKEN not in str(excinfo.value)
            assert TOKEN not in str(excinfo.value.args)
            assert excinfo.value.__cause__ is None

    def test_response_size_bound(self):
        transport = self.make_transport(max_response_bytes=8)
        with self.patched_urlopen() as urlopen:
            urlopen.return_value = FakeHTTPResponse(b"0123456789")
            with pytest.raises(telegram.TelegramError, match="size bound"):
                run(transport.send_message(1001, "hello"))

    def test_constructor_validation(self):
        with pytest.raises(DomainError):
            telegram.TelegramHTTPTransport("")
        with pytest.raises(DomainError):
            telegram.TelegramHTTPTransport(None)
        with pytest.raises(ValueError):
            telegram.TelegramHTTPTransport("x", timeout=0)


class TestBotAdapterSync:
    def make_adapter(self, transport):
        return telegram.BotAdapter(transport, BASE)

    def test_first_send_uses_customer_chat_and_acks_identity(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        engine.pending = [make_order()]
        run(self.make_adapter(transport).sync_pending(engine, 1))
        assert len(transport.events) == 1
        send = transport.events[0]
        assert send["text"] == f"Pay 0.5 GRAM to Sam's Coffee\n{FULL_CODE} · @alex"
        assert send["reply_markup"] == {
            "inline_keyboard": [[{"text": "Pay 0.5 GRAM", "url": f"{BASE}/pay/{FULL_CODE}"}]]
        }
        assert engine.acks == [(FULL_CODE, CUSTOMER_CHAT_ID, send["message_id"], "pending", "0")]
        assert engine.pending == []

    def test_underpaid_edit_updates_remainder_in_the_original_message(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        sent = run(transport.send_message(CUSTOMER_CHAT_ID, "original"))
        engine.pending = [make_order(
            status="underpaid", received_nano="200000000",
            telegram_chat_id=CUSTOMER_CHAT_ID, telegram_message_id=sent["message_id"],
        )]
        run(self.make_adapter(transport).sync_pending(engine))
        assert [event["op"] for event in transport.events] == ["send", "edit"]
        edit = transport.events[1]
        assert "remaining 0.3 GRAM" in edit["text"]
        assert edit["reply_markup"]["inline_keyboard"][0][0]["text"] == "Pay 0.3 GRAM"
        assert edit["reply_markup"]["inline_keyboard"][0][0]["url"] == f"{BASE}/pay/{FULL_CODE}"
        assert engine.acks == [(FULL_CODE, CUSTOMER_CHAT_ID, sent["message_id"],
                                "underpaid", "200000000")]

    def test_paid_edits_the_receipt_into_the_original_message_without_keyboard(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        sent = run(transport.send_message(CUSTOMER_CHAT_ID, "original"))
        engine.pending = [make_order(
            status="paid", received_nano="500000000",
            telegram_chat_id=CUSTOMER_CHAT_ID, telegram_message_id=sent["message_id"],
        )]
        run(self.make_adapter(transport).sync_pending(engine))
        # Never a separate receipt: exactly one edit, zero additional sends.
        assert [event["op"] for event in transport.events] == ["send", "edit"]
        edit = transport.events[1]
        assert edit["text"].startswith("PAID · 0.5 GRAM")
        assert edit["reply_markup"] is None
        assert engine.acks == [(FULL_CODE, CUSTOMER_CHAT_ID, sent["message_id"],
                                "paid", "500000000")]

    def test_overpayment_is_reported_without_inflating_the_requested_amount(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        sent = run(transport.send_message(CUSTOMER_CHAT_ID, "original"))
        engine.pending = [make_order(
            status="paid", received_nano="600000000",
            telegram_chat_id=CUSTOMER_CHAT_ID, telegram_message_id=sent["message_id"],
        )]
        run(self.make_adapter(transport).sync_pending(engine))
        assert "Received 0.6 GRAM" in transport.events[1]["text"]
        assert "0.5 GRAM" in transport.events[1]["text"]

    def test_terminal_first_delivery_never_offers_an_outdated_pay_button(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        engine.pending = [make_order(status="expired", received_nano="200000000")]
        run(self.make_adapter(transport).sync_pending(engine))
        assert len(transport.events) == 1
        assert transport.events[0]["op"] == "send"
        assert transport.events[0]["reply_markup"] is None
        assert transport.events[0]["text"].startswith("EXPIRED · 0.5 GRAM")
        assert "Received 0.2 GRAM" in transport.events[0]["text"]

    def test_failed_send_is_reported_and_retried_to_a_single_message(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        engine.pending = [make_order()]
        adapter = self.make_adapter(transport)
        transport.fail_next_send()
        run(adapter.sync_pending(engine))
        assert engine.acks == []
        assert len(engine.failures) == 1
        assert engine.failures[0][0] == FULL_CODE
        assert engine.pending, "order must stay pending for retry"
        # Retry: one more send attempt that succeeds; still exactly one message.
        run(adapter.sync_pending(engine))
        assert [event["op"] for event in transport.events] == ["send", "send"]
        assert [event["ok"] for event in transport.events] == [False, True]
        assert len(transport.messages) == 1
        assert engine.acks and engine.pending == []

    def test_failed_edit_retries_the_same_message_id(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        sent = run(transport.send_message(CUSTOMER_CHAT_ID, "original"))
        engine.pending = [make_order(
            status="underpaid", received_nano="100000000",
            telegram_chat_id=CUSTOMER_CHAT_ID, telegram_message_id=sent["message_id"],
        )]
        adapter = self.make_adapter(transport)
        transport.fail_next_edit()
        run(adapter.sync_pending(engine))
        assert engine.acks == []
        assert engine.failures
        run(adapter.sync_pending(engine))
        assert [event["op"] for event in transport.events] == ["send", "edit", "edit"]
        assert engine.acks == [(FULL_CODE, CUSTOMER_CHAT_ID, sent["message_id"],
                                "underpaid", "100000000")]

    def test_missing_chat_identity_is_a_safe_failure(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        engine.pending = [make_order(chat_id=None)]
        run(self.make_adapter(transport).sync_pending(engine))
        assert transport.events == []
        assert engine.failures == [(FULL_CODE, "order has no telegram chat identity")]

    def test_invalid_amount_data_is_a_safe_failure(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        engine.pending = [make_order(amount_nano="12.5")]
        run(self.make_adapter(transport).sync_pending(engine))
        assert transport.events == []
        assert engine.failures and engine.failures[0][0] == FULL_CODE

    def test_multiple_pending_orders_are_synced_in_sequence(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        engine.pending = [
            make_order(code="TILL-7F3K9Q2M6R8X"),
            make_order(code="TILL-AAAAAAAAAAAA", chat_id=1002),
        ]
        run(self.make_adapter(transport).sync_pending(engine))
        assert len(transport.events) == 2
        assert engine.pending == []
        assert {ack[0] for ack in engine.acks} == {"TILL-7F3K9Q2M6R8X", "TILL-AAAAAAAAAAAA"}

    def test_redacted_errors_strip_urls_and_are_bounded(self):
        engine = FakeEngine()
        transport = telegram.MockTelegramTransport()
        engine.pending = [make_order()]
        adapter = self.make_adapter(transport)
        with patch.object(
            telegram.TelegramError, "__str__",
            lambda self: f"boom https://api.telegram.org/bot{TOKEN}/sendMessage " + "x" * 400,
        ):
            transport.fail_next_send()
            run(adapter.sync_pending(engine))
        recorded = engine.failures[0][1]
        assert "[url-redacted]" in recorded
        assert TOKEN not in recorded
        assert len(recorded) <= 200

    def test_constructor_validates_base_url(self):
        transport = telegram.MockTelegramTransport()
        for bad in ("ftp://x", "javascript:alert(1)", "till.example", "", None):
            with pytest.raises(DomainError):
                telegram.BotAdapter(transport, bad)


class TestBotAdapterUpdates:
    def test_start_payload_upserts_membership_from_numeric_ids(self):
        engine = FakeEngine()
        adapter = telegram.BotAdapter(telegram.MockTelegramTransport(), BASE)
        result = run(adapter.handle_update(engine, start_update("/start s_1")))
        assert result["action"] == "upserted"
        assert engine.upserts == [(1, 90001, CUSTOMER_CHAT_ID, "alex")]

    def test_start_is_idempotent(self):
        engine = FakeEngine()
        adapter = telegram.BotAdapter(telegram.MockTelegramTransport(), BASE)
        update = start_update("/start s_1")
        run(adapter.handle_update(engine, update))
        run(adapter.handle_update(engine, start_update("/start s_1", username="@Alex")))
        assert len(engine.customers) == 1
        assert engine.customers[90001]["username"] == "alex"
        assert len(engine.upserts) == 2

    def test_foreign_seller_payload_grants_no_membership(self):
        engine = FakeEngine()
        adapter = telegram.BotAdapter(telegram.MockTelegramTransport(), BASE)
        result = run(adapter.handle_update(engine, start_update("/start s_2")))
        assert result["action"] == "ignored"
        assert engine.upserts == []

    def test_legacy_payload_for_another_seller_is_ignored_even_for_a_scoped_adapter(self):
        # M9 (docs/72 §6): only s_1 is a legacy payload; seller ids are never enumerable.
        engine = FakeEngine()
        adapter = telegram.BotAdapter(telegram.MockTelegramTransport(), BASE)
        result = run(adapter.handle_update(engine, start_update("/start s_2"), seller_id=2))
        assert result["action"] == "ignored"
        assert engine.upserts == []

    @pytest.mark.parametrize("text", [
        "/start", "/start s_", "/start s_abc", "/start s_1 extra",
        "/start s_99999999999999", "/start s_0x10", "hello", "/help",
    ])
    def test_non_matching_texts_are_ignored(self, text):
        engine = FakeEngine()
        adapter = telegram.BotAdapter(telegram.MockTelegramTransport(), BASE)
        result = run(adapter.handle_update(engine, start_update(text)))
        assert result["action"] == "ignored"
        assert engine.upserts == []

    @pytest.mark.parametrize("update", [
        None, "x", {}, {"message": None}, {"message": {}},
        {"message": {"text": "/start s_1"}},  # no from/chat
        {"message": {"text": "/start s_1", "from": {"id": 90001}}},
        {"message": {"text": "/start s_1", "from": {"id": "90001"}, "chat": {"id": 1}}},
        {"message": {"text": "/start s_1", "from": {"id": True}, "chat": {"id": 1}}},
        {"message": {"text": 5, "from": {"id": 1}, "chat": {"id": 1}}},
        {"edited_message": {"text": "/start s_1", "from": {"id": 1}, "chat": {"id": 1}}},
        {"callback_query": {"from": {"id": 1}}},
    ])
    def test_malformed_or_unverified_updates_are_ignored(self, update):
        engine = FakeEngine()
        adapter = telegram.BotAdapter(telegram.MockTelegramTransport(), BASE)
        result = run(adapter.handle_update(engine, update))
        assert result["action"] == "ignored"
        assert engine.upserts == []

    def test_username_normalization(self):
        engine = FakeEngine()
        adapter = telegram.BotAdapter(telegram.MockTelegramTransport(), BASE)
        run(adapter.handle_update(engine, start_update("/start s_1", username="@Bo")))
        assert engine.upserts[-1][3] == "bo"
        run(adapter.handle_update(engine, start_update("/start s_1", username=123)))
        assert engine.upserts[-1][3] is None
        run(adapter.handle_update(engine, start_update("/start s_1", username="")))
        assert engine.upserts[-1][3] is None
