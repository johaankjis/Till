"""M6D reliability patch: provider request spacing, bounded HTTP 429 backoff and
sanitized provider errors for audited provisioning.

The approved contract (docs/39) is unchanged: the same plan digest, evidence,
atomic publication and fail-closed behaviour must hold with and without
rate limiting. Everything is offline: a fake clock and fake HTTPS connection.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
import email.utils
import hashlib
import json
import os
import socket
import sqlite3
from unittest.mock import patch

import pytest

from app import boundary, provision, watcher
from app.boundary import CaptureRefused, PacedHistoryClient
from app.watcher import ToncenterClient, WatcherNetworkError, WatcherRateLimited, parse_retry_after
from boundary_support import HEAD_HASH, HEAD_LT, RECEIVER, FixtureClient, genuine_rows, live_config_for

GENUINE_PLAN_DIGEST = "df7bdd79982634cc237caa515c0545c7d278c2809f8e7af623eb15278075a9c5"
CONFIRM = f"{HEAD_LT}:{GENUINE_PLAN_DIGEST}"


def clock():
    return datetime(2026, 11, 25, 18, 0, 0, tzinfo=timezone.utc)


class FakeTime:
    """Deterministic monotonic clock; sleeping advances it and is recorded."""

    def __init__(self) -> None:
        self.now = 1000.0
        self.sleeps: list[float] = []

    def monotonic(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        assert seconds >= 0
        self.sleeps.append(seconds)
        self.now += seconds


class ScriptedClient(FixtureClient):
    """FixtureClient whose n-th request (0-based) can raise a scripted error.

    Every request start time is recorded from the fake clock, and each request
    takes 0.1 s of fake time.
    """

    def __init__(self, fake: FakeTime, errors: dict[int, BaseException] | None = None,
                 on_request=None) -> None:
        super().__init__()
        self.fake = fake
        self.errors = dict(errors or {})
        self.starts: list[float] = []
        self.on_request = on_request

    def fetch_page(self, account, limit=20, end_lt=None):
        index = len(self.starts)
        self.starts.append(self.fake.now)
        self.fake.now += 0.1
        if self.on_request is not None:
            self.on_request(self, index)
        if index in self.errors:
            raise self.errors[index]
        return super().fetch_page(account, limit, end_lt)


def paced_client(fake: FakeTime, errors=None, interval: float = 1.5, on_request=None, **policy):
    inner = ScriptedClient(fake, errors, on_request)
    return inner, PacedHistoryClient(inner, min_interval=interval, sleep=fake.sleep, monotonic=fake.monotonic,
                                     **policy)


def provision_into(tmp_path, client, confirm: str = CONFIRM):
    (tmp_path / "db").mkdir(parents=True, exist_ok=True)
    config = live_config_for(tmp_path / "db")
    summary = provision.provision_testnet_database(config, client, confirm, clock=clock)
    return config, summary


def listing(directory) -> list[str]:
    return sorted(os.listdir(directory)) if os.path.isdir(directory) else []


def boundary_state(path: str) -> dict:
    conn = sqlite3.connect(f"file:{path}?mode=ro&immutable=1", uri=True)
    try:
        b = conn.execute("SELECT kind, head_tx_hash, head_tx_lt, row_count, manifest_json, manifest_sha256, "
                         "disclosure_json, positive_credit_rows, positive_credit_nano, plan_digest, "
                         "predecessor_zero_verified FROM provisioning_boundary").fetchone()
        evidence = conn.execute("SELECT position, tx_hash, tx_lt, raw_json, raw_sha256 FROM pre_boundary_evidence "
                                "ORDER BY position").fetchall()
        checkpoint = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints").fetchall()
        counts = {t: conn.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                  for t in ("payments", "orders", "history_evidence", "history_dispositions")}
    finally:
        conn.close()
    return {"boundary": b, "evidence": evidence, "checkpoint": checkpoint, "counts": counts}


# ---------------------------------------------------------------------------
# Retry-After parsing and real-client error classification
# ---------------------------------------------------------------------------

class TestRetryAfterParsing:
    NOW = datetime(2026, 11, 25, 18, 0, 0, tzinfo=timezone.utc)

    def test_delta_seconds(self):
        assert parse_retry_after("7", self.NOW) == 7.0
        assert parse_retry_after(" 0 ", self.NOW) == 0.0

    def test_http_date_future_and_past(self):
        future = email.utils.format_datetime(self.NOW + timedelta(seconds=12), usegmt=True)
        past = email.utils.format_datetime(self.NOW - timedelta(seconds=30), usegmt=True)
        assert parse_retry_after(future, self.NOW) == pytest.approx(12.0)
        assert parse_retry_after(past, self.NOW) == 0.0

    @pytest.mark.parametrize("value", [None, "", "   ", "-1", "1.5", "soon", "٣", "9" * 70, "100000",
                                       "Wed, 99 Nov 2026 99:99:99 GMT", 7])
    def test_invalid_or_oversized_is_none(self, value):
        assert parse_retry_after(value, self.NOW) is None


class FakeResponse:
    def __init__(self, status: int, headers: dict | None = None, body: bytes = b"") -> None:
        self.status = status
        self._headers = {k.lower(): v for k, v in (headers or {}).items()}
        self._body = body

    def getheader(self, name, default=None):
        return self._headers.get(name.lower(), default)

    def read(self, amount=-1):
        return self._body


class FakeConnection:
    script: list = []

    def __init__(self, host, timeout=None) -> None:
        self.sock = None

    def request(self, method, url, headers=None):
        action = FakeConnection.script[0]
        if isinstance(action, BaseException):
            raise action

    def getresponse(self):
        return FakeConnection.script.pop(0)

    def close(self):
        pass


class TestToncenterClientClassification:
    def fetch(self, response):
        FakeConnection.script = [response]
        with patch.object(watcher.http.client, "HTTPSConnection", FakeConnection):
            return ToncenterClient().fetch_page(RECEIVER, 1)

    def test_provisioning_interval_is_one_and_a_half_seconds(self):
        assert ToncenterClient.provisioning_min_interval == 1.5
        assert boundary.paced(ToncenterClient()).min_interval == 1.5

    def test_429_is_rate_limited_with_retry_after(self):
        with pytest.raises(WatcherRateLimited) as info:
            self.fetch(FakeResponse(429, {"Retry-After": "7"}, b'{"error":"Ratelimit exceed"}'))
        assert isinstance(info.value, WatcherNetworkError)  # watcher polling treats it as transient
        assert (info.value.category, info.value.status, info.value.retry_after) == ("rate_limited", 429, 7.0)
        assert "Ratelimit" not in str(info.value)  # provider body never surfaces

    def test_429_without_retry_after(self):
        with pytest.raises(WatcherRateLimited) as info:
            self.fetch(FakeResponse(429))
        assert info.value.retry_after is None

    @pytest.mark.parametrize("status,category", [(503, "http"), (542, "http"), (404, "http"),
                                                 (401, "access_refused"), (403, "access_refused")])
    def test_other_statuses_are_categorised(self, status, category):
        with pytest.raises(WatcherNetworkError) as info:
            self.fetch(FakeResponse(status))
        assert not isinstance(info.value, WatcherRateLimited)
        assert (info.value.category, info.value.status) == (category, status)

    def test_transport_and_timeout(self):
        FakeConnection.script = [socket.timeout("slow")]
        with patch.object(watcher.http.client, "HTTPSConnection", FakeConnection), \
                pytest.raises(WatcherNetworkError) as info:
            ToncenterClient().fetch_page(RECEIVER, 1)
        assert info.value.category == "timeout"
        FakeConnection.script = [ConnectionRefusedError("no route")]
        with patch.object(watcher.http.client, "HTTPSConnection", FakeConnection), \
                pytest.raises(WatcherNetworkError) as info:
            ToncenterClient().fetch_page(RECEIVER, 1)
        assert info.value.category == "transport" and "no route" not in str(info.value)

    def test_success_unchanged(self):
        body = json.dumps({"transactions": [genuine_rows()[-1]]}).encode()
        assert len(self.fetch(FakeResponse(200, body=body))) == 1


# ---------------------------------------------------------------------------
# Spacing
# ---------------------------------------------------------------------------

class TestSpacing:
    def test_every_provisioning_request_is_spaced_and_plan_digest_unchanged(self, tmp_path):
        fake = FakeTime()
        inner, client = paced_client(fake)
        capture = provision.plan_testnet(live_config_for(tmp_path / "plan"), client, clock=clock)
        assert capture.plan_digest == GENUINE_PLAN_DIGEST
        fake2 = FakeTime()
        inner2, client2 = paced_client(fake2)
        config, summary = provision_into(tmp_path, client2)
        # page, capture head re-read, pre-publish head re-read
        assert len(inner2.starts) == 3
        for starts in (inner.starts, inner2.starts):
            gaps = [b - (a + 0.1) for a, b in zip(starts, starts[1:])]  # end of previous -> next start
            assert gaps and all(g >= 1.5 - 1e-9 for g in gaps)
        assert summary["plan_digest"] == GENUINE_PLAN_DIGEST
        assert listing(tmp_path / "db") == ["live.db"]

    def test_first_request_is_not_delayed(self):
        fake = FakeTime()
        inner, client = paced_client(fake)
        client.fetch_page(RECEIVER, 1)
        assert fake.sleeps == []

    def test_unpaced_fixture_default(self):
        assert boundary.paced(FixtureClient()).min_interval == 0.0
        client = boundary.paced(FixtureClient())
        assert boundary.paced(client) is client  # one shared pacer per run
        with pytest.raises(ValueError):
            boundary.paced(client, min_interval=1.0)

    @pytest.mark.parametrize("policy", [{"min_interval": -1}, {"min_interval": float("nan")},
                                        {"max_retries": -1}, {"max_retries": True}, {"max_wait": "5"}])
    def test_invalid_policy_rejected(self, policy):
        with pytest.raises(ValueError):
            PacedHistoryClient(FixtureClient(), **policy)


# ---------------------------------------------------------------------------
# HTTP 429 backoff through real durable provisioning
# ---------------------------------------------------------------------------

class TestRateLimitBackoff:
    def test_b3_429_is_retried_and_boundary_identical(self, tmp_path):
        """The ZimaOS failure: the third (pre-publish) read was rate limited."""
        baseline_fake = FakeTime()
        _, baseline_client = paced_client(baseline_fake)
        base_config, _ = provision_into(tmp_path / "base", baseline_client)
        fake = FakeTime()
        inner, client = paced_client(fake, {2: WatcherRateLimited("testnet HTTP 429 (rate limited)")})
        config, summary = provision_into(tmp_path / "retry", client)
        assert len(inner.starts) == 4 and client.rate_limited == 1
        assert inner.starts[3] - (inner.starts[2] + 0.1) >= 2.0 - 1e-9  # first backoff step
        assert boundary_state(config.database_path) == boundary_state(base_config.database_path)
        state = boundary_state(config.database_path)
        assert state["checkpoint"] == [(HEAD_HASH, HEAD_LT)]
        assert state["counts"] == {"payments": 0, "orders": 0, "history_evidence": 0, "history_dispositions": 0}
        assert summary["plan_digest"] == GENUINE_PLAN_DIGEST

    def test_retry_after_is_respected(self, tmp_path):
        fake = FakeTime()
        inner, client = paced_client(fake, {0: WatcherRateLimited("x", retry_after=7.0)})
        provision_into(tmp_path, client)
        assert inner.starts[1] - (inner.starts[0] + 0.1) >= 7.0 - 1e-9

    def test_exponential_backoff_then_success(self, tmp_path):
        fake = FakeTime()
        errors = {i: WatcherRateLimited("x") for i in (1, 2, 3)}
        inner, client = paced_client(fake, errors)
        provision_into(tmp_path, client)
        waits = [inner.starts[i + 1] - (inner.starts[i] + 0.1) for i in (1, 2, 3)]
        assert waits == pytest.approx([2.0, 4.0, 8.0])
        assert listing(tmp_path / "db") == ["live.db"]

    def test_retry_exhaustion_fails_closed(self, tmp_path):
        fake = FakeTime()
        errors = {i: WatcherRateLimited("x") for i in range(2, 20)}
        inner, client = paced_client(fake, errors)
        with pytest.raises(CaptureRefused) as info:
            provision_into(tmp_path, client)
        assert info.value.reason_code == "provider_rate_limited"
        assert "after 4 attempts" in str(info.value) and "re-run the same command" in str(info.value)
        assert len(inner.starts) == 2 + 4
        assert listing(tmp_path / "db") == []  # no database, temp file or lock

    def test_retry_after_beyond_bound_fails_closed_without_retry(self, tmp_path):
        fake = FakeTime()
        inner, client = paced_client(fake, {0: WatcherRateLimited("x", retry_after=120.0)})
        with pytest.raises(CaptureRefused) as info:
            provision_into(tmp_path, client)
        assert info.value.reason_code == "provider_rate_limited" and "120 s" in str(info.value)
        assert len(inner.starts) == 1 and listing(tmp_path / "db") == []

    def test_total_wait_bound_fails_closed(self, tmp_path):
        fake = FakeTime()
        errors = {i: WatcherRateLimited("x", retry_after=18.0) for i in range(0, 10)}
        inner, client = paced_client(fake, errors)
        with pytest.raises(CaptureRefused) as info:
            provision_into(tmp_path, client)
        assert info.value.reason_code == "provider_rate_limited" and "total bound" in str(info.value)
        assert client.waited <= boundary.RATE_LIMIT_TOTAL_WAIT and listing(tmp_path / "db") == []

    def test_plan_429_exhaustion_creates_nothing(self, tmp_path):
        fake = FakeTime()
        inner, client = paced_client(fake, {i: WatcherRateLimited("x") for i in range(10)})
        with pytest.raises(CaptureRefused, match="persisted"):
            provision.plan_testnet(live_config_for(tmp_path / "db"), client, clock=clock)
        assert listing(tmp_path / "db") == []


# ---------------------------------------------------------------------------
# Unchanged boundary validation under retries; non-429 errors are not retried
# ---------------------------------------------------------------------------

class TestValidationUnchanged:
    def test_head_change_during_backoff_is_plan_mismatch(self, tmp_path):
        fake = FakeTime()
        new_row = None

        def grow(client, index):
            nonlocal new_row
            if index == 0:
                from boundary_support import synthetic_payment_after
                new_row = synthetic_payment_after(client.rows[-1], lt=int(HEAD_LT) + 10, amount_nano=5,
                                                  comment=None, now=1_764_100_000)
                client.append(new_row)

        inner, client = paced_client(fake, {0: WatcherRateLimited("x")}, on_request=grow)
        with pytest.raises(CaptureRefused) as info:
            provision_into(tmp_path, client)
        assert info.value.reason_code == "plan_mismatch" and listing(tmp_path / "db") == []

    def test_head_moving_before_publish_after_429_is_refused(self, tmp_path):
        fake = FakeTime()

        def grow(client, index):
            if index == 3:  # the retried pre-publish head re-read sees a new head
                from boundary_support import synthetic_payment_after
                client.append(synthetic_payment_after(client.rows[-1], lt=int(HEAD_LT) + 10, amount_nano=5,
                                                      comment=None, now=1_764_100_000))

        inner, client = paced_client(fake, {2: WatcherRateLimited("x")}, on_request=grow)
        with pytest.raises(CaptureRefused) as info:
            provision_into(tmp_path, client)
        assert info.value.reason_code == "head_moved" and listing(tmp_path / "db") == []

    def test_continuity_gap_still_refused_after_retry(self, tmp_path):
        fake = FakeTime()
        rows = genuine_rows()
        del rows[1]  # interior gap
        inner = ScriptedClient(fake, {0: WatcherRateLimited("x")})
        inner.rows = rows
        client = PacedHistoryClient(inner, min_interval=1.5, sleep=fake.sleep, monotonic=fake.monotonic)
        with pytest.raises(CaptureRefused) as info:
            provision.plan_testnet(live_config_for(tmp_path / "db"), client, clock=clock)
        assert info.value.reason_code == "continuity_gap"

    @pytest.mark.parametrize("error,reason,text", [
        (WatcherNetworkError("testnet HTTP 503", category="http", status=503), "provider_unavailable", "HTTP 503"),
        (WatcherNetworkError("testnet HTTP 404", category="http", status=404), "provider_http_error", "HTTP 404"),
        (WatcherNetworkError("testnet request exceeded its total deadline", category="timeout"),
         "provider_timeout", "timed out"),
        (WatcherNetworkError("testnet request failed: ConnectionRefusedError", category="transport"),
         "provider_unreachable", "network, DNS and TLS"),
        (watcher.WatcherAccessRefused("HTTP 401: x", category="access_refused", status=401),
         "provider_access_refused", "separate credential approval"),
        (WatcherNetworkError("response is not valid strict JSON", category="invalid_response"),
         "provider_invalid_response", "unusable response"),
        (RuntimeError("boom"), "provider_unavailable", "RuntimeError"),
    ])
    def test_non_429_errors_fail_closed_without_retry(self, tmp_path, error, reason, text):
        fake = FakeTime()
        inner, client = paced_client(fake, {2: error})
        with pytest.raises(CaptureRefused) as info:
            provision_into(tmp_path, client)
        message = str(info.value)
        assert info.value.reason_code == reason and text in message
        assert len(inner.starts) == 3 and client.rate_limited == 0
        assert "toncenter.com" not in message and RECEIVER not in message and "boom" not in message
        assert listing(tmp_path / "db") == []


# ---------------------------------------------------------------------------
# CLI surface
# ---------------------------------------------------------------------------

def test_cli_reports_actionable_rate_limit_and_creates_nothing(tmp_path, capsys):
    db_dir = tmp_path / "db"
    db_dir.mkdir()
    config = live_config_for(db_dir)
    public = tmp_path / "public.json"
    public.write_text(json.dumps({"TILL_MODE": "testnet-demo", "TON_NETWORK": "testnet",
                                  "DATABASE_PATH": config.database_path,
                                  "PUBLIC_BASE_URL": "https://checkout.example.org",
                                  "ALLOWED_ORIGINS": "https://app.example.org",
                                  "TILL_RECEIVER_ADDRESS": config.receiver_address,
                                  "TILL_RECEIVER_OWNED": "true", "TILL_POLL_INTERVAL": "2"}))
    fake = FakeTime()
    inner = ScriptedClient(fake, {i: WatcherRateLimited("x") for i in range(2, 20)})
    inner.provisioning_min_interval = 1.5
    from app.live import main
    with patch("app.watcher.ToncenterClient", return_value=inner), patch("app.live.secret_file"), \
            patch.object(boundary, "_sleep", fake.sleep), patch.object(boundary, "_monotonic", fake.monotonic):
        assert main(["provision", "--config", str(public), "--authorize-live-services",
                     "--confirm-boundary", CONFIRM]) == 2
    err = capsys.readouterr().err
    assert "BLOCKED (provider_rate_limited)" in err and "re-run the same command" in err
    assert "toncenter.com" not in err and listing(db_dir) == []
    assert fake.sleeps and all(s >= 1.5 - 1e-9 for s in fake.sleeps)
