"""Milestone 4 adapter tests: live-check CLI gating, check functions, and the
Telegram/TON/Deepgram readiness review (OpenCode ownership).

Evidence boundaries: no test here contacts Toncenter, Telegram, Deepgram or
any wallet. CLI authorization gating is asserted with guards that fail on any
secret read or live-transport construction, and every authorized path under
test runs against injected fakes or committed probe fixtures. Fixture replays
are captured-chain data replayed read-only; nothing in this file is live
acceptance evidence, and no STT call is ever made.
"""

from __future__ import annotations

import asyncio
from copy import deepcopy
import json
from pathlib import Path
import shutil
import tempfile
from unittest.mock import patch

import pytest

from app import live_checks, payments, stt, telegram, watcher
from app.contracts import Checkpoint
from app.orders import ManualClock, OrderEngine
from app.voice_contracts import AudioFormat, VoiceError
from test_adapters_support import FakeEngine, RECEIVER, identity_of, load_probe_fixture
from test_orders_support import HALF, START, WALLET
from test_stt_deepgram import (
    FakeServerConnection,
    FakeTransport,
    Recorder,
    make_adapter,
    results_message,
    run,
    wait_until,
)

TOKEN = "123456:TEST-TOKEN-never-a-live-credential"
EMPTY = Checkpoint(tx_hash=None, tx_lt=None)


class FakeHTTPResponse:
    def __init__(self, body):
        self._body = body

    def read(self, amount=-1):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exception):
        return False


class FakeTonClient:
    """Injected chain-client double: records calls, serves scripted rows."""

    def __init__(self, rows=None, error=None):
        self.rows = rows if rows is not None else []
        self.error = error
        self.calls = []

    def fetch_page(self, account, limit=20, end_lt=None):
        self.calls.append((account, limit, end_lt))
        if self.error is not None:
            raise self.error
        return deepcopy(self.rows)


class GuardToncenter:
    def __init__(self, *args, **kwargs):
        raise AssertionError("live Toncenter client constructed in a blocked/default run")


class GuardTelegramTransport:
    def __init__(self, *args, **kwargs):
        raise AssertionError("live Telegram transport constructed in a blocked/default run")


def guard_everything(monkeypatch):
    """Fail the test on any secret-file read or live-transport construction."""

    def guarded_read(self, *args, **kwargs):
        raise AssertionError("secret file was read in a blocked/default run")

    monkeypatch.setattr(Path, "read_text", guarded_read)
    monkeypatch.setattr(watcher, "ToncenterClient", GuardToncenter)
    monkeypatch.setattr(telegram, "TelegramHTTPTransport", GuardTelegramTransport)


def run_cli(monkeypatch, capsys, argv):
    code = live_checks.main(argv)
    out = capsys.readouterr().out
    return code, json.loads(out), out


def blocked(result, fragment):
    assert result["status"] == "blocked", result
    assert fragment in result["reason"]


# ---------------------------------------------------------------------------
# CLI authorization gating: default blocked before any secret read or network
# ---------------------------------------------------------------------------


class TestCLIAuthorizationGating:
    def test_default_command_blocks_everything_without_any_access(self, monkeypatch, capsys):
        guard_everything(monkeypatch)
        code, report, out = run_cli(monkeypatch, capsys, [])
        assert code == live_checks.EXIT_BLOCKED
        assert report["authorization"] == {"network": False, "telegram_send": False}
        assert [r["check"] for r in report["checks"]] == list(live_checks.ALL_CHECKS)
        for result in report["checks"]:
            assert result["status"] == "blocked", result

    def test_ton_check_blocks_before_network_without_authorization(self, monkeypatch, capsys, tmp_path):
        guard_everything(monkeypatch)
        token = tmp_path / "token.txt"
        token.write_text(TOKEN)
        token.chmod(0o600)
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "ton-account", "--receiver", RECEIVER,
            "--telegram-token-file", str(token),
        ])
        assert code == live_checks.EXIT_BLOCKED
        blocked(report["checks"][0], "--authorize-network")

    def test_telegram_account_blocks_without_network_authorization(self, monkeypatch, capsys, tmp_path):
        guard_everything(monkeypatch)
        token = tmp_path / "token.txt"
        token.write_text(TOKEN)
        token.chmod(0o600)
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "telegram-account", "--telegram-token-file", str(token),
        ])
        assert code == live_checks.EXIT_BLOCKED
        blocked(report["checks"][0], "--authorize-network")

    def test_telegram_send_requires_separate_send_authorization(self, monkeypatch, capsys, tmp_path):
        guard_everything(monkeypatch)
        token = tmp_path / "token.txt"
        token.write_text(TOKEN)
        token.chmod(0o600)
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "telegram-send", "--authorize-network",
            "--telegram-token-file", str(token), "--chat-id", "1001",
        ])
        assert code == live_checks.EXIT_BLOCKED
        blocked(report["checks"][0], "--authorize-send")

    def test_telegram_send_blocks_on_missing_chat_id_before_token_read(self, monkeypatch, capsys, tmp_path):
        guard_everything(monkeypatch)
        token = tmp_path / "token.txt"
        token.write_text(TOKEN)
        token.chmod(0o600)
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "telegram-send", "--authorize-network", "--authorize-send",
            "--telegram-token-file", str(token),
        ])
        assert code == live_checks.EXIT_BLOCKED
        blocked(report["checks"][0], "chat id is required")

    def test_missing_token_file_argument_is_a_blocked_prerequisite(self, monkeypatch, capsys):
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "telegram-account", "--authorize-network",
        ])
        assert code == live_checks.EXIT_BLOCKED
        blocked(report["checks"][0], "token file is required")

    def test_unreadable_token_file_fails_without_transport_construction(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setattr(telegram, "TelegramHTTPTransport", GuardTelegramTransport)
        missing = tmp_path / "absent.txt"
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "telegram-account", "--authorize-network",
            "--telegram-token-file", str(missing),
        ])
        assert code == live_checks.EXIT_FAILED
        assert report["checks"][0]["status"] == "failed"
        assert "could not be read" in report["checks"][0]["reason"]

    def test_malformed_token_file_fails_without_echoing_content(self, monkeypatch, capsys, tmp_path):
        monkeypatch.setattr(telegram, "TelegramHTTPTransport", GuardTelegramTransport)
        token = tmp_path / "token.txt"
        token.write_text("first-line-secret\nsecond-line-secret")
        token.chmod(0o600)
        code, report, out = run_cli(monkeypatch, capsys, [
            "--check", "telegram-account", "--authorize-network",
            "--telegram-token-file", str(token),
        ])
        assert code == live_checks.EXIT_FAILED
        assert "exactly one token" in report["checks"][0]["reason"]
        assert "first-line-secret" not in out and "second-line-secret" not in out

    def test_authorized_telegram_account_composes_injected_transport(self, monkeypatch, capsys, tmp_path):
        token = tmp_path / "token.txt"
        token.write_text("123456:CLI-SECRET-TOKEN")
        token.chmod(0o600)

        class FakeTransportCLI:
            def __init__(self, token, *, timeout=10.0):
                self.token = token

            async def get_me(self):
                return {"id": 4242, "is_bot": True, "username": "till_ops_bot"}

        monkeypatch.setattr(telegram, "TelegramHTTPTransport", FakeTransportCLI)
        code, report, out = run_cli(monkeypatch, capsys, [
            "--check", "telegram-account", "--authorize-network",
            "--telegram-token-file", str(token),
        ])
        assert code == live_checks.EXIT_OK
        result = report["checks"][0]
        assert result["status"] == "passed"
        assert result["details"]["bot_id"] == 4242
        assert result["details"]["bot_username"] == "till_ops_bot"
        assert "CLI-SECRET-TOKEN" not in out

    def test_authorized_ton_check_composes_injected_client(self, monkeypatch, capsys):
        chain = watcher.MockChainClient()
        chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        chain.append_payment(RECEIVER, 200000000, None)
        client = FakeTonClient(chain.fetch_page(RECEIVER))
        monkeypatch.setattr(watcher, "ToncenterClient", lambda **kwargs: client)
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "ton-account", "--authorize-network", "--receiver", RECEIVER,
        ])
        assert code == live_checks.EXIT_OK
        result = report["checks"][0]
        assert result["status"] == "passed"
        assert result["details"]["normalization"] == {
            "accepted": 2, "skip": 0, "unsupported": 0, "examples": [],
        }
        assert result["details"]["rows_examined"] == 2
        assert client.calls == [(RECEIVER, 20, None)]
        assert "endpoint" not in result["details"]  # injected double is not the fixed endpoint

    def test_authorized_ton_check_without_receiver_is_blocked(self, monkeypatch, capsys):
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "ton-account", "--authorize-network",
        ])
        assert code == live_checks.EXIT_BLOCKED
        blocked(report["checks"][0], "receiver address is required")

    def test_authorized_ton_check_with_invalid_receiver_fails_before_fetch(self, monkeypatch, capsys):
        client = FakeTonClient([])
        monkeypatch.setattr(watcher, "ToncenterClient", lambda **kwargs: client)
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "ton-account", "--authorize-network", "--receiver", "not-an-address",
        ])
        assert code == live_checks.EXIT_FAILED
        assert "invalid" in report["checks"][0]["reason"]
        assert client.calls == []

    def test_authorized_ton_check_with_invalid_limit_fails(self, monkeypatch, capsys):
        client = FakeTonClient([])
        monkeypatch.setattr(watcher, "ToncenterClient", lambda **kwargs: client)
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "ton-account", "--authorize-network", "--receiver", RECEIVER,
            "--ton-limit", "21",
        ])
        assert code == live_checks.EXIT_FAILED
        assert "limit" in report["checks"][0]["reason"]
        assert client.calls == []

    def test_deepgram_static_check_is_blocked_but_reports_valid_config(self, monkeypatch, capsys):
        code, report, _ = run_cli(monkeypatch, capsys, ["--check", "deepgram"])
        assert code == live_checks.EXIT_BLOCKED
        result = report["checks"][0]
        blocked(result, "paid API")
        assert result["details"]["model"] == "nova-3"
        assert result["details"]["endpoint"] == stt.DEEPGRAM_LISTEN_URL

    def test_deepgram_static_check_rejects_unsupported_model(self, monkeypatch, capsys):
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "deepgram", "--stt-model", "not-a-model",
        ])
        assert code == live_checks.EXIT_FAILED
        assert report["checks"][0]["status"] == "failed"

    def test_blocked_takes_exit_precedence_over_failed(self, monkeypatch, capsys):
        code, report, _ = run_cli(monkeypatch, capsys, [
            "--check", "deepgram", "--stt-model", "not-a-model",
            "--check", "ton-account",
        ])
        assert code == live_checks.EXIT_BLOCKED
        statuses = {r["check"]: r["status"] for r in report["checks"]}
        assert statuses == {"deepgram": "failed", "ton-account": "blocked"}


# ---------------------------------------------------------------------------
# Telegram check functions (injected transports)
# ---------------------------------------------------------------------------


class TestCheckTelegramAccount:
    def test_passed_reports_public_bot_identity_only(self):
        class Transport:
            async def get_me(self):
                return {"id": 4242, "is_bot": True, "username": "till_ops_bot",
                        "first_name": "Ops"}

        result = run(live_checks.check_telegram_account(Transport()))
        assert result["status"] == "passed"
        assert result["details"] == {"bot_id": 4242, "bot_username": "till_ops_bot"}
        assert "read-only" in result["scope"]

    def test_telegram_error_is_redacted_and_credential_free(self):
        class Transport:
            async def get_me(self):
                raise telegram.TelegramError(
                    "POST https://api.telegram.org/bot123456:SECRETKEY/getMe failed")

        result = run(live_checks.check_telegram_account(Transport()))
        assert result["status"] == "failed"
        dumped = json.dumps(result)
        assert "SECRETKEY" not in dumped and "api.telegram.org" not in dumped

    def test_transport_without_get_me_is_an_error(self):
        result = run(live_checks.check_telegram_account(object()))
        assert result["status"] == "error"
        assert "get_me" in result["reason"]

    def test_malformed_identity_is_an_error(self):
        class Transport:
            async def get_me(self):
                return ["not", "a", "dict"]

        assert run(live_checks.check_telegram_account(Transport()))["status"] == "error"
        assert run(live_checks.check_telegram_account(
            type("T", (), {"get_me": lambda self: {"id": "x", "is_bot": True, "username": "u"}})()
        ))["status"] == "error"

    def test_non_bot_account_is_failed(self):
        class Transport:
            async def get_me(self):
                return {"id": 1, "is_bot": False, "username": "not_a_bot"}

        result = run(live_checks.check_telegram_account(Transport()))
        assert result["status"] == "failed"
        assert "not a bot" in result["reason"]

    def test_mock_transport_supports_the_read_only_diagnostic(self):
        transport = telegram.MockTelegramTransport()
        result = run(live_checks.check_telegram_account(transport))
        assert result["status"] == "passed"
        assert result["details"]["bot_username"] == "till_mock_bot"
        assert [event["op"] for event in transport.events] == ["get_me"]
        assert transport.messages == {}  # read-only: no message was sent


class TestCheckTelegramSend:
    def test_send_authorization_is_required_and_gates_the_transport(self):
        transport = telegram.MockTelegramTransport()
        result = run(live_checks.check_telegram_send(transport, 1001, authorize_send=False))
        assert result["status"] == "blocked"
        assert "--authorize-send" in result["reason"]
        assert transport.events == [] and transport.messages == {}

    def test_send_and_edit_one_test_message(self):
        transport = telegram.MockTelegramTransport()
        result = run(live_checks.check_telegram_send(transport, 1001, authorize_send=True))
        assert result["status"] == "passed"
        assert result["details"]["chat_id"] == 1001
        message_id = result["details"]["message_id"]
        assert result["details"]["edited"] is True
        assert [event["op"] for event in transport.events] == ["send", "edit"]
        message = transport.messages[message_id]
        assert message["edits"] == 1
        assert "No order was created" in message["text"]
        assert "check complete" in message["text"]
        assert message["reply_markup"] is None

    def test_send_failure_fails_without_editing(self):
        transport = telegram.MockTelegramTransport()
        transport.fail_next_send()
        result = run(live_checks.check_telegram_send(transport, 1001, authorize_send=True))
        assert result["status"] == "failed"
        assert [event["op"] for event in transport.events] == ["send"]
        assert transport.messages == {}

    def test_send_error_is_redacted_and_credential_free(self):
        class Transport:
            async def send_message(self, chat_id, text, reply_markup=None):
                raise telegram.TelegramError(
                    "POST https://api.telegram.org/bot123456:SECRETKEY/sendMessage failed")

            async def edit_message(self, chat_id, message_id, text, reply_markup=None):
                raise AssertionError("edit must not be called after a failed send")

        result = run(live_checks.check_telegram_send(Transport(), 1001, authorize_send=True))
        assert result["status"] == "failed"
        dumped = json.dumps(result)
        assert "SECRETKEY" not in dumped and "api.telegram.org" not in dumped

    def test_edit_failure_reports_send_succeeded_but_edit_rejected(self):
        transport = telegram.MockTelegramTransport()
        transport.fail_next_edit()
        result = run(live_checks.check_telegram_send(transport, 1001, authorize_send=True))
        assert result["status"] == "failed"
        assert "edit was rejected" in result["reason"]
        assert result["details"]["message_id"] in transport.messages

    def test_non_numeric_chat_id_fails(self):
        for bad in ("1001", None, True, 1.5):
            result = run(live_checks.check_telegram_send(
                telegram.MockTelegramTransport(), bad, authorize_send=True))
            assert result["status"] == "failed", bad
            assert "chat id" in result["reason"]

    def test_missing_edit_capability_is_an_error(self):
        class SendOnly:
            async def send_message(self, chat_id, text, reply_markup=None):
                return {"message_id": 5}

        result = run(live_checks.check_telegram_send(SendOnly(), 1001, authorize_send=True))
        assert result["status"] == "error"

    def test_send_response_without_message_identity_fails(self):
        class Transport:
            async def send_message(self, chat_id, text, reply_markup=None):
                return {"ok": True}

            async def edit_message(self, chat_id, message_id, text, reply_markup=None):
                raise AssertionError("edit must not happen without a message identity")

        result = run(live_checks.check_telegram_send(Transport(), 1001, authorize_send=True))
        assert result["status"] == "failed"
        assert "no message identity" in result["reason"]


# ---------------------------------------------------------------------------
# TON testnet check function (injected clients; read-only by construction)
# ---------------------------------------------------------------------------


class TestCheckTonAccount:
    def test_clean_window_passes_with_head_and_normalization(self):
        chain = watcher.MockChainClient()
        chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        chain.append_payment(RECEIVER, 200000000, None)
        rows = chain.fetch_page(RECEIVER)
        client = FakeTonClient(rows)
        result = live_checks.check_ton_account(client, RECEIVER, observed_at="2026-11-23T08:00:00Z")
        assert result["status"] == "passed"
        head = identity_of(rows[0])
        assert result["details"]["head"] == {"tx_hash": head[0], "tx_lt": head[1]}
        assert result["details"]["normalization"]["accepted"] == 2
        assert result["details"]["rows_examined"] == 2
        assert result["details"]["receiver"] == RECEIVER
        assert result["details"]["findings"] == []
        assert client.calls == [(RECEIVER, 20, None)]

    def test_unsupported_records_fail_with_findings_never_accepted(self):
        chain = watcher.MockChainClient()
        chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        chain.append_payment(
            RECEIVER, 300000000, "TILL-7F3K9Q2M6R8X",
            mutate=lambda tx: tx["description"].__setitem__("compute_ph", {"skipped": True}),
        )
        rows = chain.fetch_page(RECEIVER)
        result = live_checks.check_ton_account(FakeTonClient(rows), RECEIVER)
        assert result["status"] == "failed"
        normalization = result["details"]["normalization"]
        assert normalization["accepted"] == 1 and normalization["unsupported"] == 1
        example = normalization["examples"][0]
        assert example["reason"] == "compute phase skipped or failed"
        assert any("block watcher checkpoint advancement" in f for f in result["details"]["findings"])

    def test_broken_continuity_fails_with_the_watcher_problem(self):
        chain = watcher.MockChainClient()
        for _ in range(3):
            chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        rows = chain.fetch_page(RECEIVER)
        rows[1]["prev_trans_hash"] = rows[0]["hash"]  # break the chain link
        result = live_checks.check_ton_account(FakeTonClient(rows), RECEIVER)
        assert result["status"] == "failed"
        assert any("link mismatch" in f for f in result["details"]["findings"])

    def test_duplicate_identity_fails(self):
        chain = watcher.MockChainClient()
        chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        rows = chain.fetch_page(RECEIVER)
        result = live_checks.check_ton_account(FakeTonClient(rows + [deepcopy(rows[-1])]), RECEIVER)
        assert result["status"] == "failed"
        assert any("duplicate" in f for f in result["details"]["findings"])

    def test_empty_window_passes_with_explicit_provisioning_finding(self):
        result = live_checks.check_ton_account(FakeTonClient([]), RECEIVER)
        assert result["status"] == "passed"
        assert result["details"]["head"] is None
        assert result["details"]["rows_examined"] == 0
        assert any("provisioning" in f for f in result["details"]["findings"])

    def test_access_refusal_is_failed_with_authorization_guidance(self):
        client = FakeTonClient(error=watcher.WatcherAccessRefused(
            "HTTP 401: anonymous testnet access unavailable; "
            "credential use requires separate authorization"))
        result = live_checks.check_ton_account(client, RECEIVER)
        assert result["status"] == "failed"
        assert "separate authorization" in result["reason"]

    def test_transport_failure_is_an_error_without_ready_claim(self):
        client = FakeTonClient(error=watcher.WatcherNetworkError("testnet request failed: TimeoutError"))
        result = live_checks.check_ton_account(client, RECEIVER)
        assert result["status"] == "error"

    def test_unexpected_client_failure_is_a_generic_error(self):
        result = live_checks.check_ton_account(FakeTonClient(error=RuntimeError("boom")), RECEIVER)
        assert result["status"] == "error"
        assert result["reason"] == "testnet request failed"

    def test_invalid_receiver_fails_before_any_fetch(self):
        client = FakeTonClient([])
        result = live_checks.check_ton_account(client, "garbage")
        assert result["status"] == "failed"
        assert "invalid" in result["reason"]
        assert client.calls == []

    def test_limit_is_bounded(self):
        for bad in (0, 21, True, None, "20"):
            result = live_checks.check_ton_account(FakeTonClient([]), RECEIVER, limit=bad)
            assert result["status"] == "failed", bad

    def test_captured_probe_fixture_classifies_accepted_read_only(self):
        fixture = load_probe_fixture("live-generic-comment")
        row = fixture["transaction"]
        account = fixture["account"]
        result = live_checks.check_ton_account(FakeTonClient([deepcopy(row)]), account)
        assert result["status"] == "passed"
        assert result["details"]["normalization"]["accepted"] == 1
        assert result["details"]["head"]["tx_lt"] == identity_of(row)[1]
        assert result["details"]["head"]["tx_hash"] == identity_of(row)[0]

    def test_report_carries_no_secret_material(self):
        chain = watcher.MockChainClient()
        chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        result = live_checks.check_ton_account(FakeTonClient(chain.fetch_page(RECEIVER)), RECEIVER)
        dumped = json.dumps(result)
        for forbidden in ("api_key", "X-API-Key", "token", "secret", "password"):
            assert forbidden not in dumped.lower()


# ---------------------------------------------------------------------------
# Deepgram static configuration check (no STT call by construction)
# ---------------------------------------------------------------------------


class TestCheckDeepgramConfig:
    def test_valid_configuration_is_blocked_not_verified(self):
        result = live_checks.check_deepgram_config()
        assert result["status"] == "blocked"
        assert "paid API" in result["reason"]
        assert result["details"] == {
            "model": "nova-3", "language": "en-US", "endpoint": stt.DEEPGRAM_LISTEN_URL,
        }
        assert "placeholder" not in json.dumps(result).lower()

    def test_invalid_configuration_fails(self):
        assert live_checks.check_deepgram_config(model="bogus")["status"] == "failed"
        assert live_checks.check_deepgram_config(language="@@@")["status"] == "failed"
        assert live_checks.check_deepgram_config(endpoint="http://insecure.example")["status"] == "failed"
        assert live_checks.check_deepgram_config(keepalive_interval_s=30.0)["status"] == "failed"


# ---------------------------------------------------------------------------
# Deepgram finalization review (M4): tighten the from_finalize contract
# ---------------------------------------------------------------------------


class TestDeepgramFinalizationReview:
    def test_ordinary_final_during_flush_does_not_acknowledge(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_finalize=False)
            session = await make_adapter(FakeTransport(connection)).start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await wait_until(lambda: len(recorder.events) >= 1)
            finish_task = asyncio.ensure_future(session.finish())
            await asyncio.sleep(0.01)
            # A normal final message arrives, but it is not a from_finalize ack.
            connection.push(results_message("late tail", final=True))
            try:
                await finish_task
                outcome = "returned"
            except VoiceError:
                outcome = "failed-closed"
            await session.close()
            return outcome, session, recorder

        outcome, session, recorder = run(scenario())
        assert outcome == "failed-closed"
        assert session._failure == "unconfirmed-flush"
        # The ordinary final transcript was delivered, but it did not ack.
        assert any(event.text == "late tail" and event.final for event in recorder.events)

    def test_from_finalize_on_a_non_final_message_does_not_acknowledge(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_finalize=False)
            session = await make_adapter(FakeTransport(connection)).start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await wait_until(lambda: len(recorder.events) >= 1)
            finish_task = asyncio.ensure_future(session.finish())
            await asyncio.sleep(0.01)
            connection.push(results_message("interim after finalize", final=False, from_finalize=True))
            try:
                await finish_task
                outcome = "returned"
            except VoiceError:
                outcome = "failed-closed"
            await session.close()
            return outcome, session

        outcome, session = run(scenario())
        assert outcome == "failed-closed"
        assert session._failure == "unconfirmed-flush"

    def test_second_finish_after_a_successful_finish_is_refused(self):
        async def scenario():
            recorder = Recorder()
            session = await make_adapter(FakeTransport()).start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)
            await session.finish()
            with pytest.raises(VoiceError):
                await session.finish()
            await session.close()

        run(scenario())

    def test_finalize_send_failure_fails_closed_and_close_still_works(self):
        async def scenario():
            recorder = Recorder()
            connection = FakeServerConnection(auto_interim=False, fail_sends_after=1)
            session = await make_adapter(FakeTransport(connection)).start(AudioFormat(), recorder)
            await session.feed(b"\x00\x01" * 1600)  # send #1 succeeds
            with pytest.raises(VoiceError) as excinfo:
                await session.finish()               # send #2 (Finalize) fails
            await session.close()
            return excinfo.value, session

        exc, session = run(scenario())
        assert str(exc) == "speech connection is not available"
        assert "API_KEY_LEAK" not in str(exc) and "API_KEY_LEAK" not in str(exc.args)
        assert session.metrics["close_ms"] >= 0


# ---------------------------------------------------------------------------
# Telegram transport get_me (read-only account diagnostic)
# ---------------------------------------------------------------------------


class TestTelegramTransportGetMe:
    def patched_urlopen(self):
        return patch("app.telegram._telegram_urlopen")

    def test_http_get_me_hits_documented_api_and_returns_identity(self):
        transport = telegram.TelegramHTTPTransport(TOKEN)
        capture = {}

        def fake_urlopen(request, timeout=None):
            capture["url"] = request.full_url
            capture["timeout"] = timeout
            capture["data"] = json.loads(request.data)
            return FakeHTTPResponse(json.dumps(
                {"ok": True, "result": {"id": 4242, "is_bot": True, "username": "till_ops_bot"}}
            ).encode())

        with self.patched_urlopen() as urlopen:
            urlopen.side_effect = fake_urlopen
            result = run(transport.get_me())
        assert capture["url"] == f"https://api.telegram.org/bot{TOKEN}/getMe"
        assert capture["data"] == {}
        assert capture["timeout"] == 10.0
        assert result["id"] == 4242

    def test_http_get_me_failures_never_expose_the_token(self):
        import urllib.error
        transport = telegram.TelegramHTTPTransport(TOKEN)
        for raiser in (
            lambda request, timeout: (_ for _ in ()).throw(
                urllib.error.HTTPError(request.full_url, 401, "Unauthorized", {}, None)),
            lambda request, timeout: (_ for _ in ()).throw(OSError("socket error")),
        ):
            with self.patched_urlopen() as urlopen:
                urlopen.side_effect = raiser
                with pytest.raises(telegram.TelegramError) as excinfo:
                    run(transport.get_me())
            assert TOKEN not in str(excinfo.value)
            assert TOKEN not in str(excinfo.value.args)
            assert excinfo.value.__cause__ is None

    def test_http_get_me_rejects_malformed_results(self):
        transport = telegram.TelegramHTTPTransport(TOKEN)
        for body in (b'{"ok": true}', b'{"ok": false, "description": "x"}', b"not json"):
            with self.patched_urlopen() as urlopen:
                urlopen.return_value = FakeHTTPResponse(body)
                with pytest.raises(telegram.TelegramError):
                    run(transport.get_me())

    def test_mock_get_me_is_read_only(self):
        transport = telegram.MockTelegramTransport()
        identity = run(transport.get_me())
        assert identity["is_bot"] is True and identity["mock"] is True
        assert transport.messages == {}
        assert [event["op"] for event in transport.events] == ["get_me"]


# ---------------------------------------------------------------------------
# Watcher window inspection (read-only diagnostics)
# ---------------------------------------------------------------------------


class TestInspectHistoryWindow:
    def test_clean_window_has_no_problems(self):
        chain = watcher.MockChainClient()
        for _ in range(3):
            chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        assert watcher.inspect_history_window(chain.fetch_page(RECEIVER), RECEIVER) == []

    def test_row_identity_matches_the_verified_mapping(self):
        chain = watcher.MockChainClient()
        chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        row = chain.fetch_page(RECEIVER)[0]
        assert watcher.row_identity(row) == identity_of(row)
        with pytest.raises(ValueError):
            watcher.row_identity({"hash": "not-base64!", "lt": "1"})

    def test_broken_link_duplicate_and_foreign_rows_are_reported(self):
        chain = watcher.MockChainClient()
        for _ in range(3):
            chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        rows = chain.fetch_page(RECEIVER)
        broken = deepcopy(rows)
        broken[1]["prev_trans_hash"] = broken[0]["hash"]
        assert any("link mismatch" in p for p in watcher.inspect_history_window(broken, RECEIVER))
        duplicated = rows + [deepcopy(rows[-1])]
        assert any("duplicate" in p for p in watcher.inspect_history_window(duplicated, RECEIVER))
        foreign = deepcopy(rows)
        foreign[1]["account"] = "0:" + "2" * 64
        assert any("different account" in p for p in watcher.inspect_history_window(foreign, RECEIVER))
        malformed = [{"account": RECEIVER}]
        assert any("malformed" in p for p in watcher.inspect_history_window(malformed, RECEIVER))

    def test_non_list_window_and_invalid_address_are_reported(self):
        assert watcher.inspect_history_window("nope", RECEIVER) == ["history window is not a list"]
        assert watcher.inspect_history_window([], "garbage") == ["receiver address is invalid"]

    def test_window_accepted_by_the_watcher_reports_clean(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        chain = watcher.MockChainClient()
        for _ in range(3):
            chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")
        poller = watcher.Watcher(engine, chain)
        assert poller.poll_once()["status"] == "healthy"
        assert watcher.inspect_history_window(chain.fetch_page(RECEIVER), RECEIVER) == []

    def test_window_rejected_by_the_watcher_reports_the_problem(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        chain = watcher.MockChainClient()
        for _ in range(3):
            chain.append_payment(RECEIVER, 500000000, "TILL-7F3K9Q2M6R8X")

        class BreakingClient:
            def __init__(self, inner):
                self.inner = inner
                self.served = None

            def fetch_page(self, account, limit=20, end_lt=None):
                rows = self.inner.fetch_page(account, limit, end_lt)
                rows[1]["prev_trans_hash"] = rows[0]["hash"]
                self.served = rows
                return rows

        breaking = BreakingClient(chain)
        poller = watcher.Watcher(engine, breaking)
        assert poller.poll_once()["status"] == "error"
        assert any("link mismatch" in p for p in watcher.inspect_history_window(breaking.served, RECEIVER))


# ---------------------------------------------------------------------------
# Watcher restart with the REAL durable engine (testnet normalization/restart)
# ---------------------------------------------------------------------------


class RealEngineCase:
    def setup_method(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="till-m4-restart-"))
        self.path = self.tmp / "till.db"
        self.clock = ManualClock(START)
        self.engine = self.make_engine()
        self.engine.provision_seller("Sam's Coffee", WALLET)
        self.engine.upsert_customer(1, 1001, 1001, "alex")

    def teardown_method(self):
        try:
            self.engine.close()
        finally:
            shutil.rmtree(self.tmp, ignore_errors=True)

    def make_engine(self, **kwargs) -> OrderEngine:
        kwargs.setdefault("clock", self.clock)
        return OrderEngine(self.path, **kwargs)


class TestWatcherRestartRealEngine(RealEngineCase):
    def test_restart_continues_from_the_stored_checkpoint(self):
        self.engine.initialize_checkpoint(1, EMPTY)
        chain = watcher.MockChainClient()
        for _ in range(3):
            chain.append_payment(WALLET, HALF, "TILL-7F3K9Q2M6R8X")
        first = watcher.Watcher(self.engine, chain)
        summary = first.poll_once()
        assert summary["status"] == "healthy" and summary["applied"] == 3
        head = identity_of(chain.history(WALLET)[-1])
        assert self.engine.get_checkpoint(1) == Checkpoint(tx_hash=head[0], tx_lt=head[1])
        assert len(self.engine.list_payments(1)) == 3

        # Restart: close and reopen the same durable database.
        self.engine.close()
        reopened = self.make_engine()
        assert reopened.get_checkpoint(1) == Checkpoint(tx_hash=head[0], tx_lt=head[1])

        for _ in range(2):
            chain.append_payment(WALLET, 200000000, None)
        second = watcher.Watcher(reopened, chain)
        summary2 = second.poll_once()
        assert summary2["status"] == "healthy"
        assert summary2["new_rows"] == 2 and summary2["applied"] == 2
        recorded = reopened.list_payments(1)
        assert len(recorded) == 5  # the pre-restart batch was never re-recorded
        assert len({row["tx_hash"] for row in recorded}) == 5
        new_head = identity_of(chain.history(WALLET)[-1])
        assert reopened.get_checkpoint(1) == Checkpoint(tx_hash=new_head[0], tx_lt=new_head[1])
        reopened.close()

    def test_missing_checkpoint_is_an_error_and_never_auto_provisions(self):
        chain = watcher.MockChainClient()
        chain.append_payment(WALLET, HALF, "TILL-7F3K9Q2M6R8X")
        poller = watcher.Watcher(self.engine, chain)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "checkpoint" in poller.last_error and "provisioned" in poller.last_error
        assert self.engine.get_checkpoint(1) is None
        assert self.engine.list_payments(1) == []

        # Explicit provisioning of the boundary unblocks the same history.
        self.engine.initialize_checkpoint(1, EMPTY)
        recovered = watcher.Watcher(self.engine, chain)
        summary2 = recovered.poll_once()
        assert summary2["status"] == "healthy" and summary2["applied"] == 1
        head = identity_of(chain.history(WALLET)[-1])
        assert self.engine.get_checkpoint(1) == Checkpoint(tx_hash=head[0], tx_lt=head[1])

    def test_unsupported_record_blocks_and_keeps_blocking_across_restart(self):
        self.engine.initialize_checkpoint(1, EMPTY)
        chain = watcher.MockChainClient()
        chain.append_payment(WALLET, HALF, "TILL-7F3K9Q2M6R8X")
        chain.append_payment(
            WALLET, HALF, "TILL-7F3K9Q2M6R8X",
            mutate=lambda tx: tx["description"].__setitem__("aborted", True),
        )
        poller = watcher.Watcher(self.engine, chain)
        assert poller.poll_once()["status"] == "error"
        assert "unsupported" in poller.last_error
        assert poller.poll_once()["status"] == "error"  # repeated polls stay blocked
        assert self.engine.get_checkpoint(1) == EMPTY
        assert self.engine.list_payments(1) == []  # nothing recorded, nothing accepted

        # Restart with the same durable state: still blocked, still untouched.
        self.engine.close()
        reopened = self.make_engine()
        again = watcher.Watcher(reopened, chain)
        assert again.poll_once()["status"] == "error"
        assert "unsupported" in again.last_error
        assert reopened.get_checkpoint(1) == EMPTY
        assert reopened.list_payments(1) == []
        reopened.close()
