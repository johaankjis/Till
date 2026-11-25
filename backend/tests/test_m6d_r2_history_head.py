"""M6D-R2 (docs/42): account-head verification, anchored forward scan, chain-time grace.

Evidence distinction:

* GENUINE: the Toncenter testnet v3 bodies under ``fixtures/m6d_r2_toncenter/``
  (captured read-only for the second live payment ``TILL-T6VY9DN42UHQ``) are
  replayed byte-for-byte through the REAL :class:`ToncenterClient` over a fake
  HTTPS connection (no network): the stale descending listing, the inclusive
  ascending scan from the checkpoint, the account state and the HTTP 429 body.
  The four pre-boundary rows come from the M6D genuine fixtures (boundary_support).
* SYNTHETIC: every other row is fabricated by :class:`MockChainClient` (simulation
  data, never chain evidence) and served through :class:`LaggingChain`, a provider
  double whose listing can lag, whose account state can be overridden and whose
  ascending pages can be mutated.

No test sleeps for real: pacing and 429 backoff use :class:`FakeTime`.
"""
from __future__ import annotations

import asyncio
import base64
import copy
from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import pytest

from app import boundary, db, history, provision, runtime_supervision, watcher
from app.config import AppConfig
from app.contracts import Checkpoint, PaymentObservation
from app.main import Runtime
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.provision import provision_mock
from app.readiness import readiness_report
from app.telegram import BotAdapter, MockTelegramTransport
from app.watcher import MockChainClient, ToncenterClient, Watcher, parse_account_state
from boundary_support import FixtureClient, HEAD_HASH, HEAD_LT, RECEIVER, live_config_for

FIX_DIR = Path(__file__).resolve().parent / "fixtures" / "m6d_r2_toncenter"
ORDER_CODE = "TILL-T6VY9DN42UHQ"
AMOUNT = 500_000_000
NEW_LT = "112136878000001"
NEW_HASH = base64.b64decode("VL9Y50CjoaygpGT3mV+6pPgJWIQZW+AD37eg9hcrPn0=").hex()
CHAIN_TIME = "2026-11-25T20:04:16Z"  # genuine "now" 1795637056
CREATED = datetime(2026, 11, 25, 20, 3, 10, tzinfo=timezone.utc)
EXPIRES = "2026-11-25T20:13:10Z"
PROCESSING = datetime(2026, 11, 25, 21, 5, 0, tzinfo=timezone.utc)
GRACE_DEADLINE = datetime(2026, 11, 26, 20, 13, 10, tzinfo=timezone.utc)  # expires_at + 86400 s
PROVISION_TIME = datetime(2026, 11, 25, 16, 0, 0, tzinfo=timezone.utc)
MOCK_START = datetime(2026, 11, 25, 12, 0, 0, tzinfo=timezone.utc)
MOCK_T = int(MOCK_START.timestamp())


def fixture_bytes(name: str) -> bytes:
    return (FIX_DIR / name).read_bytes()


def fixture_rows(name: str) -> list[dict]:
    return history.strict_json_loads(fixture_bytes(name))["transactions"]


def raw(engine: OrderEngine, sql: str, params=()) -> list[tuple]:
    with engine.transaction() as conn:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]


class FakeTime:
    """Deterministic pacing clock: ``sleep`` only advances ``now`` and records the wait."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> bool:
        assert 0 <= seconds <= 60
        self.sleeps.append(seconds)
        self.now += seconds
        return False


# ---------------------------------------------------------------------------
# Genuine provider replay through the real ToncenterClient (fake HTTPS, no network)
# ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, status: int, body: bytes, headers: dict | None = None) -> None:
        self.status = status
        self._body = body
        self._headers = headers or {}

    def read(self, amount: int = -1) -> bytes:
        return self._body if amount is None or amount < 0 else self._body[:amount]

    def getheader(self, name: str, default=None):
        return self._headers.get(name, default)


class ReplayProvider:
    """Routes the fixed v3 queries to the GENUINE captured bodies (docs/42 §2).

    * ``transactions`` desc (any ``end_lt``): ``seller_desc_head_stale.json`` - the exact
      watcher query, and the ``end_lt=<new lt>`` variant was captured byte-identical.
    * ``transactions`` asc from the checkpoint LT: ``seller_asc_from_checkpoint.json``
      ([checkpoint, new tx]; ``start_lt`` inclusive), or the ``limit=1`` capture.
    * ``transactions`` asc from an LT after the checkpoint (including the new LT itself):
      ``seller_asc_after_checkpoint.json`` ([new tx]).
    * ``accountStates``: ``seller_account_state.json`` (head = the new tx).

    ``scripted`` is a list of callables ``(kind, query) -> FakeResponse | None`` consulted
    first (429 injection, mutations). Each request is recorded with its pacing time.
    """

    def __init__(self, fake_time: FakeTime) -> None:
        self.time = fake_time
        self.requests: list[tuple[float, str, dict]] = []
        self.scripted: list = []
        self.asc_from_checkpoint = "seller_asc_from_checkpoint.json"

    def respond(self, path: str) -> FakeResponse:
        url = urlsplit(path)
        query = {key: values[0] for key, values in parse_qs(url.query).items()}
        kind = {"/api/v3/transactions": "transactions", "/api/v3/accountStates": "account"}[url.path]
        self.requests.append((self.time.now, kind, query))
        for hook in list(self.scripted):
            response = hook(kind, query)
            if response is not None:
                return response
        if kind == "account":
            assert query == {"address": RECEIVER, "include_boc": "false"}
            return FakeResponse(200, fixture_bytes("seller_account_state.json"))
        assert query["account"] == RECEIVER
        if query["sort"] == "desc":
            return FakeResponse(200, fixture_bytes("seller_desc_head_stale.json"))
        start, limit = int(query["start_lt"]), int(query["limit"])
        assert query["end_lt"] == NEW_LT
        if start == int(HEAD_LT):
            name = "seller_asc_from_checkpoint_limit1.json" if limit == 1 else self.asc_from_checkpoint
            return FakeResponse(200, fixture_bytes(name))
        assert int(HEAD_LT) < start <= int(NEW_LT)
        return FakeResponse(200, fixture_bytes("seller_asc_after_checkpoint.json"))

    def connection_class(self):
        provider = self

        class Connection:
            def __init__(self, host, timeout=None):
                assert host == "testnet.toncenter.com"
                self.sock = None
                self._path = None

            def request(self, method, path, headers=None):
                assert method == "GET" and headers == {}
                self._path = path

            def getresponse(self):
                return provider.respond(self._path)

            def close(self):
                pass
        return Connection

    def kinds(self) -> list[str]:
        return [kind if kind == "account" else f"tx-{query['sort']}" for _, kind, query in self.requests]


def rate_limited(retry_after: str | None = None) -> FakeResponse:
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return FakeResponse(429, fixture_bytes("rate_limited_429_body.json"), headers)


def provision_incident_database(tmp_path) -> AppConfig:
    """The real M6D two-phase provisioning over the four genuine pre-boundary rows."""
    config = live_config_for(tmp_path)
    confirm = boundary.capture_boundary(FixtureClient(), RECEIVER, clock=lambda: PROVISION_TIME).confirmation
    provision.provision_testnet_database(config, FixtureClient(), confirm, clock=lambda: PROVISION_TIME)
    return config


def incident_order(config: AppConfig, clock: ManualClock) -> tuple[OrderEngine, dict]:
    """The incident order (created 20:03:10Z, expires 20:13:10Z); the clock then resumes where it was."""
    resume = clock()
    clock.set(CREATED)
    engine = OrderEngine(config.database_path, clock=clock, code_factory=lambda: ORDER_CODE)
    engine.upsert_customer(1, 1001, 1001, "alex")
    order = engine.create_order(1, 1001, "alex", AMOUNT, "incident-draft")
    assert (order["code"], order["created_at"], order["expires_at"]) == (ORDER_CODE, "2026-11-25T20:03:10Z", EXPIRES)
    clock.set(max(resume, CREATED))
    return engine, order


def live_watcher(engine: OrderEngine, fake_time: FakeTime, **kwargs) -> Watcher:
    return Watcher(engine, ToncenterClient(), clock=engine.now, verify_account_head=kwargs.pop("verify", True),
                   sleep=fake_time.sleep, pacing_monotonic=fake_time.monotonic, **kwargs)


def sync(bot: BotAdapter, engine: OrderEngine) -> None:
    asyncio.run(bot.sync_pending(engine))


class TestGenuineFixtures:
    def test_sha256sums_verify_every_committed_fixture(self):
        listed = {}
        for line in fixture_bytes("SHA256SUMS").decode("ascii").splitlines():
            digest, name = line.split("  ", 1)
            listed[name] = digest
        assert set(listed) == {p.name for p in FIX_DIR.glob("*.json")}
        for name, digest in listed.items():
            assert hashlib.sha256(fixture_bytes(name)).hexdigest() == digest, name

    def test_fixtures_show_the_stale_listing_and_newer_account_head(self):
        stale = fixture_rows("seller_desc_head_stale.json")
        assert watcher.row_identity(stale[0]) == (HEAD_HASH, HEAD_LT)  # listing head == stored checkpoint
        assert NEW_LT not in {row["lt"] for row in stale}
        assert fixture_bytes("seller_desc_endlt_new_head_stale.json") == fixture_bytes("seller_desc_head_stale.json")
        assert NEW_LT not in {row["lt"] for row in fixture_rows("seller_asc_nostart_stale.json")}
        ascending = fixture_rows("seller_asc_from_checkpoint.json")
        assert [watcher.row_identity(r) for r in ascending] == [(HEAD_HASH, HEAD_LT), (NEW_HASH, NEW_LT)]
        new = ascending[1]
        assert (watcher.row_identity(new), new["now"]) == ((NEW_HASH, NEW_LT), 1795637056)
        assert (new["prev_trans_lt"], base64.b64decode(new["prev_trans_hash"]).hex()) == (HEAD_LT, HEAD_HASH)
        assert new["in_msg"]["message_content"]["decoded"]["comment"] == ORDER_CODE
        assert new["in_msg"]["value"] == str(AMOUNT) and new["description"]["aborted"] is False
        state = history.strict_json_loads(fixture_bytes("seller_account_state.json"))
        assert parse_account_state(state, RECEIVER) == (NEW_HASH, NEW_LT)
        assert history.strict_json_loads(fixture_bytes("rate_limited_429_body.json"))["code"] == 429


def _state(**changes) -> dict:
    payload = history.strict_json_loads(fixture_bytes("seller_account_state.json"))
    account = payload["accounts"][0]
    for key, value in changes.items():
        if value is KeyError:
            account.pop(key)
        else:
            account[key] = value
    return payload


class TestAccountStateParsing:
    def test_never_used_account_is_none(self):
        assert parse_account_state(_state(last_transaction_lt=None, last_transaction_hash=None), RECEIVER) is None

    @pytest.mark.parametrize("payload", [
        {"accounts": []},
        {"accounts": "x"},
        {},
        [],
    ], ids=["no_account", "not_list", "missing", "not_object"])
    def test_shape_is_strict(self, payload):
        with pytest.raises(watcher.WatcherNetworkError) as info:
            parse_account_state(payload, RECEIVER)
        assert info.value.category == "invalid_response"

    def test_exactly_one_matching_account(self):
        two = _state()
        two["accounts"].append(copy.deepcopy(two["accounts"][0]))
        other = _state(address="0:" + "2" * 64)
        for payload in (two, other, _state(address=17)):
            with pytest.raises(watcher.WatcherNetworkError):
                parse_account_state(payload, RECEIVER)

    @pytest.mark.parametrize("changes", [
        {"last_transaction_lt": KeyError},
        {"last_transaction_hash": KeyError},
        {"last_transaction_lt": None},
        {"last_transaction_hash": None},
        {"last_transaction_lt": 112136878000001},
        {"last_transaction_lt": "0112136878000001"},
        {"last_transaction_lt": "0"},
        {"last_transaction_lt": "18446744073709551616"},
        {"last_transaction_hash": "not-base64"},
        {"last_transaction_hash": base64.b64encode(b"\x01" * 31).decode()},
    ], ids=["lt_missing", "hash_missing", "lt_null_only", "hash_null_only", "lt_int", "lt_leading_zero", "lt_zero",
            "lt_overflow", "hash_invalid", "hash_short"])
    def test_head_fields_are_strict(self, changes):
        with pytest.raises(watcher.WatcherNetworkError) as info:
            parse_account_state(_state(**changes), RECEIVER)
        assert info.value.category == "invalid_response" and "account state" in str(info.value)

    def test_client_request_is_bounded_and_redirect_refusing(self):
        fake = FakeTime()
        provider = ReplayProvider(fake)
        with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
            assert ToncenterClient().fetch_account_state(RECEIVER) == (NEW_HASH, NEW_LT)
            provider.scripted.append(lambda kind, q: FakeResponse(302, b""))
            with pytest.raises(watcher.WatcherNetworkError, match="redirect"):
                ToncenterClient().fetch_account_state(RECEIVER)
            provider.scripted[:] = [lambda kind, q: FakeResponse(200, b"x" * 600)]
            with pytest.raises(watcher.WatcherNetworkError, match="size bound"):
                ToncenterClient(max_response_bytes=500).fetch_account_state(RECEIVER)
            provider.scripted[:] = [lambda kind, q: FakeResponse(200, b'{"accounts":[],"accounts":[]}')]
            with pytest.raises(watcher.WatcherNetworkError, match="strict JSON"):
                ToncenterClient().fetch_account_state(RECEIVER)
            provider.scripted[:] = [lambda kind, q: rate_limited("7")]
            with pytest.raises(watcher.WatcherRateLimited) as info:
                ToncenterClient().fetch_account_state(RECEIVER)
            assert info.value.retry_after == 7.0 and "Ratelimit" not in str(info.value)

    def test_ascending_request_carries_inclusive_bounds(self):
        provider = ReplayProvider(FakeTime())
        with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
            rows = ToncenterClient().fetch_page_ascending(RECEIVER, HEAD_LT, NEW_LT, 20)
        assert [watcher.row_identity(r)[1] for r in rows] == [HEAD_LT, NEW_LT]
        assert provider.requests[0][2] == {"account": RECEIVER, "start_lt": HEAD_LT, "end_lt": NEW_LT,
                                           "limit": "20", "sort": "asc"}
        with pytest.raises(watcher.WatcherNetworkError):
            ToncenterClient().fetch_page_ascending(RECEIVER, NEW_LT, HEAD_LT, 20)
        with pytest.raises(watcher.WatcherNetworkError):
            ToncenterClient().fetch_page_ascending(RECEIVER, HEAD_LT, NEW_LT, 21)


class TestIncidentReplay:
    """TILL-T6VY9DN42UHQ, replayed from the genuine provider bodies (docs/42 §2, §8)."""

    def test_stale_listing_alone_silently_misses_the_payment(self, tmp_path):
        # The pre-R2 behaviour (no account-head verification) reported healthy with no rows.
        config = provision_incident_database(tmp_path)
        clock = ManualClock(CREATED + timedelta(minutes=5))
        engine, _ = incident_order(config, clock)
        fake = FakeTime()
        provider = ReplayProvider(fake)
        try:
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                summary = live_watcher(engine, fake, verify=False).poll_once()
            assert summary["status"] == "healthy" and summary["new_rows"] == 0
            assert engine.list_payments(1) == [] and engine.get_checkpoint(1).tx_lt == HEAD_LT
        finally:
            engine.close()

    def test_delayed_indexing_is_recovered_and_settles_the_expired_order(self, tmp_path):
        config = provision_incident_database(tmp_path)
        clock = ManualClock(CREATED)
        engine, order = incident_order(config, clock)
        transport = MockTelegramTransport()
        bot = BotAdapter(transport, "https://checkout.example.org")
        fake = FakeTime()
        provider = ReplayProvider(fake)
        try:
            sync(bot, engine)  # payment request
            clock.set(datetime(2026, 11, 25, 20, 13, 10, tzinfo=timezone.utc))
            assert engine.expire_orders() == 1  # processing-time expiry at 20:13:10Z
            sync(bot, engine)
            assert transport.events[-1]["op"] == "edit" and transport.events[-1]["text"].startswith("EXPIRED")

            clock.set(PROCESSING)
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                poller = live_watcher(engine, fake)
                summary = poller.poll_once()
                assert summary["status"] == "healthy", poller.last_error
                assert summary["forward_scan"] is True and summary["applied"] == 1
                assert summary["checkpoint"] == Checkpoint(NEW_HASH, NEW_LT)
                assert provider.kinds() == ["tx-desc", "account", "tx-asc"]
                assert provider.requests[2][2] == {"account": RECEIVER, "start_lt": HEAD_LT, "end_lt": NEW_LT,
                                                   "limit": "20", "sort": "asc"}
                gaps = [b[0] - a[0] for a, b in zip(provider.requests, provider.requests[1:])]
                assert all(gap >= ToncenterClient.watcher_min_interval for gap in gaps)

                current = engine.get_order(ORDER_CODE)
                assert (current["status"], current["received_nano"], current["paid_at"]) == \
                    ("paid", str(AMOUNT), "2026-11-25T21:05:00Z")
                [payment] = engine.list_payments(1)
                assert (payment["classification"], payment["order_code"], payment["tx_lt"], payment["chain_time"],
                        payment["observed_at"]) == ("allocated", ORDER_CODE, NEW_LT, CHAIN_TIME,
                                                    "2026-11-25T21:05:00Z")
                [delayed] = engine.delayed_confirmations(1)
                assert (delayed["order_code"], delayed["chain_time"], delayed["order_expires_at"],
                        delayed["processed_at"], delayed["outcome"], delayed["grace_seconds"]) == \
                    (ORDER_CODE, CHAIN_TIME, EXPIRES, "2026-11-25T21:05:00Z", "paid", 86_400)
                assert engine.get_checkpoint(1) == Checkpoint(NEW_HASH, NEW_LT)
                [(manifest,)] = raw(engine, "SELECT manifest_json FROM history_batches")
                assert json.loads(manifest)["source"]["provider"] == "toncenter-testnet-v3.forward-scan"
                assert engine.boundary_summary(1)["head_tx_lt"] == HEAD_LT  # the boundary itself never moves

                # The correction follows the earlier EXPIRED message (same message, edited in place).
                [pending] = engine.pending_notifications(1)
                assert pending["delayed_confirmation"]["chain_time"] == CHAIN_TIME
                sync(bot, engine)
                text = transport.events[-1]["text"]
                assert [e["op"] for e in transport.events] == ["send", "edit", "edit"]
                assert text.startswith("PAID · 0.5 GRAM")
                assert "Confirmed late: the network confirmation was delayed." in text
                assert "Paid on chain at 2026-11-25 20:04:16 UTC, before the order expired." in text
                assert engine.pending_notifications(1) == []

                snapshot = engine.snapshot(1)
                assert [o["status"] for o in snapshot["recent_terminal_orders"] if o["code"] == ORDER_CODE] == ["paid"]
                assert snapshot["problems"] == [] and snapshot["today"]["count"] == 1

                # Later polls with the STILL-stale listing: the anchored scan re-verifies the
                # checkpoint and the poll is a verified no-op (healthy, nothing new).
                again = poller.poll_once()
                assert again["status"] == "healthy" and again["applied"] == 0, poller.last_error
                assert len(engine.list_payments(1)) == 1
            engine.close()
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                with OrderEngine(config.database_path, clock=ManualClock(PROCESSING)) as reopened:
                    assert live_watcher(reopened, fake).poll_once()["status"] == "healthy"
                    assert len(reopened.list_payments(1)) == 1 and len(reopened.delayed_confirmations(1)) == 1
                    assert reopened.get_order(ORDER_CODE)["status"] == "paid"
        finally:
            engine.close()

    @pytest.mark.parametrize("processing,expected", [
        (GRACE_DEADLINE, "paid"),                              # exactly expires_at + 24 h: still within
        (GRACE_DEADLINE + timedelta(seconds=1), "expired"),    # after the grace: late
    ], ids=["at_deadline", "after_grace"])
    def test_grace_deadline(self, tmp_path, processing, expected):
        config = provision_incident_database(tmp_path)
        clock = ManualClock(CREATED)
        engine, _ = incident_order(config, clock)
        fake = FakeTime()
        provider = ReplayProvider(fake)
        try:
            clock.set(processing)
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                summary = live_watcher(engine, fake).poll_once()
            assert summary["status"] == "healthy" and summary["applied"] == 1
            assert engine.get_order(ORDER_CODE)["status"] == expected
            [payment] = engine.list_payments(1)
            assert payment["classification"] == ("allocated" if expected == "paid" else "late")
            assert len(engine.delayed_confirmations(1)) == (1 if expected == "paid" else 0)
            assert engine.get_checkpoint(1) == Checkpoint(NEW_HASH, NEW_LT)  # history is committed either way
            problems = [p["kind"] for p in engine.snapshot(1)["problems"]]
            assert problems == ([] if expected == "paid" else ["late"])
        finally:
            engine.close()

    def test_scan_lacking_the_new_row_is_provider_lagging_without_commit(self, tmp_path):
        config = provision_incident_database(tmp_path)
        clock = ManualClock(PROCESSING)
        engine, _ = incident_order(config, clock)
        fake = FakeTime()
        provider = ReplayProvider(fake)
        provider.asc_from_checkpoint = "seller_asc_from_checkpoint_limit1.json"  # [checkpoint] only (short)
        try:
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                poller = live_watcher(engine, fake)
                summary = poller.poll_once()
            assert summary["status"] == "provider_lagging" and poller.status == "provider_lagging"
            assert poller.last_reason == "continuity_gap"
            assert runtime_supervision.is_transient(poller.last_failure)
            assert engine.list_payments(1) == [] and engine.get_checkpoint(1).tx_lt == HEAD_LT
            assert raw(engine, "SELECT count(*) FROM history_batches") == [(0,)]
            [(code,)] = raw(engine, "SELECT reason_code FROM history_window_observations")
            assert code == "continuity_gap"
            assert engine.get_order(ORDER_CODE)["status"] == "expired"
        finally:
            engine.close()

    def test_exclusive_start_provider_fails_closed_as_checkpoint_not_found(self, tmp_path):
        config = provision_incident_database(tmp_path)
        engine, _ = incident_order(config, ManualClock(PROCESSING))
        fake = FakeTime()
        provider = ReplayProvider(fake)
        provider.asc_from_checkpoint = "seller_asc_after_checkpoint.json"  # genuine [new tx] without the anchor
        try:
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                poller = live_watcher(engine, fake)
                assert poller.poll_once()["status"] == "error"
            assert poller.last_reason == "checkpoint_not_found"
            assert engine.list_payments(1) == [] and engine.get_checkpoint(1).tx_lt == HEAD_LT
        finally:
            engine.close()


class TestRateLimits:
    def _run(self, tmp_path, *hooks):
        config = provision_incident_database(tmp_path)
        engine, _ = incident_order(config, ManualClock(PROCESSING))
        fake = FakeTime()
        provider = ReplayProvider(fake)
        provider.scripted.extend(hooks)
        with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
            poller = live_watcher(engine, fake)
            summary = poller.poll_once()
        return engine, poller, summary, fake, provider

    @staticmethod
    def once(kind: str, response_factory, times: int = 1):  # noqa: D401 - small scripting helper
        state = {"left": times}

        def hook(request_kind, query):
            if request_kind == kind and state["left"] > 0:
                state["left"] -= 1
                return response_factory()
            return None
        return hook

    def test_account_state_429_honours_retry_after_then_commits(self, tmp_path):
        engine, poller, summary, fake, provider = self._run(
            tmp_path, self.once("account", lambda: rate_limited("3")))
        try:
            assert summary["status"] == "healthy" and summary["applied"] == 1
            assert provider.kinds() == ["tx-desc", "account", "account", "tx-asc"]
            first, retry = provider.requests[1][0], provider.requests[2][0]
            assert retry - first >= 3.0  # never sooner than Retry-After (and >= base wait 2 s)
            assert poller.rate_limited == 1 and engine.get_order(ORDER_CODE)["status"] == "paid"
        finally:
            engine.close()

    def test_forward_scan_429_backs_off_then_commits(self, tmp_path):
        state = {"left": 2}

        def asc_429(kind, query):
            if kind == "transactions" and query["sort"] == "asc" and state["left"] > 0:
                state["left"] -= 1
                return rate_limited()  # no Retry-After: 2 s, then 4 s
            return None
        engine, poller, summary, fake, provider = self._run(tmp_path, asc_429)
        try:
            assert summary["status"] == "healthy" and summary["applied"] == 1
            assert provider.kinds() == ["tx-desc", "account", "tx-asc", "tx-asc", "tx-asc"]
            times = [t for t, _, _ in provider.requests]
            assert times[3] - times[2] >= 2.0 and times[4] - times[3] >= 4.0  # 2 s, then 4 s
            assert sum(fake.sleeps) <= watcher.WATCHER_RATE_LIMIT_TOTAL_WAIT + 3 * ToncenterClient.watcher_min_interval
        finally:
            engine.close()

    def test_exhaustion_is_non_healthy_sanitized_and_commits_nothing(self, tmp_path):
        engine, poller, summary, fake, provider = self._run(
            tmp_path, lambda kind, q: rate_limited() if kind == "account" else None)
        try:
            assert summary["status"] == "error" and poller.status == "error"
            assert provider.kinds().count("account") == watcher.WATCHER_RATE_LIMIT_MAX_RETRIES + 1
            assert isinstance(poller.last_failure, watcher.WatcherRateLimited)
            assert runtime_supervision.is_transient(poller.last_failure)  # retried by supervision, never latched
            message = poller.last_error
            assert "429" in message and "Ratelimit" not in message and "toncenter.com" not in message
            assert RECEIVER not in message
            assert engine.list_payments(1) == [] and engine.get_checkpoint(1).tx_lt == HEAD_LT
            assert sum(fake.sleeps) <= watcher.WATCHER_RATE_LIMIT_TOTAL_WAIT + 2 * ToncenterClient.watcher_min_interval
        finally:
            engine.close()

    def test_excessive_retry_after_fails_at_once(self, tmp_path):
        engine, poller, summary, fake, provider = self._run(
            tmp_path, lambda kind, q: rate_limited("60") if kind == "transactions" and q["sort"] == "asc" else None)
        try:
            assert summary["status"] == "error" and "60 s" in poller.last_error
            assert provider.kinds() == ["tx-desc", "account", "tx-asc"]  # no retry
            assert all(s <= ToncenterClient.watcher_min_interval for s in fake.sleeps)
            assert engine.list_payments(1) == []
        finally:
            engine.close()

    def test_spacing_holds_within_and_across_polls(self, tmp_path):
        config = provision_incident_database(tmp_path)
        engine, _ = incident_order(config, ManualClock(PROCESSING))
        fake = FakeTime()
        provider = ReplayProvider(fake)
        try:
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                poller = live_watcher(engine, fake)
                for _ in range(3):
                    assert poller.poll_once()["status"] == "healthy", poller.last_error
            times = [t for t, _, _ in provider.requests]
            assert len(times) >= 7
            assert all(b - a >= ToncenterClient.watcher_min_interval for a, b in zip(times, times[1:]))
        finally:
            engine.close()

    def test_stop_request_interrupts_pacing_without_commit(self, tmp_path):
        config = provision_incident_database(tmp_path)
        engine, _ = incident_order(config, ManualClock(PROCESSING))
        fake = FakeTime()
        provider = ReplayProvider(fake)
        try:
            with patch("app.watcher.http.client.HTTPSConnection", provider.connection_class()):
                poller = live_watcher(engine, fake)
                original = fake.sleep

                def sleep_then_stop(seconds):
                    poller.request_stop()
                    return original(seconds)
                poller._sleep = sleep_then_stop
                assert poller.poll_once()["status"] == "error" and "stopped" in poller.last_error
            assert provider.kinds() == ["tx-desc"] and engine.list_payments(1) == []
        finally:
            engine.close()


# ---------------------------------------------------------------------------
# Synthetic provider double (fabricated MockChainClient rows; simulation data)
# ---------------------------------------------------------------------------

_UNSET = object()


class LaggingChain:
    """SYNTHETIC provider double: lagging listing, overridable account state, mutable ascending pages."""

    simulated = True
    history_provider = "till-mock-chain"
    history_endpoint = "mock:till-mock-chain"

    def __init__(self) -> None:
        self.inner = MockChainClient()
        self.hide = 0              # newest rows missing from the descending listing
        self.state = _UNSET        # account-state override
        self.asc_hook = None       # (page, start, end, limit, call_index) -> page
        self.asc_calls: list[tuple[str, str, int]] = []
        self.on_asc = None

    def pay(self, amount: int, comment: str | None, chain_time: int, **kwargs) -> dict:
        return self.inner.append_payment(SYNTHETIC_RECEIVER, amount, comment, chain_time, **kwargs)

    def rows(self) -> list[dict]:
        return self.inner.history(SYNTHETIC_RECEIVER)

    def fetch_page(self, account, limit=20, end_lt=None):
        rows = self.rows()
        rows = rows[: len(rows) - self.hide] if self.hide else rows
        if end_lt is not None:
            rows = [r for r in rows if int(r["lt"]) <= int(end_lt)]
        return copy.deepcopy(sorted(rows, key=lambda r: int(r["lt"]), reverse=True)[:limit])

    def fetch_account_state(self, account):
        if self.state is not _UNSET:
            return self.state
        return self.inner.fetch_account_state(account)

    def fetch_page_ascending(self, account, start_lt, end_lt, limit=20):
        self.asc_calls.append((str(start_lt), str(end_lt), limit))
        if self.on_asc is not None:
            self.on_asc(len(self.asc_calls))
        page = self.inner.fetch_page_ascending(account, start_lt, end_lt, limit)
        if self.asc_hook is not None:
            page = self.asc_hook(page, str(start_lt), str(end_lt), limit, len(self.asc_calls))
        return page


@pytest.fixture
def mock_env(tmp_path):
    clock = ManualClock(MOCK_START)
    engine = OrderEngine(tmp_path / "r2.db", clock=clock)
    provision_mock(engine)
    chain = LaggingChain()
    yield engine, chain, clock
    engine.close()


def ident(row: dict) -> tuple[str, str]:
    return watcher.row_identity(row)


def committed_base(engine, chain, clock):
    """A first verified commit (S == H) so the stored checkpoint is a real record."""
    poller = Watcher(engine, chain, clock=engine.now)
    assert poller.poll_once()["status"] == "healthy"  # never-used account vs null checkpoint
    base = chain.pay(7, None, MOCK_T)
    summary = poller.poll_once()
    assert summary["status"] == "healthy" and summary["forward_scan"] is False
    assert summary["account_head_verified"] is True
    assert engine.get_checkpoint(1) == Checkpoint(*ident(base))
    return poller, base


def assert_unchanged(engine, checkpoint, payments=1):
    assert engine.get_checkpoint(1) == checkpoint
    assert len(engine.list_payments(1)) == payments


class TestHeadVerification:
    def test_matching_heads_proceed_and_healthy_requires_equality(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        assert poller.poll_once()["status"] == "healthy"
        chain.pay(5, None, MOCK_T + 1)
        summary = poller.poll_once()
        assert summary["status"] == "healthy" and summary["forward_scan"] is False and summary["applied"] == 1
        assert chain.asc_calls == []  # S == H never uses the forward scan

    def test_same_lt_different_hash_is_a_latched_head_conflict(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        new = chain.pay(5, None, MOCK_T + 1)
        chain.state = ("ab" * 32, new["lt"])
        summary = poller.poll_once()
        assert summary["status"] == "error" and poller.last_reason == "head_conflict"
        assert isinstance(poller.last_failure, history.HistoryIntegrityError)
        assert not runtime_supervision.is_transient(poller.last_failure)  # latched by supervision
        assert_unchanged(engine, Checkpoint(*ident(base)))
        assert raw(engine, "SELECT reason_code FROM history_window_observations") == [("head_conflict",)]

    def test_account_state_at_checkpoint_lt_with_other_hash_is_head_conflict(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        chain.state = ("cd" * 32, base["lt"])
        assert poller.poll_once()["status"] == "error" and poller.last_reason == "head_conflict"

    def test_account_state_older_than_listing_is_transient_lagging(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        chain.pay(5, None, MOCK_T + 1)
        chain.state = ident(base)  # stale account state: older than the listing head
        summary = poller.poll_once()
        assert summary["status"] == "provider_lagging" and poller.last_reason == "account_state_stale"
        assert runtime_supervision.is_transient(poller.last_failure)
        assert_unchanged(engine, Checkpoint(*ident(base)))
        chain.state = _UNSET
        assert poller.poll_once()["status"] == "healthy"  # retried next poll
        assert len(engine.list_payments(1)) == 2

    def test_account_state_older_than_checkpoint_fails_closed(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        chain.state = ("ef" * 32, str(int(base["lt"]) - 1))
        assert poller.poll_once()["status"] == "error"
        assert poller.last_reason == "checkpoint_ahead_of_head"
        chain.state = None  # never-used per account state, yet a checkpoint exists
        assert poller.poll_once()["status"] == "error"
        assert poller.last_reason == "checkpoint_ahead_of_head"
        assert_unchanged(engine, Checkpoint(*ident(base)))

    def test_never_used_account_with_null_checkpoint_keeps_existing_semantics(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        summary = poller.poll_once()
        assert summary["status"] == "healthy" and summary["checkpoint"] is None
        assert engine.get_checkpoint(1) == Checkpoint(None, None)
        chain.pay(3, None, MOCK_T)
        chain.state = None  # account state lags behind a non-empty listing
        assert poller.poll_once()["status"] == "provider_lagging"
        assert engine.get_checkpoint(1) == Checkpoint(None, None)

    def test_null_checkpoint_with_empty_listing_scans_from_the_zero_predecessor(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        first = chain.pay(3, None, MOCK_T)
        second = chain.pay(4, None, MOCK_T + 1)
        chain.hide = 2
        summary = poller.poll_once()
        assert summary["status"] == "healthy" and summary["forward_scan"] is True, poller.last_error
        assert chain.asc_calls[0][0] == "0"
        assert engine.get_checkpoint(1) == Checkpoint(*ident(second)) and len(engine.list_payments(1)) == 2
        assert ident(first) != ident(second)

    def test_client_without_account_state_fails_closed_when_required(self, mock_env):
        engine, chain, clock = mock_env

        class ListingOnly:
            def fetch_page(self, account, limit=20, end_lt=None):
                return chain.fetch_page(account, limit, end_lt)
        poller = Watcher(engine, ListingOnly(), clock=engine.now, verify_account_head=True)
        assert poller.poll_once()["status"] == "error" and "account head" in poller.last_error
        assert Watcher(engine, ListingOnly(), clock=engine.now).verifies_account_head is False


class TestForwardScan:
    def test_stale_listing_with_newer_account_state_commits_through_the_forward_scan(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        new = chain.pay(5, None, MOCK_T + 1)
        chain.hide = 1
        summary = poller.poll_once()
        assert summary["status"] == "healthy" and summary["forward_scan"] is True and summary["applied"] == 1
        assert chain.asc_calls == [(base["lt"], new["lt"], 20)]
        assert engine.get_checkpoint(1) == Checkpoint(*ident(new))
        assert poller.poll_once()["status"] == "healthy"  # listing still behind the checkpoint: verified no-op
        assert len(engine.list_payments(1)) == 2

    def test_multi_page_scan_with_inclusive_overlap(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        new = [chain.pay(1 + i, None, MOCK_T + i) for i in range(45)]
        chain.hide = 45
        summary = poller.poll_once()
        assert summary["status"] == "healthy" and summary["applied"] == 45, poller.last_error
        starts = [start for start, _, _ in chain.asc_calls]
        assert starts == [base["lt"], new[18]["lt"], new[37]["lt"]]  # 19 + 19 + 7 new rows, overlap dropped
        assert engine.get_checkpoint(1) == Checkpoint(*ident(new[-1]))
        assert len(engine.list_payments(1)) == 46
        [(count,)] = raw(engine, "SELECT count(*) FROM history_dispositions")
        assert count == 46

    def test_listing_between_checkpoint_and_head_is_cross_checked_exactly_once(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        first = chain.pay(5, None, MOCK_T + 1)
        second = chain.pay(6, None, MOCK_T + 2)
        chain.hide = 1  # listing head = first, account head = second
        summary = poller.poll_once()
        assert summary["status"] == "healthy" and summary["forward_scan"] is True and summary["applied"] == 2
        chain.hide = 0
        assert poller.poll_once()["applied"] == 0
        assert [p["tx_lt"] for p in engine.list_payments(1)] == [base["lt"], first["lt"], second["lt"]]

    def test_listing_row_contradicting_the_scan_is_a_head_conflict(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        first = chain.pay(5, None, MOCK_T + 1)
        chain.pay(6, None, MOCK_T + 2)
        chain.hide = 1

        def swap(page, start, end, limit, call):
            for row in page:
                if row["lt"] == first["lt"]:
                    row["hash"] = base64.b64encode(b"\x09" * 32).decode()
            for older, newer in zip(page, page[1:]):
                newer["prev_trans_hash"] = older["hash"]
            return page
        chain.asc_hook = swap
        assert poller.poll_once()["status"] == "error" and poller.last_reason == "head_conflict"
        assert_unchanged(engine, Checkpoint(*ident(base)))

    @pytest.mark.parametrize("where", ["mid_page", "across_pages"])
    def test_broken_predecessor_link_fails_closed(self, mock_env, where):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        new = [chain.pay(1 + i, None, MOCK_T + i) for i in range(25)]
        chain.hide = 25

        def corrupt(page, start, end, limit, call):
            if where == "mid_page" and call == 1:
                page[5]["prev_trans_lt"] = str(int(page[5]["prev_trans_lt"]) - 1)
            if where == "across_pages" and call == 2:
                page = page[1:]  # provider dropped the inclusive overlap row
            return page
        chain.asc_hook = corrupt
        summary = poller.poll_once()
        assert summary["status"] == "error" and poller.last_reason == "continuity_gap"
        assert_unchanged(engine, Checkpoint(*ident(base)))
        assert raw(engine, "SELECT count(*) FROM history_batches") == [(1,)]
        observations = raw(engine, "SELECT reason_code, manifest_json FROM history_window_observations")
        assert observations[-1][0] == "continuity_gap" and len(json.loads(observations[-1][1])["entries"]) >= 20
        assert new

    def test_overshoot_past_the_account_head_fails_closed(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        rows = [chain.pay(1 + i, None, MOCK_T + i) for i in range(3)]
        chain.hide = 3
        chain.state = ident(rows[1])  # account state behind the provider's chain

        def ignore_end(page, start, end, limit, call):
            return chain.inner.fetch_page_ascending(SYNTHETIC_RECEIVER, start, rows[-1]["lt"], limit)
        chain.asc_hook = ignore_end
        assert poller.poll_once()["status"] == "error" and poller.last_reason == "continuity_gap"
        assert "passed" in poller.last_error
        assert_unchanged(engine, Checkpoint(*ident(base)))

    def test_skipped_head_row_is_an_overshoot(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        rows = [chain.pay(1 + i, None, MOCK_T + i) for i in range(3)]
        chain.hide = 3
        chain.state = ident(rows[1])

        def drop_head(page, start, end, limit, call):
            full = chain.inner.fetch_page_ascending(SYNTHETIC_RECEIVER, start, rows[-1]["lt"], limit)
            kept = [r for r in full if r["lt"] != rows[1]["lt"]]
            kept[-1]["prev_trans_hash"], kept[-1]["prev_trans_lt"] = kept[-2]["hash"], kept[-2]["lt"]
            return kept
        chain.asc_hook = drop_head
        assert poller.poll_once()["status"] == "error" and poller.last_reason == "continuity_gap"

    def test_empty_page_before_the_head_is_provider_lagging(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        chain.pay(5, None, MOCK_T + 1)
        chain.hide = 1
        chain.asc_hook = lambda page, start, end, limit, call: []
        summary = poller.poll_once()
        assert summary["status"] == "provider_lagging" and poller.last_reason == "continuity_gap"
        assert_unchanged(engine, Checkpoint(*ident(base)))
        [(code,)] = raw(engine, "SELECT reason_code FROM history_window_observations")
        assert code == "continuity_gap"

    def test_anchor_mismatches_fail_closed(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        chain.pay(5, None, MOCK_T + 1)
        chain.hide = 1
        chain.asc_hook = lambda page, start, end, limit, call: page[1:]  # anchor missing
        assert poller.poll_once()["status"] == "error" and poller.last_reason == "checkpoint_not_found"

        def other_anchor(page, start, end, limit, call):
            page[0]["hash"] = base64.b64encode(b"\x07" * 32).decode()
            return page
        chain.asc_hook = other_anchor
        assert poller.poll_once()["status"] == "error" and poller.last_reason == "anchor_conflict"
        assert_unchanged(engine, Checkpoint(*ident(base)))

    def test_duplicate_identity_within_the_scan_fails_closed(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        chain.pay(5, None, MOCK_T + 1)
        chain.pay(6, None, MOCK_T + 2)
        chain.hide = 2
        chain.asc_hook = lambda page, start, end, limit, call: page[:2] + [copy.deepcopy(page[1])] + page[2:]
        assert poller.poll_once()["status"] == "error" and poller.last_reason == "duplicate_identity"
        assert_unchanged(engine, Checkpoint(*ident(base)))

    def test_page_bound_fails_closed(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        for i in range(45):
            chain.pay(1 + i, None, MOCK_T + i)
        chain.hide = 45
        bounded = Watcher(engine, chain, clock=engine.now, max_pages=2)
        assert bounded.poll_once()["status"] == "error" and bounded.last_reason == "page_bound"
        assert_unchanged(engine, Checkpoint(*ident(base)))

    def test_poll_deadline_fails_closed(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        for i in range(45):
            chain.pay(1 + i, None, MOCK_T + i)
        chain.hide = 45
        now = [0.0]
        chain.on_asc = lambda call: now.__setitem__(0, now[0] + 6.0)
        deadline = Watcher(engine, chain, clock=engine.now, max_poll_seconds=10, monotonic=lambda: now[0])
        assert deadline.poll_once()["status"] == "error" and "deadline" in deadline.last_error
        assert_unchanged(engine, Checkpoint(*ident(base)))

    def test_no_progress_page_is_provider_lagging(self, mock_env):
        engine, chain, clock = mock_env
        poller, base = committed_base(engine, chain, clock)
        chain.pay(5, None, MOCK_T + 1)
        chain.hide = 1
        chain.asc_hook = lambda page, start, end, limit, call: page[:1]  # only the anchor (short page)
        assert poller.poll_once()["status"] == "provider_lagging"
        assert_unchanged(engine, Checkpoint(*ident(base)))


class TestChainTimeGrace:
    def order(self, engine, amount=10, ttl=600, draft="d1"):
        return engine.create_order(1, 1001, "alex", amount, draft, ttl_seconds=ttl)

    def test_expired_order_paid_on_chain_before_expiry_is_settled_with_delayed_record(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        order = self.order(engine)
        clock.advance(3600)  # watcher was blind until well after expiry
        engine.expire_orders()
        chain.pay(10, order["code"], MOCK_T + 30)
        assert poller.poll_once()["status"] == "healthy"
        current = engine.get_order(order["code"])
        assert (current["status"], current["paid_at"]) == ("paid", "2026-11-25T13:00:00Z")
        [delayed] = engine.delayed_confirmations(1)
        assert delayed["outcome"] == "paid" and delayed["received_before_nano"] == "0"
        assert engine.today(1)["count"] == 1

    def test_chain_time_at_or_after_expiry_stays_late(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        order = self.order(engine)
        clock.advance(700)
        chain.pay(10, order["code"], MOCK_T + 600)  # chain_time == expires_at
        assert poller.poll_once()["status"] == "healthy"
        assert engine.get_order(order["code"])["status"] == "expired"
        assert [p["classification"] for p in engine.list_payments(1)] == ["late"]
        assert engine.delayed_confirmations(1) == []

    def test_cancelled_order_is_never_reopened(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        order = self.order(engine)
        clock.advance(10)
        engine.cancel_order(1, order["code"])
        chain.pay(10, order["code"], MOCK_T + 5)  # sent before the cancellation, seen afterwards
        assert poller.poll_once()["status"] == "healthy"
        assert engine.get_order(order["code"])["status"] == "cancelled"
        assert [p["classification"] for p in engine.list_payments(1)] == ["late"]

    def test_paid_order_gives_after_paid(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        order = self.order(engine)
        chain.pay(10, order["code"], MOCK_T + 5)
        assert poller.poll_once()["status"] == "healthy"  # settled on time
        chain.pay(3, order["code"], MOCK_T + 6)  # also sent before expiry, but the order is already paid
        clock.advance(3600)
        assert poller.poll_once()["status"] == "healthy"
        assert [p["classification"] for p in engine.list_payments(1)] == ["allocated", "after_paid"]
        assert engine.get_order(order["code"])["received_nano"] == "10"
        assert engine.delayed_confirmations(1) == []

    def test_predates_order_is_unchanged(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        clock.advance(100)
        order = self.order(engine)
        clock.advance(3600)
        chain.pay(10, order["code"], MOCK_T + 50)  # before created_at
        assert poller.poll_once()["status"] == "healthy"
        assert [p["classification"] for p in engine.list_payments(1)] == ["predates_order"]

    def test_underpaid_delayed_allocation_stays_expired_then_can_settle(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        transport = MockTelegramTransport()
        bot = BotAdapter(transport, "https://checkout.example.org")
        order = self.order(engine, amount=10)
        sync(bot, engine)
        clock.advance(900)
        engine.expire_orders()
        sync(bot, engine)
        chain.pay(4, order["code"], MOCK_T + 30)
        assert poller.poll_once()["status"] == "healthy"
        current = engine.get_order(order["code"])
        assert (current["status"], current["received_nano"]) == ("expired", "4")  # no reopenable state
        assert [p["kind"] for p in engine.snapshot(1)["problems"]] == ["partial_closed"]
        assert engine.delayed_confirmations(1)[0]["outcome"] == "partial"
        sync(bot, engine)
        text = transport.events[-1]["text"]
        assert text.startswith("EXPIRED") and "Received 0.000000004 GRAM" in text
        assert "confirmed late because the network confirmation was delayed" in text
        chain.pay(6, order["code"], MOCK_T + 40)  # the rest, also sent before expiry
        clock.advance(60)
        assert poller.poll_once()["status"] == "healthy"
        current = engine.get_order(order["code"])
        assert (current["status"], current["received_nano"]) == ("paid", "10")
        assert [d["outcome"] for d in engine.delayed_confirmations(1)] == ["partial", "paid"]
        assert engine.snapshot(1)["problems"] == []

    def test_on_time_partial_then_delayed_remainder_settles(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        order = self.order(engine, amount=10)
        chain.pay(4, order["code"], MOCK_T + 10)
        assert poller.poll_once()["status"] == "healthy"
        assert engine.get_order(order["code"])["status"] == "underpaid"
        chain.pay(6, order["code"], MOCK_T + 20)
        chain.hide = 1  # the remainder is indexed late
        clock.advance(1200)
        assert poller.poll_once()["status"] == "healthy"
        assert engine.get_order(order["code"])["status"] == "paid"
        [delayed] = engine.delayed_confirmations(1)
        assert (delayed["outcome"], delayed["received_before_nano"]) == ("paid", "4")

    def test_payment_only_interface_keeps_the_conservative_rule(self, mock_env):
        engine, chain, clock = mock_env
        order = self.order(engine)
        clock.advance(900)
        obs = PaymentObservation(network="testnet", receiving_account=SYNTHETIC_RECEIVER, tx_hash="a" * 64,
                                 tx_lt="5", chain_time="2026-11-25T12:00:30Z", amount_nano=10,
                                 comment=order["code"], observed_at=None)
        [row] = engine.process_batch(1, [obs])
        assert row["classification"] == "late" and engine.get_order(order["code"])["status"] == "expired"
        assert engine.delayed_confirmations(1) == []

    def test_replayed_delayed_payment_is_counted_once(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        order = self.order(engine)
        clock.advance(3600)
        chain.pay(10, order["code"], MOCK_T + 30)
        chain.hide = 1
        assert poller.poll_once()["applied"] == 1  # via the forward scan
        chain.hide = 0
        for _ in range(2):
            assert poller.poll_once()["applied"] == 0  # same transaction via the listing
        assert len(engine.list_payments(1)) == 1 and len(engine.delayed_confirmations(1)) == 1
        assert engine.get_order(order["code"])["received_nano"] == "10"


class TestSchemaGuards:
    def setup_expired(self, engine, clock):
        order = engine.create_order(1, 1001, "alex", 10, "g1", ttl_seconds=600)
        clock.advance(900)
        engine.expire_orders()
        return order

    def test_expired_to_paid_requires_a_matching_delayed_confirmation(self, mock_env):
        engine, chain, clock = mock_env
        order = self.setup_expired(engine, clock)
        with pytest.raises(sqlite3.IntegrityError, match="terminal orders never reopen"):
            with engine.transaction() as conn:
                conn.execute("UPDATE orders SET status = 'paid', paid_at = '2026-11-25T12:15:00Z' WHERE code = ?",
                             (order["code"],))
        with pytest.raises(sqlite3.IntegrityError, match="terminal orders never reopen"):
            with engine.transaction() as conn:
                conn.execute("UPDATE orders SET status = 'pending' WHERE code = ?", (order["code"],))

    def test_allocation_to_expired_order_requires_a_delayed_record(self, mock_env):
        engine, chain, clock = mock_env
        order = self.setup_expired(engine, clock)
        with pytest.raises(sqlite3.IntegrityError, match="allocation requires an active order"):
            with engine.transaction() as conn:
                conn.execute(
                    "INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                    "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                    "('testnet', 1, ?, ?, '9', '2026-11-25T12:00:30Z', '2026-11-25T12:15:00Z', 10, ?, ?, ?, "
                    "'allocated')", (SYNTHETIC_RECEIVER, "b" * 64, order["code"], order["code"], order["code"]))

    @pytest.mark.parametrize("change", ["beyond_grace", "after_expiry_chain", "cancelled", "wrong_outcome"])
    def test_delayed_confirmation_insert_is_guarded(self, mock_env, change):
        engine, chain, clock = mock_env
        order = self.setup_expired(engine, clock)
        values = {"chain": "2026-11-25T12:00:30Z", "processed": "2026-11-25T12:15:00Z", "outcome": "paid",
                  "code": order["code"]}
        if change == "beyond_grace":
            values["processed"] = "2026-11-26T12:10:01Z"
        elif change == "after_expiry_chain":
            values["chain"] = "2026-11-25T12:10:00Z"
        elif change == "cancelled":
            clock.set(MOCK_START)
            other = engine.create_order(1, 1001, "alex", 10, "g2", ttl_seconds=600)
            engine.cancel_order(1, other["code"])
            values["code"] = other["code"]
        else:
            values["outcome"] = "partial"
        with pytest.raises(sqlite3.IntegrityError):
            with engine.transaction() as conn:
                conn.execute(
                    "INSERT INTO delayed_confirmations (network, seller_id, receiving_account, order_code, tx_hash, "
                    "tx_lt, amount_nano, chain_time, order_created_at, order_expires_at, processed_at, "
                    "received_before_nano, outcome, rule_version, grace_seconds) VALUES "
                    "('testnet', 1, ?, ?, ?, '9', 10, ?, '2026-11-25T12:00:00Z', '2026-11-25T12:10:00Z', ?, '0', ?, "
                    "'till-chain-time-grace.v1', 86400)",
                    (SYNTHETIC_RECEIVER, values["code"], "c" * 64, values["chain"], values["processed"],
                     values["outcome"]))

    def test_delayed_confirmations_are_immutable(self, mock_env):
        engine, chain, clock = mock_env
        poller = Watcher(engine, chain, clock=engine.now)
        order = engine.create_order(1, 1001, "alex", 10, "g3", ttl_seconds=600)
        clock.advance(900)
        chain.pay(10, order["code"], MOCK_T + 30)
        assert poller.poll_once()["status"] == "healthy"
        for sql in ("UPDATE delayed_confirmations SET outcome = 'partial'", "DELETE FROM delayed_confirmations",
                    "UPDATE reconciliation_schema_origin SET grace_seconds = 1",
                    "DELETE FROM reconciliation_schema_origin"):
            with pytest.raises(sqlite3.IntegrityError):
                with engine.transaction() as conn:
                    conn.execute(sql)

    def test_schema_v4_objects_and_provenance(self, mock_env):
        engine, chain, clock = mock_env
        names = {r[0] for r in raw(engine, "SELECT name FROM sqlite_master WHERE type = 'trigger'")}
        # docs/43 (v5) narrows orders_terminal_never_reopen_v4 further into *_v5; the v4 allocation guard stays.
        assert {"orders_terminal_never_reopen_v5", "payments_allocation_eligible_v4"} <= names
        assert not {"orders_terminal_never_reopen", "orders_terminal_never_reopen_v4",
                    "payments_allocation_eligible"} & names
        [(origin, version, rule, grace)] = raw(
            engine, "SELECT origin, to_schema_version, rule_version, grace_seconds FROM reconciliation_schema_origin")
        assert (origin, version, rule, grace) == ("created_v4", 4, "till-chain-time-grace.v1", 86_400)
        assert raw(engine, "PRAGMA user_version") == [(5,)]  # docs/43: v5 is current


class TestMigrationV3:
    def test_v3_database_migrates_to_v4(self, tmp_path, capsys):
        # An exact M6D v3 file, built from the unchanged v1/v2/v3 scripts (what ZimaOS runs today).
        v3 = tmp_path / "v3.db"
        conn = sqlite3.connect(v3, isolation_level=None)
        conn.execute("BEGIN IMMEDIATE")
        for script in (db.SCHEMA_PATH, db.JOURNAL_SCHEMA_PATH, db.BOUNDARY_SCHEMA_PATH):
            for statement in db._statements(script.read_text(encoding="utf-8")):
                conn.execute(statement)
        conn.row_factory = sqlite3.Row
        for key, value in db.JOURNAL_SCHEMA_META.items():
            conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
        db._record_legacy_boundary(conn, 0)
        for key, value in db.BOUNDARY_SCHEMA_META.items():
            conn.execute("INSERT INTO till_schema_meta (key, value) VALUES (?, ?)", (key, value))
        record = {"origin": "created_v3", "from_schema_version": 0, "to_schema_version": 3,
                  "source_version": "till-backend m6d provisioning-boundary v3", "migrated_at": "2026-11-25T16:00:00Z",
                  "unattested_count": 0}
        conn.execute("INSERT INTO boundary_schema_origin (id, origin, from_schema_version, to_schema_version, "
                     "source_version, migrated_at, unattested_count, origin_digest) VALUES (1, ?, ?, ?, ?, ?, ?, ?)",
                     tuple(record.values()) + (boundary.origin_digest(record),))
        conn.execute("PRAGMA user_version = 3")
        conn.execute("COMMIT")
        conn.close()
        with pytest.raises(db.SchemaError, match="offline audited migration to v5"):
            OrderEngine(v3)
        from app import cli
        cli.migrate(str(v3), True)  # the runbook's offline step
        out = capsys.readouterr().out
        assert out.startswith("Schema v5 ready") and "reconciliation layer migrated_v3" in out
        assert "correction layer migrated_v3" in out  # docs/43: v3 -> v4 -> v5 in one transaction
        assert "Now: 0 payment(s), 0 order(s) and 0 checkpoint(s), all preserved unchanged" in out
        with OrderEngine(v3) as engine:
            [(origin, source)] = raw(engine, "SELECT origin, from_schema_version FROM reconciliation_schema_origin")
            assert (origin, source) == ("migrated_v3", 3)
            assert raw(engine, "SELECT origin FROM boundary_schema_origin") == [("created_v3",)]
        with OrderEngine(v3) as reopened:  # now a verified v5 database
            assert raw(reopened, "PRAGMA user_version") == [(5,)]

    def test_tampered_v4_origin_refuses_startup(self, tmp_path):
        target = tmp_path / "v4.db"
        OrderEngine(target).close()
        conn = sqlite3.connect(target, isolation_level=None)
        conn.execute("DROP TRIGGER reconciliation_schema_origin_no_update")
        conn.execute("UPDATE reconciliation_schema_origin SET migrated_at = '2020-01-01T00:00:00Z'")
        conn.execute("CREATE TRIGGER reconciliation_schema_origin_no_update BEFORE UPDATE ON "
                     "reconciliation_schema_origin BEGIN SELECT RAISE(ABORT, 'x'); END")
        conn.close()
        with pytest.raises(db.SchemaError, match="reconciliation schema origin"):
            OrderEngine(target)

    def test_restored_v1_trigger_refuses_startup(self, tmp_path):
        target = tmp_path / "v4.db"
        OrderEngine(target).close()
        conn = sqlite3.connect(target, isolation_level=None)
        conn.execute("CREATE TRIGGER orders_terminal_never_reopen BEFORE UPDATE ON orders BEGIN SELECT 1; END")
        conn.close()
        with pytest.raises(db.SchemaError):
            OrderEngine(target)


class TestTelegramWording:
    def compose(self, status, received, delayed):
        bot = BotAdapter(MockTelegramTransport(), "https://checkout.example.org")
        return bot._compose(status, "Sam's Coffee", ORDER_CODE, "alex", AMOUNT, received,
                            max(AMOUNT - received, 0), delayed=delayed)[0]

    def test_delayed_paid_wording_is_calm_and_exact(self):
        text = self.compose("paid", AMOUNT, {"chain_time": CHAIN_TIME})
        assert text == ("PAID · 0.5 GRAM to Sam's Coffee\n"
                        "Confirmed late: the network confirmation was delayed. "
                        "Paid on chain at 2026-11-25 20:04:16 UTC, before the order expired.\n"
                        f"{ORDER_CODE} · @alex")

    def test_ordinary_paid_wording_is_unchanged(self):
        assert self.compose("paid", AMOUNT, None) == f"PAID · 0.5 GRAM to Sam's Coffee\n{ORDER_CODE} · @alex"
        assert self.compose("paid", AMOUNT, {"chain_time": "not-a-time"}) == \
            f"PAID · 0.5 GRAM to Sam's Coffee\n{ORDER_CODE} · @alex"


class TestRuntimeSurface:
    def test_lagging_is_transient_non_healthy_and_surfaced_through_readiness(self, tmp_path):
        async def scenario():
            database = tmp_path / "rt.db"
            with OrderEngine(database, clock=ManualClock(MOCK_START)) as engine:
                provision_mock(engine)
            config = AppConfig(database_path=str(database), poll_interval=0.5)
            rt = Runtime(config, ManualClock(MOCK_START))
            try:
                assert rt.watcher.verifies_account_head is True  # mock chain offers the account state
                chain = LaggingChain()
                rt.watcher._client = chain
                assert await rt.poll() is True
                chain.pay(3, None, MOCK_T)
                chain.hide = 1
                chain.asc_hook = lambda page, start, end, limit, call: []
                assert await rt.poll() is False
                assert rt.watcher_status == "error" and rt.watcher_detail_status == "provider_lagging"
                assert rt.fault is None  # not latched
                diag = rt.watcher_diagnostics()
                assert diag["blocked"] == "provider_lagging" and diag["reason_code"] == "continuity_gap"
                assert rt.snapshot()["watcher"]["status"] == "error"  # wire statuses unchanged
                report = readiness_report(config, watcher_status=rt.watcher_detail_status)
                assert report["providers"]["watcher"]["status"] == "provider_lagging" and not report["ready"]
                assert any(r["id"] == "watcher_provider_lagging" and r["blocking"] for r in report["requirements"])
                chain.asc_hook = None
                assert await rt.poll() is True
                assert rt.watcher_detail_status == "healthy" and rt.fault is None
                chain.state = ("ab" * 32, chain.rows()[-1]["lt"])
                chain.hide = 0
                assert await rt.poll() is False
                assert rt.fault is not None and rt.watcher_detail_status == "error"  # head_conflict latched
            finally:
                await rt.shutdown()
        asyncio.run(scenario())


class TestMockMode:
    def test_mock_account_state_is_consistent_with_its_listing(self):
        chain = MockChainClient()
        assert chain.fetch_account_state(SYNTHETIC_RECEIVER) is None
        rows = [chain.append_payment(SYNTHETIC_RECEIVER, 1 + i, None, MOCK_T + i) for i in range(3)]
        assert chain.fetch_account_state(SYNTHETIC_RECEIVER) == ident(chain.fetch_page(SYNTHETIC_RECEIVER, 1)[0])
        assert chain.fetch_account_state(SYNTHETIC_RECEIVER) == ident(rows[-1])
        ascending = chain.fetch_page_ascending(SYNTHETIC_RECEIVER, rows[0]["lt"], rows[-1]["lt"], 20)
        assert [r["lt"] for r in ascending] == [r["lt"] for r in rows]
        assert chain.fetch_page_ascending(SYNTHETIC_RECEIVER, rows[1]["lt"], rows[1]["lt"], 2) == [rows[1]]

    def test_persistent_mock_chain_delegates(self, tmp_path):
        from app.mock_state import PersistentMockChain
        chain = PersistentMockChain(tmp_path / "x.mock-chain.json", SYNTHETIC_RECEIVER)
        assert chain.fetch_account_state(SYNTHETIC_RECEIVER) is None
        row = chain.append_payment(SYNTHETIC_RECEIVER, 5, None, MOCK_T)
        assert chain.fetch_account_state(SYNTHETIC_RECEIVER) == ident(row)
        assert chain.fetch_page_ascending(SYNTHETIC_RECEIVER, row["lt"], row["lt"], 20) == [row]
