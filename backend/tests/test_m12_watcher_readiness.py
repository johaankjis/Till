"""M12 (docs/88 §3.B): watcher scaling, starvation prevention, shared provider pacing, startup readiness.

The real testnet-demo composition over the offline ``MultiChain`` (genuine merchant-A rows, SYNTHETIC other
receivers); one provider account can be held to simulate a slow provider. Temporary files only; no
network, credentials, wallets or transfers.
"""
from __future__ import annotations

import importlib.util
import json
import os
import threading
import time
from collections import Counter
from pathlib import Path
from unittest.mock import patch

import pytest

from app import main as main_module, payments
from app.watcher import ProviderPacer, Watcher
from boundary_support import live_config_for
from test_m11_support import no_network  # noqa: F401  (autouse offline guard)
from test_m11_support import WALLET_A, WALLET_B, WALLET_C, MultiChain, add_merchant, bootstrap
from test_m11_provisioning import public_config
from test_m11_review_f1 import unverified_seller_one
from test_m11_routing import running

GRAM = 1_000_000_000
BACKEND = Path(__file__).resolve().parents[1]


class GatedChain(MultiChain):
    """MultiChain whose reads of one account can be held (a slow provider) and are counted per account."""

    def __init__(self) -> None:
        super().__init__()
        self.gate = threading.Event()
        self.gate.set()
        self.blocked: str | None = None
        self.entered = threading.Event()
        self.reads: Counter = Counter()
        self.starts: list[tuple[float, str]] = []
        self._lock = threading.Lock()

    def _read(self, account, kind):
        account = payments.canonical_address(account)
        with self._lock:
            self.reads[account] += 1
            self.starts.append((time.monotonic(), account))
        if account == self.blocked and not self.gate.is_set():
            self.entered.set()
            self.gate.wait(20)
        return super()._read(account, kind)


def wait_for(predicate, timeout=10.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


@pytest.fixture
def three(tmp_path):
    chain = GatedChain()
    config = bootstrap(tmp_path, chain)
    add_merchant(config, chain, "Noor Bakery", WALLET_B, "Europe/London")
    add_merchant(config, chain, "Cedar Cafe", WALLET_C, "UTC")
    return config, chain


# =========================================================================== shared provider pacing

def test_provider_pacer_spaces_every_request_start_across_callers():
    now = [100.0]
    pacer = ProviderPacer(clock=lambda: now[0])
    assert pacer.reserve(1.5) == 0.0          # first read: immediately
    assert pacer.reserve(1.5) == 1.5          # a second caller waits for the next slot
    assert pacer.reserve(1.5) == 3.0          # and a third for the one after
    now[0] = 110.0
    pacer.completed()
    assert pacer.reserve(1.5) == 1.5          # spaced from the latest completed read
    now[0] = 120.0
    assert pacer.reserve(0) == 0.0            # unpaced clients (offline tests, mock chain) never wait
    assert pacer.reads == 5 and pacer.waited == 6.0


def test_two_watchers_sharing_a_pacer_never_read_closer_than_the_spacing(three):
    from app.orders import ManualClock, OrderEngine
    from test_m11_support import START
    config, chain = three
    pacer = ProviderPacer()
    with OrderEngine(config.database_path, clock=ManualClock(START)) as engine:
        watchers = [Watcher(engine, chain, seller_id=sid, clock=engine.now, verify_account_head=True,
                            min_request_interval=0.05, pacer=pacer) for sid in (1, 2, 3)]
        chain.starts.clear()
        threads = [threading.Thread(target=w.poll_once) for w in watchers]
        for t in threads:
            t.start()
        for t in threads:
            t.join(10)
        assert all(w.status == "healthy" for w in watchers)
    starts = sorted(t for t, _ in chain.starts)
    assert len(starts) >= 6 and {a for _, a in chain.starts} == {WALLET_A, WALLET_B, WALLET_C}
    assert min(b - a for a, b in zip(starts, starts[1:])) >= 0.045  # one client's rate, across merchants


def test_the_runtime_gives_every_merchant_watcher_one_shared_pacer(three):
    config, chain = three
    with running(config, chain) as live:
        rt = live.rt
        assert sorted(rt.watches) == [1, 2, 3]
        assert {id(w.watcher._pacer) for w in rt.watches.values()} == {id(rt.pacer)}
        assert live.poll() is True


# =========================================================================== starvation prevention

def test_a_slow_provider_never_holds_the_other_merchants_and_continues_in_its_own_flight(three):
    config, chain = three
    with patch.object(main_module, "MERCHANT_POLL_BUDGET", 0.3), running(config, chain) as live:
        rt = live.rt
        assert live.poll() is True
        rt.engine.upsert_customer(3, 7003, 7003, "omar")
        order = rt.engine.create_order(3, 7003, "omar", GRAM, "m12-slow-c")
        chain.pay(WALLET_C, GRAM, order["code"])
        chain.blocked = WALLET_B
        chain.gate.clear()
        started = time.monotonic()
        assert live.poll() is False                          # B did not finish within the budget ...
        assert time.monotonic() - started < 5
        assert rt.engine.get_order(order["code"])["status"] == "paid"   # ... yet C was polled and settled
        b = rt.watches[2]
        assert b.in_flight and b.continuing and b.slow and b.overruns == 1
        assert rt.watcher_status_for(1) == rt.watcher_status_for(3) == "healthy"
        assert [sid for sid, _ in rt._ordered_watches()] == [1, 3, 2]  # the slow merchant goes last
        held = chain.reads[WALLET_B]
        assert live.poll() is False                          # B is still in flight: never started twice
        assert chain.reads[WALLET_B] == held
        assert rt.watcher_status_for(1) == rt.watcher_status_for(3) == "healthy"
        chain.gate.set()                                     # the provider answers: the continuation is recorded
        assert wait_for(lambda: not b.continuing and b.last_poll_ok is True)
        assert b.slow                                        # that poll took longer than the budget
        live.poll()                                          # a known-slow merchant is not waited for at all ...
        assert wait_for(lambda: not b.in_flight and not b.continuing)
        assert not b.slow and b.last_poll_ok is True         # ... and is back to normal once a poll is fast
        assert [sid for sid, _ in rt._ordered_watches()] == [1, 2, 3]
        assert live.poll() is True and b.overruns == 1
        assert rt.engine.list_payments(1) == [] and len(rt.engine.list_payments(3)) == 1  # checkpoints independent


def test_a_single_merchant_is_awaited_as_before(tmp_path):
    chain = GatedChain()
    config = bootstrap(tmp_path, chain)
    with patch.object(main_module, "MERCHANT_POLL_BUDGET", 0.05), running(config, chain) as live:
        rt = live.rt
        chain.blocked = WALLET_A
        chain.gate.clear()
        threading.Timer(0.4, chain.gate.set).start()
        assert live.poll() is True                           # no budget with one merchant: nothing to starve
        assert rt.watches[1].overruns == 0 and not rt.watches[1].in_flight


def test_shutdown_joins_a_poll_that_is_continuing(three):
    config, chain = three
    with patch.object(main_module, "MERCHANT_POLL_BUDGET", 0.2), running(config, chain) as live:
        rt = live.rt
        chain.blocked = WALLET_C
        chain.gate.clear()
        assert live.poll() is False and rt.watches[3].continuing
        threading.Timer(0.5, chain.gate.set).start()
    assert rt.engine_closed and not rt.shutdown_incomplete
    assert rt.watches[3].future.done()


def test_benchmark_runs_offline_and_bounds_the_slow_merchant(no_network):  # noqa: F811
    spec = importlib.util.spec_from_file_location("watcher_bench", BACKEND / "tools" / "watcher_bench.py")
    bench = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(bench)
    [result] = bench.bench([3], ["slow"], scale=0.03, cycles=3, latency=0.2, baseline=False)
    assert result["merchants"] == 3 and result["schedule"] == "M12 budget"
    assert result["healthy_payments_applied"] == "2/2"
    assert result["healthy_ever_unhealthy"] is False
    assert result["healthy_worst_staleness_s"] < result["stale_after_s"]
    assert result["min_read_spacing_s"] >= 1.4             # never faster than the live pacing
    assert result["overruns"]                               # the slow merchant overran and was continued


# =========================================================================== startup readiness

def test_diagnose_prints_the_per_merchant_table_on_stderr_and_keeps_its_json(three, tmp_path, capsys):
    from app.live import main
    config, _ = three
    public = public_config(tmp_path, config)
    with patch("app.live.secret_file") as secret:
        assert main(["diagnose", "--config", str(public)]) == 0
        secret.assert_not_called()
    captured = capsys.readouterr()
    report = json.loads(captured.out)
    assert report["mode"] == "testnet-demo" and WALLET_B not in captured.out
    lines = [line.split("\t") for line in captured.err.splitlines() if line[:1].isdigit()]
    assert [(r[0], r[1], r[2], r[3], r[4]) for r in lines] == [
        ("1", "active", "audited", "eligible", "present"), ("2", "active", "audited", "eligible", "present"),
        ("3", "active", "audited", "eligible", "present")]
    assert WALLET_B not in captured.err and "till_mk_" not in captured.err


def test_diagnose_explains_unverified_suspended_missing_and_unmigrated_databases(tmp_path, capsys):
    from app.live import main
    from app.orders import OrderEngine
    config = unverified_seller_one(tmp_path)
    public = public_config(tmp_path, config)
    assert main(["diagnose", "--config", str(public)]) == 0
    err = capsys.readouterr().err
    assert "1\tactive\tunverified\tNOT WATCHED\tpresent" in err and "simulated, not audited" in err
    with OrderEngine(config.database_path) as engine:
        engine.set_merchant_status(1, "suspended")
    assert main(["diagnose", "--config", str(public)]) == 0
    assert "\tsuspended\t" in capsys.readouterr().err
    missing = tmp_path / "missing"
    missing.mkdir()
    assert main(["diagnose", "--config", str(public_config(missing, live_config_for(missing)))]) == 0
    assert "no database at the configured path" in capsys.readouterr().err
    from test_m9_schema_v6 import build_legacy
    old = tmp_path / "old"
    old.mkdir()
    old_config = live_config_for(old)
    build_legacy(Path(old_config.database_path), 4)
    assert main(["diagnose", "--config", str(public_config(old, old_config))]) == 0
    assert "schema v4; this binary needs v7" in capsys.readouterr().err


def test_serve_prints_the_startup_table_before_listening(three, tmp_path, capsys):
    from app.live import main
    config, _ = three
    public = public_config(tmp_path, config)
    token, hook = tmp_path / "token", tmp_path / "hook"
    for path, value in ((token, "fixture-not-a-real-token"), (hook, "fixture-webhook-secret-not-a-live-value-12")):
        path.write_text(value)
        os.chmod(path, 0o600)
    with patch("uvicorn.run") as served:
        assert main(["serve", "--config", str(public), "--authorize-live-services", "--telegram-token-file",
                     str(token), "--webhook-secret-file", str(hook)]) == 0
        served.assert_called_once()
    err = capsys.readouterr().err
    assert "MERCHANT READINESS at startup" in err
    assert err.count("\tactive\taudited\teligible\tpresent\t") == 3
    assert "fixture-not-a-real-token" not in err
