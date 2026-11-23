"""Adapter tests: Toncenter client (all HTTP mocked), mock chain and watcher recovery.

Network evidence distinction: no test here touches the real Toncenter endpoint,
Telegram or any wallet. The ToncenterClient tests mock ``http.client`` and
assert the fixed-testnet/redirect/credential-discovery contract; the watcher
tests run fully offline against MockChainClient plus a fake EnginePort.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import json
from unittest.mock import patch

import pytest

from app import payments, watcher
from app.contracts import Checkpoint, DomainError
from test_adapters_support import FakeEngine, FULL_CODE, RECEIVER, identity_of

EMPTY = Checkpoint(tx_hash=None, tx_lt=None)


class FakeResponse:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    def read(self, amount=-1):
        return self._body

    def getheader(self, name, default=None):
        return default


class CountingClient:
    """Wraps a chain client and records every fetch_page call."""

    def __init__(self, inner):
        self.inner = inner
        self.calls = []

    def fetch_page(self, account, limit=20, end_lt=None):
        self.calls.append((account, limit, end_lt))
        return self.inner.fetch_page(account, limit, end_lt)


class TestToncenterClient:
    def make_client(self, **kwargs):
        return watcher.ToncenterClient(**kwargs)

    def patched_connection(self):
        return patch("app.watcher.http.client.HTTPSConnection")

    def test_request_targets_only_the_fixed_testnet_endpoint(self):
        client = self.make_client()
        with self.patched_connection() as https:
            https.return_value.getresponse.return_value = FakeResponse(
                200, json.dumps({"transactions": []}).encode()
            )
            client.fetch_page(RECEIVER, 5, "123")
            https.assert_called_once_with("testnet.toncenter.com", timeout=10.0)
            method, path = https.return_value.request.call_args[0]
            assert method == "GET"
            assert path.startswith("/api/v3/transactions?")
            assert "account=" + RECEIVER.replace(":", "%3A") in path
            assert "limit=5" in path and "sort=desc" in path and "end_lt=123" in path
            assert https.return_value.request.call_args.kwargs["headers"] == {}

    def test_no_credential_discovery_from_environment(self, monkeypatch):
        monkeypatch.setenv("TONCENTER_API_KEY", "env-secret-value")
        client = self.make_client()
        with self.patched_connection() as https:
            https.return_value.getresponse.return_value = FakeResponse(
                200, json.dumps({"transactions": []}).encode()
            )
            client.fetch_page(RECEIVER, 1)
            headers = https.return_value.request.call_args.kwargs["headers"]
            assert headers == {}
            assert "env-secret-value" not in str(https.return_value.request.call_args)

    def test_injected_api_key_travels_in_a_header_only(self):
        client = self.make_client(api_key="injected-secret")
        with self.patched_connection() as https:
            https.return_value.getresponse.return_value = FakeResponse(
                200, json.dumps({"transactions": []}).encode()
            )
            client.fetch_page(RECEIVER, 1)
            headers = https.return_value.request.call_args.kwargs["headers"]
            assert headers == {"X-API-Key": "injected-secret"}
            assert "testnet.toncenter.com" in str(https.call_args)

    def test_redirects_are_refused_before_following(self):
        client = self.make_client()
        for status in (301, 302, 307, 308):
            with self.patched_connection() as https:
                response = https.return_value.getresponse.return_value
                response.status = status
                with pytest.raises(watcher.WatcherNetworkError, match="redirect"):
                    client.fetch_page(RECEIVER, 1)
                https.return_value.request.assert_called_once()
                response.read.assert_not_called()

    def test_auth_and_server_errors_are_safe_and_credential_free(self):
        client = self.make_client(api_key="injected-secret")
        for status in (401, 403, 500, 503):
            with self.patched_connection() as https:
                https.return_value.getresponse.return_value = FakeResponse(status, b"{}")
                with pytest.raises(watcher.WatcherNetworkError) as excinfo:
                    client.fetch_page(RECEIVER, 1)
                assert "injected-secret" not in str(excinfo.value)
                assert "injected-secret" not in str(excinfo.value.args)

    def test_response_size_bound(self):
        client = self.make_client(max_response_bytes=8)
        with self.patched_connection() as https:
            https.return_value.getresponse.return_value = FakeResponse(200, b"0123456789")
            with pytest.raises(watcher.WatcherNetworkError, match="size bound"):
                client.fetch_page(RECEIVER, 1)

    def test_malformed_payloads(self):
        client = self.make_client()
        for body in (b"not json", b'{"transactions": "x"}', b"{}", b'{"other": []}'):
            with self.patched_connection() as https:
                https.return_value.getresponse.return_value = FakeResponse(200, body)
                with pytest.raises(watcher.WatcherNetworkError):
                    client.fetch_page(RECEIVER, 1)

    def test_valid_page_is_returned(self):
        client = self.make_client()
        with self.patched_connection() as https:
            https.return_value.getresponse.return_value = FakeResponse(
                200, json.dumps({"transactions": [{"account": RECEIVER}]}).encode()
            )
            assert client.fetch_page(RECEIVER, 2) == [{"account": RECEIVER}]

    def test_limit_and_end_lt_validation(self):
        client = self.make_client()
        for limit in (0, 21, True, 2.5, "20", None):
            with pytest.raises(watcher.WatcherNetworkError):
                client.fetch_page(RECEIVER, limit)
        for end_lt in ("-1", True, 1.5, "abc"):
            with pytest.raises(watcher.WatcherNetworkError):
                client.fetch_page(RECEIVER, 1, end_lt)

    def test_friendly_account_is_canonicalized_in_requests(self):
        probe_friendly = "0QD36XRy1ISfSB8zmlSQKBsa5bmeixAWwD6vUUhOXXur8ZLd"
        client = self.make_client()
        with self.patched_connection() as https:
            https.return_value.getresponse.return_value = FakeResponse(
                200, json.dumps({"transactions": []}).encode()
            )
            client.fetch_page(probe_friendly, 1)
            path = https.return_value.request.call_args[0][1]
            assert "account=0%3Af7e97472d4849f481f339a5490281b1ae5b99e8b1016c03eaf51484e5d7babf1" in path


class TestMockChainClient:
    def test_starts_empty(self):
        client = watcher.MockChainClient()
        assert client.fetch_page(RECEIVER) == []
        assert client.history(RECEIVER) == []

    def test_first_record_carries_verified_zero_predecessor(self):
        client = watcher.MockChainClient()
        first = client.append_payment(RECEIVER, 500000000, FULL_CODE)
        assert first["prev_trans_lt"] == "0"
        assert first["prev_trans_hash"] == "A" * 43 + "="
        assert first["mock"] is True
        assert "simulation" in first["mock_provenance"]

    def test_records_chain_to_previous_head(self):
        client = watcher.MockChainClient()
        first = client.append_payment(RECEIVER, 500000000, FULL_CODE)
        second = client.append_payment(RECEIVER, 200000000, None)
        assert int(second["lt"]) > int(first["lt"])
        assert (second["prev_trans_hash"], second["prev_trans_lt"]) == (first["hash"], first["lt"])

    def test_fetch_page_pagination_is_descending_and_inclusive(self):
        client = watcher.MockChainClient()
        for index in range(5):
            client.append_payment(RECEIVER, 500000000 + index, FULL_CODE, chain_time=1700000000 + index)
        rows = client.history(RECEIVER)
        newest_lt = rows[-1]["lt"]
        page = client.fetch_page(RECEIVER, 2)
        assert [row["lt"] for row in page] == [newest_lt, rows[-2]["lt"]]
        bounded = client.fetch_page(RECEIVER, 20, end_lt=rows[-2]["lt"])
        # end_lt is inclusive: the bound row itself plus everything older, desc.
        assert [row["lt"] for row in bounded] == [row["lt"] for row in rows[:-1][::-1]]

    def test_fabricated_records_support_the_normalizer(self):
        client = watcher.MockChainClient()
        client.append_payment(RECEIVER, 500000000, FULL_CODE, chain_time=1700000000)
        row = client.fetch_page(RECEIVER)[0]
        result = payments.normalize_transaction(row, RECEIVER, "2026-11-23T08:00:00Z")
        assert result.disposition == "accepted"
        assert result.payment.amount_nano == 500000000
        assert result.payment.comment == FULL_CODE
        assert result.payment.tx_lt == row["lt"]

    def test_append_payment_validation(self):
        client = watcher.MockChainClient()
        for bad_amount in (True, 0, -1, 1.5, "500", None):
            with pytest.raises(ValueError):
                client.append_payment(RECEIVER, bad_amount, FULL_CODE)
        for bad_comment in (123, ["x"]):
            with pytest.raises(ValueError):
                client.append_payment(RECEIVER, 500000000, bad_comment)
        with pytest.raises(ValueError):
            client.append_payment(RECEIVER, 500000000, FULL_CODE, chain_time="now")
        with pytest.raises(DomainError):
            client.append_payment("garbage", 500000000, FULL_CODE)

    def test_mutate_hook_fabricates_unsupported_records(self):
        client = watcher.MockChainClient()
        client.append_payment(RECEIVER, 500000000, FULL_CODE)
        client.append_payment(
            RECEIVER, 500000000, FULL_CODE,
            mutate=lambda tx: tx["description"].__setitem__("aborted", True),
        )
        result = payments.normalize_transaction(client.fetch_page(RECEIVER)[0], RECEIVER)
        assert result.disposition == "unsupported"

    def test_unknown_account_has_no_history(self):
        client = watcher.MockChainClient()
        client.append_payment(RECEIVER, 500000000, FULL_CODE)
        assert client.fetch_page("0:" + "2" * 64) == []


def fixed_clock(steps=(0,)):
    """A clock returning successive fixed UTC datetimes for determinism."""
    moments = iter(
        datetime(2026, 11, 23, 8, 0, second_offset, tzinfo=timezone.utc)
        for second_offset in steps
    )
    return lambda: next(moments, datetime(2026, 11, 23, 8, 0, 59, tzinfo=timezone.utc))


class WatcherTestCaseBase:
    def make_watcher(self, engine, client, **kwargs):
        kwargs.setdefault("clock", fixed_clock(range(60)))
        return watcher.Watcher(engine, client, **kwargs)

    def append(self, client, count, amount=500000000, comment=FULL_CODE):
        for index in range(count):
            client.append_payment(RECEIVER, amount, comment, chain_time=1700000000 + index)

    def head(self, client):
        history = client.history(RECEIVER)
        return identity_of(history[-1]) if history else None


class TestWatcherProvisioning(WatcherTestCaseBase):
    def test_constructor_validation(self):
        engine = FakeEngine()
        client = watcher.MockChainClient()
        for kwargs in ({"page_size": 0}, {"page_size": 21}, {"page_size": True},
                       {"max_pages": 0}, {"max_pages": True}):
            with pytest.raises(ValueError):
                watcher.Watcher(engine, client, **kwargs)

    def test_missing_checkpoint_is_an_error_never_a_head_reset(self):
        engine = FakeEngine()  # no checkpoint provisioned
        client = watcher.MockChainClient()
        self.append(client, 3)
        counting = CountingClient(client)
        poller = self.make_watcher(engine, counting)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "checkpoint" in poller.last_error
        assert "provisioned" in poller.last_error
        # No fetch, no batch, no silent checkpoint creation.
        assert counting.calls == []
        assert engine.process_calls == []
        assert engine.get_checkpoint(1) is None
        assert poller.status == "error"
        assert poller.last_checked_at == "2026-11-23T08:00:00Z"

    def test_non_testnet_seller_is_refused(self):
        engine = FakeEngine(seller={"id": 1, "display_name": "X",
                                    "wallet_address": RECEIVER, "network": "mainnet"})
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        counting = CountingClient(client)
        poller = self.make_watcher(engine, counting)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "testnet" in poller.last_error
        assert counting.calls == []
        assert engine.process_calls == []

    def test_unknown_seller_surfaces_engine_domain_error(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(2, EMPTY)
        client = watcher.MockChainClient()
        poller = self.make_watcher(engine, client, seller_id=2)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "engine" in poller.last_error or "seller" in poller.last_error
        assert poller.status == "error"


class TestWatcherEmptyHistory(WatcherTestCaseBase):
    def test_explicit_empty_checkpoint_and_empty_account_is_a_healthy_noop(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        poller = self.make_watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "healthy"
        assert summary["checkpoint"] is None
        assert engine.process_calls == []
        assert engine.get_checkpoint(1) == EMPTY
        assert poller.status == "healthy"
        assert poller.last_error is None
        assert poller.last_checked_at is not None

    def test_empty_history_poll_is_idempotent(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        poller = self.make_watcher(engine, client)
        poller.poll_once()
        poller.poll_once()
        assert engine.process_calls == []
        assert engine.get_checkpoint(1) == EMPTY

    def test_first_data_after_empty_checkpoint_walks_to_verified_zero_predecessor(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 3)
        poller = self.make_watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "healthy"
        assert summary["pages"] == 1
        assert len(engine.process_calls) == 1
        batch = engine.process_calls[0]
        assert batch["checkpoint"] == Checkpoint(tx_hash=self.head(client)[0], tx_lt=self.head(client)[1])
        oldest = client.history(RECEIVER)[0]
        assert batch["payments"][0].tx_lt == oldest["lt"]
        assert [payment.tx_lt for payment in batch["payments"]] == sorted(
            payment.tx_lt for payment in batch["payments"]
        )
        assert all(payment.observed_at == "2026-11-23T08:00:00Z" for payment in batch["payments"])

    def test_head_page_empty_with_non_null_checkpoint_is_history_loss(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, Checkpoint(tx_hash="ab" * 32, tx_lt="100"))
        client = watcher.MockChainClient()
        poller = self.make_watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "unavailable" in poller.last_error
        assert engine.process_calls == []


class TestWatcherRecovery(WatcherTestCaseBase):
    def test_recovery_across_more_than_twenty_rows_single_batch(self):
        engine = FakeEngine()
        client = watcher.MockChainClient()
        self.append(client, 45)
        oldest = identity_of(client.history(RECEIVER)[0])
        engine.initialize_checkpoint(1, Checkpoint(tx_hash=oldest[0], tx_lt=oldest[1]))
        counting = CountingClient(client)
        poller = self.make_watcher(engine, counting, page_size=20)
        summary = poller.poll_once()
        assert summary["status"] == "healthy"
        # Complete walk to the stored checkpoint across three pages.
        assert summary["pages"] == 3
        assert len(counting.calls) == 3
        assert [call[1] for call in counting.calls] == [20, 20, 20]
        assert counting.calls[1][2] == client.history(RECEIVER)[24]["lt"]
        # One atomic oldest-first call advancing to the captured head.
        assert len(engine.process_calls) == 1
        batch = engine.process_calls[0]
        assert len(batch["payments"]) == 44
        lts = [payment.tx_lt for payment in batch["payments"]]
        assert lts == sorted(lts)
        assert lts[0] == client.history(RECEIVER)[1]["lt"]
        assert engine.get_checkpoint(1) == Checkpoint(
            tx_hash=self.head(client)[0], tx_lt=self.head(client)[1]
        )

    def test_captured_head_is_fixed_while_chain_grows_during_pagination(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 25)
        captured_head = self.head(client)

        class GrowingClient(CountingClient):
            def fetch_page(self, account, limit=20, end_lt=None):
                rows = super().fetch_page(account, limit, end_lt)
                if len(self.calls) == 1:
                    # A new transaction lands right after the head page was captured.
                    self.extra = self.inner.append_payment(
                        RECEIVER, 700000000, "TILL-7F3K9Q2M6R8X", chain_time=1790000000
                    )
                return rows

        growing = GrowingClient(client)
        poller = self.make_watcher(engine, growing, page_size=20)
        summary = poller.poll_once()
        assert summary["status"] == "healthy"
        # The checkpoint advances to the captured head, never to the newer row.
        assert engine.get_checkpoint(1) == Checkpoint(
            tx_hash=captured_head[0], tx_lt=captured_head[1]
        )
        assert len(engine.process_calls) == 1
        assert len(engine.process_calls[0]["payments"]) == 25
        assert all(payment.amount_nano == 500000000 for payment in engine.process_calls[0]["payments"])
        # A later poll picks up the transaction that arrived mid-walk.
        poller2 = self.make_watcher(engine, CountingClient(client), page_size=20)
        summary2 = poller2.poll_once()
        assert summary2["status"] == "healthy"
        assert len(engine.process_calls) == 2
        assert len(engine.process_calls[1]["payments"]) == 1
        assert engine.process_calls[1]["payments"][0].amount_nano == 700000000
        assert engine.get_checkpoint(1) == Checkpoint(
            tx_hash=self.head(client)[0], tx_lt=self.head(client)[1]
        )

    def test_restart_continues_from_stored_checkpoint(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 3)
        first = self.make_watcher(engine, client)
        assert first.poll_once()["status"] == "healthy"
        stored = engine.get_checkpoint(1)
        assert stored is not None and stored.tx_hash == self.head(client)[0]

        self.append(client, 2, amount=200000000)
        # A fresh watcher instance (restart) continues from the stored boundary.
        second = self.make_watcher(engine, CountingClient(client))
        summary = second.poll_once()
        assert summary["status"] == "healthy"
        assert len(engine.process_calls) == 2
        new_payments = engine.process_calls[1]["payments"]
        assert [payment.amount_nano for payment in new_payments] == [200000000, 200000000]
        assert engine.get_checkpoint(1) == Checkpoint(
            tx_hash=self.head(client)[0], tx_lt=self.head(client)[1]
        )

    def test_noop_poll_when_checkpoint_is_head(self):
        engine = FakeEngine()
        client = watcher.MockChainClient()
        self.append(client, 3)
        head = self.head(client)
        engine.initialize_checkpoint(1, Checkpoint(tx_hash=head[0], tx_lt=head[1]))
        poller = self.make_watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "healthy"
        assert summary["applied"] == 0
        assert summary["new_rows"] == 0
        # A no-op still applies atomically (one call, same checkpoint), but no ledger change.
        assert len(engine.process_calls) == 1
        assert engine.process_calls[0]["payments"] == []
        assert engine.process_calls[0]["checkpoint"] == Checkpoint(tx_hash=head[0], tx_lt=head[1])
        assert engine.recorded_payments == []
        assert engine.get_checkpoint(1) == Checkpoint(tx_hash=head[0], tx_lt=head[1])

    def test_checkpoint_conflicting_with_history_is_an_error(self):
        engine = FakeEngine()
        client = watcher.MockChainClient()
        self.append(client, 2)
        head = self.head(client)
        engine.initialize_checkpoint(1, Checkpoint(tx_hash="cd" * 32, tx_lt=head[1]))
        poller = self.make_watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "conflicts" in poller.last_error
        assert engine.process_calls == []

    def test_checkpoint_missing_from_history_is_an_error(self):
        engine = FakeEngine()
        client = watcher.MockChainClient()
        self.append(client, 2)
        engine.initialize_checkpoint(1, Checkpoint(tx_hash="ef" * 32, tx_lt="999999999999"))
        poller = self.make_watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "beginning" in poller.last_error
        assert engine.process_calls == []
        assert engine.get_checkpoint(1) == Checkpoint(tx_hash="ef" * 32, tx_lt="999999999999")

    def test_page_bound_exhaustion_leaves_everything_untouched(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 10)
        counting = CountingClient(client)
        poller = self.make_watcher(engine, counting, page_size=2, max_pages=2)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "bound exhausted" in poller.last_error
        assert len(counting.calls) == 2
        assert engine.process_calls == []
        assert engine.get_checkpoint(1) == EMPTY


class TestWatcherFailClosed(WatcherTestCaseBase):
    def tamper(self, client, page_index, transform):
        class TamperingClient(CountingClient):
            def fetch_page(self, account, limit=20, end_lt=None):
                rows = super().fetch_page(account, limit, end_lt)
                if len(self.calls) == page_index + 1:
                    rows = transform(deepcopy(rows))
                return rows

        return TamperingClient(client)

    def test_empty_predecessor_page_is_a_history_gap(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 25)
        poller = self.make_watcher(
            engine, self.tamper(client, 1, lambda rows: []), page_size=20
        )
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "gap" in poller.last_error
        assert engine.process_calls == []
        assert engine.get_checkpoint(1) == EMPTY

    def test_wrong_first_row_on_next_page_is_a_history_gap(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 25)

        def drop_first(rows):
            return rows[1:]

        poller = self.make_watcher(
            engine, self.tamper(client, 1, drop_first), page_size=20
        )
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "gap" in poller.last_error
        assert engine.process_calls == []

    def test_broken_link_inside_a_page_is_detected(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 3)

        def break_link(rows):
            # Point the middle row's predecessor at the row above it instead.
            rows[1]["prev_trans_hash"] = rows[0]["hash"]
            return rows

        poller = self.make_watcher(engine, self.tamper(client, 0, break_link))
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "link mismatch" in poller.last_error
        assert engine.process_calls == []

    def test_account_mismatch_inside_history_is_detected(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 3)

        def swap_account(rows):
            rows[1]["account"] = "0:" + "2" * 64
            return rows

        poller = self.make_watcher(engine, self.tamper(client, 0, swap_account))
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "account" in poller.last_error
        assert engine.process_calls == []

    def test_duplicate_identity_in_window_is_detected(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 3)

        def duplicate(rows):
            return rows + [deepcopy(rows[-1])]

        poller = self.make_watcher(engine, self.tamper(client, 0, duplicate))
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "duplicate" in poller.last_error
        assert engine.process_calls == []

    def test_unsupported_record_blocks_checkpoint(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 1)
        client.append_payment(
            RECEIVER, 300000000, FULL_CODE,
            mutate=lambda tx: tx["description"].__setitem__("compute_ph", {"skipped": True}),
        )
        self.append(client, 1)
        poller = self.make_watcher(engine, client)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "unsupported" in poller.last_error
        assert engine.process_calls == []
        assert engine.recorded_payments == []
        assert engine.get_checkpoint(1) == EMPTY

    def test_unapproved_zero_and_null_value_records_block_the_checkpoint(self):
        """M6B contract change (docs/34 §8, docs/35): the former null/zero "known safe
        skip" no longer advances a production watcher. The production non-credit
        allowlist is empty, so both records block the whole batch, nothing is applied
        and the checkpoint is preserved; a synthetic test registry can verify only the
        explicit-zero internal record and the null-value external record still blocks."""
        from app import history
        from history_support import synthetic_registry

        def build():
            client = watcher.MockChainClient()
            self.append(client, 1)
            client.append_payment(
                RECEIVER, 1, None,
                mutate=lambda tx: tx["in_msg"].update(source=None, value=None),
            )
            client.append_payment(
                RECEIVER, 1, None,
                mutate=lambda tx: tx["in_msg"].update(value="0") or tx["description"].update(
                    credit_ph={"credit": "0"}
                ),
            )
            self.append(client, 1, amount=200000000)
            return client

        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        poller = self.make_watcher(engine, build())
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "unsupported transaction" in poller.last_error
        assert "non_credit_profile_not_approved" in poller.last_error
        assert isinstance(poller.last_failure, history.HistoryBlocked)
        assert engine.process_calls == [] and engine.direct_process_calls == []
        assert engine.recorded_payments == []
        assert engine.get_checkpoint(1) == EMPTY

        synthetic = FakeEngine()
        synthetic.registry = synthetic_registry()
        synthetic.initialize_checkpoint(1, EMPTY)
        assert self.make_watcher(synthetic, build()).poll_once()["status"] == "error"  # null external
        assert synthetic.process_calls == [] and synthetic.get_checkpoint(1) == EMPTY

        client = watcher.MockChainClient()
        self.append(client, 1)
        client.append_payment(RECEIVER, 1, None, mutate=lambda tx: tx["in_msg"].update(value="0")
                              or tx["description"].update(credit_ph={"credit": "0"}))
        self.append(client, 1, amount=200000000)
        verified = FakeEngine()
        verified.registry = synthetic_registry()
        verified.initialize_checkpoint(1, EMPTY)
        summary = self.make_watcher(verified, client).poll_once()
        assert summary["status"] == "healthy"
        assert summary["applied"] == 2 and summary["non_credit"] == 1
        batch = verified.process_calls[0]["payments"]
        assert [payment.amount_nano for payment in batch] == [500000000, 200000000]
        assert verified.get_checkpoint(1) == Checkpoint(
            tx_hash=self.head(client)[0], tx_lt=self.head(client)[1]
        )

    def test_client_failure_leaves_state_untouched(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 2)

        class ExplodingClient:
            def fetch_page(self, account, limit=20, end_lt=None):
                raise RuntimeError("socket exploded")

        poller = self.make_watcher(engine, ExplodingClient())
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "chain client failure" in poller.last_error
        assert engine.process_calls == []
        assert engine.get_checkpoint(1) == EMPTY

    def test_engine_rejection_leaves_state_untouched(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        self.append(client, 1)

        class RejectingEngine(FakeEngine):
            def commit_verified_history_batch(self, window):
                raise DomainError("batch member failed validation")

        rejecting = RejectingEngine()
        rejecting.initialize_checkpoint(1, EMPTY)
        poller = self.make_watcher(rejecting, client)
        summary = poller.poll_once()
        assert summary["status"] == "error"
        assert "engine rejected" in poller.last_error
        assert rejecting.get_checkpoint(1) == EMPTY

    def test_status_lifecycle_and_last_error(self):
        engine = FakeEngine()
        engine.initialize_checkpoint(1, EMPTY)
        client = watcher.MockChainClient()
        poller = self.make_watcher(engine, client)
        assert poller.status == "catching_up"
        assert poller.last_checked_at is None

        class ExplodingClient:
            def fetch_page(self, account, limit=20, end_lt=None):
                raise RuntimeError("boom")

        broken = self.make_watcher(engine, ExplodingClient())
        broken.poll_once()
        assert broken.status == "error"
        assert broken.last_error
        recovered = self.make_watcher(engine, client)
        assert recovered.poll_once()["status"] == "healthy"
        assert recovered.status == "healthy"
        assert recovered.last_error is None
