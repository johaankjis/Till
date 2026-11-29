"""Offline multi-merchant watcher benchmark (M12, docs/88 §3.B).

Run from ``backend/``::

    python tools/watcher_bench.py            # 1, 3, 5, 10 merchants; healthy / slow / failing provider
    python tools/watcher_bench.py --json     # the same, machine-readable

Everything is offline and synthetic: temporary SQLite files, SYNTHETIC receiving accounts (never real
wallets), fabricated transactions (``watcher.MockChainClient`` rows) and the in-memory Telegram mock. No
network, credentials, keys or transfers.

What runs is the REAL testnet-demo composition: every merchant is provisioned through
``provision.provision_testnet_database`` / ``plan_merchant`` + ``provision_merchant`` (audited
``empty_account`` boundaries), and ``main.Runtime`` polls them with its real watchers, shared provider
pacing, per-merchant checkpoints and cycle scheduling. Only time is scaled: provider pacing (1.5 s),
simulated read latency, the slow provider's per-read delay, the cycle budget and the poll interval are all
multiplied by ``--scale`` (default 0.1), and the Runtime's monotonic clock is divided by it, so every
reported number is in REAL-TIME-EQUIVALENT seconds (what a live deployment would see).

Scenarios per merchant count:

* ``healthy``: every provider read takes ``--latency`` (0.2 s).
* ``slow``: the LAST merchant's reads each take ``--slow`` (20 s, the live per-request bound).
* ``failing``: the LAST merchant's reads fail immediately (provider outage).

``--baseline`` adds the M11 schedule (no cycle budget: every merchant is awaited in turn) for the slow
scenario, to show the starvation the budget prevents.

Reported per run: the cycle durations (median / max), the worst staleness of the healthy merchants
(seconds since their last verified poll, sampled continuously), the slow/failing merchant's staleness,
whether any healthy merchant was ever reported non-healthy (staleness above ``stale_after``), the number
of provider reads and the smallest observed spacing between two read starts (never below the pacing).
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import statistics
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
if str(BACKEND) not in sys.path:
    sys.path.insert(0, str(BACKEND))

from app import boundary, main as main_module, provision  # noqa: E402
from app.config import AppConfig  # noqa: E402
from app.payments import _encode_test_only  # noqa: E402
from app.telegram import MockTelegramTransport  # noqa: E402
from app.watcher import MockChainClient, WatcherNetworkError  # noqa: E402

PACING = 1.5            # ToncenterClient.watcher_min_interval (live)
POLL_INTERVAL = 5.0     # a conservative live poll interval (stale_after = 3 * 5 + 15 = 30 s)
GRAM = 1_000_000_000


def account(index: int) -> str:
    """A SYNTHETIC raw receiving account (never a real wallet)."""
    return "0:" + hashlib.sha256(f"till-m12-bench-merchant-{index}".encode()).hexdigest()


class BenchChain:
    """Offline provider over fabricated per-account histories, with scaled latency and pacing."""

    simulated = True
    history_provider = "till-m12-bench-synthetic"
    history_endpoint = "bench:offline-synthetic"
    provisioning_min_interval = 0.0

    def __init__(self, scale: float, latency: float) -> None:
        self._client = MockChainClient()
        self.scale = scale
        self.watcher_min_interval = PACING * scale
        self.latency = latency * scale
        self.slow: dict[str, float] = {}
        self.failing: set[str] = set()
        self.active = False
        self.starts: list[tuple[float, str]] = []
        self._lock = threading.Lock()

    def _read(self, account_id: str, fn, *args):
        if self.active:
            with self._lock:
                self.starts.append((time.monotonic(), account_id))
            time.sleep(self.slow.get(account_id, self.latency))
            if account_id in self.failing:
                raise WatcherNetworkError("synthetic provider outage", category="unavailable", status=503)
        return fn(*args)

    def fetch_page(self, account_id, limit=20, end_lt=None):
        return self._read(account_id, self._client.fetch_page, account_id, limit, end_lt)

    def fetch_page_ascending(self, account_id, start_lt, end_lt, limit=20):
        return self._read(account_id, self._client.fetch_page_ascending, account_id, start_lt, end_lt, limit)

    def fetch_account_state(self, account_id):
        return self._read(account_id, self._client.fetch_account_state, account_id)

    def pay(self, account_id: str, amount: int, comment: str) -> None:
        self._client.append_payment(account_id, amount, comment)


def build(directory: Path, count: int, chain: BenchChain, poll_interval: float = POLL_INTERVAL) -> AppConfig:
    """Provision ``count`` audited testnet merchants on a new database (real operator code paths)."""
    clock = lambda: datetime.now(timezone.utc)  # noqa: E731
    config = AppConfig(mode="testnet-demo", database_path=str(directory / "bench.db"),
                       public_base_url="https://bench.invalid", allowed_origins=("https://bench.invalid",),
                       receiver_address=_encode_test_only(account(1)), receiver_owned=True,
                       poll_interval=poll_interval)
    confirm = boundary.capture_boundary(chain, account(1), clock=clock).confirmation
    provision.provision_testnet_database(config, chain, confirm, clock=clock)
    for index in range(2, count + 1):
        plan = provision.plan_merchant(config, chain, f"Bench Merchant {index}", account(index), "UTC", clock=clock)
        provision.provision_merchant(config, chain, f"Bench Merchant {index}", account(index), "UTC",
                                     plan["confirmation"], clock=clock)
    return config


async def run_scenario(config: AppConfig, chain: BenchChain, count: int, scenario: str, *, scale: float,
                       cycles: int, budget: float | None) -> dict:
    scaled = lambda: time.monotonic() / scale  # noqa: E731  (real-time-equivalent seconds)
    previous_budget = main_module.MERCHANT_POLL_BUDGET
    main_module.MERCHANT_POLL_BUDGET = None if budget is None else budget * scale
    rt = main_module.Runtime(config, chain_client=chain, telegram_transport=MockTelegramTransport(), monotonic=scaled)
    try:
        sids = sorted(rt.watches)
        assert len(sids) == count and not rt.refused, (sids, rt.refused)
        for sid in sids:  # one open order and one matching SYNTHETIC payment per merchant
            rt.engine.upsert_customer(sid, 9000 + sid, 9000 + sid, f"bench{sid}")
            order = rt.engine.create_order(sid, 9000 + sid, f"bench{sid}", GRAM, f"bench-draft-{sid}")
            chain.pay(account(sid), GRAM, order["code"])
        odd = sids[-1] if scenario != "healthy" else None
        if scenario == "slow":
            chain.slow[account(odd)] = 20.0 * scale
        elif scenario == "failing":
            chain.failing.add(account(odd))
        chain.starts.clear()
        chain.active = True
        stale_after = rt.policy.stale_after
        worst = {sid: 0.0 for sid in sids}
        unhealthy_samples = {sid: 0 for sid in sids}
        samples = 0
        stop = asyncio.Event()

        never = set(sids)
        run_start = scaled()

        async def sampler():
            nonlocal samples
            while not stop.is_set():
                now = scaled()
                samples += 1
                for sid in sids:
                    watch = rt.watches.get(sid)
                    last = None if watch is None else watch.last_success_at
                    if last is not None:
                        never.discard(sid)
                    # A merchant never verified during the run is stale since the run started.
                    worst[sid] = max(worst[sid], now - (run_start if last is None else last))
                    if rt.watcher_status_for(sid) != "healthy":
                        unhealthy_samples[sid] += 1
                await asyncio.sleep(0.25 * scale)

        durations = []
        task = None
        for index in range(cycles):
            start = scaled()
            ok = await rt.cycle()
            durations.append(scaled() - start)
            if index == 0:
                task = asyncio.create_task(sampler())  # staleness counts from the first verified poll
            await asyncio.sleep(rt.policy.record(ok) * scale)
        stop.set()
        if task is not None:
            await task
        chain.active = False
        starts = sorted(t for t, _ in chain.starts)
        gaps = [(b - a) / scale for a, b in zip(starts, starts[1:])]
        healthy = [sid for sid in sids if sid != odd]
        paid = sum(1 for sid in healthy
                   if rt.engine.list_payments(sid) and rt.engine.list_payments(sid)[0]["classification"] == "allocated")
        return {
            "merchants": count, "scenario": scenario, "schedule": "M11 serial" if budget is None else "M12 budget",
            "cycles": cycles,
            "cycle_median_s": round(statistics.median(durations), 2), "cycle_max_s": round(max(durations), 2),
            "healthy_worst_staleness_s": round(max((worst[s] for s in healthy), default=0.0), 2),
            "odd_merchant_staleness_s": None if odd is None else round(worst[odd], 2),
            "odd_merchant_never_verified": None if odd is None else odd in never,
            "stale_after_s": stale_after,
            "healthy_ever_unhealthy": any(unhealthy_samples[s] for s in healthy),
            "healthy_payments_applied": f"{paid}/{len(healthy)}",
            "provider_reads": len(starts),
            "min_read_spacing_s": round(min(gaps), 2) if gaps else None,
            "overruns": {sid: rt.watches[sid].overruns for sid in sids if rt.watches[sid].overruns},
        }
    finally:
        chain.active = False
        chain.slow.clear()
        chain.failing.clear()
        await rt.shutdown()
        main_module.MERCHANT_POLL_BUDGET = previous_budget


def bench(counts, scenarios, *, scale, cycles, latency, baseline, poll_interval=POLL_INTERVAL) -> list[dict]:
    results = []
    for count in counts:
        for scenario in scenarios:
            schedules = [main_module.MERCHANT_POLL_BUDGET]
            if baseline and scenario == "slow" and count > 1:
                schedules.append(None)
            for budget in schedules:
                with tempfile.TemporaryDirectory(prefix="till-m12-bench-") as tmp:
                    chain = BenchChain(scale, latency)
                    config = build(Path(tmp), count, chain, poll_interval)
                    results.append(asyncio.run(run_scenario(config, chain, count, scenario, scale=scale,
                                                            cycles=cycles, budget=budget)))
    return results


def table(results: list[dict]) -> str:
    head = ("merchants", "scenario", "schedule", "cycle med/max s", "healthy worst stale s", "odd stale s",
            "stale_after", "healthy ever unhealthy", "paid", "reads", "min spacing s")
    rows = [head]
    for r in results:
        rows.append((str(r["merchants"]), r["scenario"], r["schedule"], f"{r['cycle_median_s']}/{r['cycle_max_s']}",
                     str(r["healthy_worst_staleness_s"]), "-" if r["odd_merchant_staleness_s"] is None
                     else str(r["odd_merchant_staleness_s"]) + (" (never ok)" if r["odd_merchant_never_verified"]
                                                                else ""), str(r["stale_after_s"]),
                     "YES" if r["healthy_ever_unhealthy"] else "no", r["healthy_payments_applied"],
                     str(r["provider_reads"]), str(r["min_read_spacing_s"])))
    widths = [max(len(row[i]) for row in rows) for i in range(len(head))]
    return "\n".join("  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row)) for row in rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--merchants", default="1,3,5,10", help="comma-separated merchant counts")
    parser.add_argument("--scenarios", default="healthy,slow,failing")
    parser.add_argument("--scale", type=float, default=0.1, help="time scale (0 < scale <= 1); results are real-time-equivalent")
    parser.add_argument("--cycles", type=int, default=5)
    parser.add_argument("--latency", type=float, default=0.2, help="normal provider read latency, seconds")
    parser.add_argument("--baseline", action="store_true", help="also run the slow scenario without the cycle budget")
    parser.add_argument("--poll-interval", type=float, default=POLL_INTERVAL,
                        help="the configured TILL_POLL_INTERVAL (testnet minimum 1 s); stale_after = 3 * it + 15")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    if not 0 < args.scale <= 1 or args.cycles < 2:
        parser.error("--scale must be in (0, 1] and --cycles at least 2")
    counts = [int(c) for c in args.merchants.split(",")]
    scenarios = [s for s in args.scenarios.split(",") if s]
    if any(s not in ("healthy", "slow", "failing") for s in scenarios) or any(c < 1 or c > 50 for c in counts):
        parser.error("unknown scenario or merchant count out of 1..50")
    import logging
    logging.getLogger("till.runtime").setLevel(logging.ERROR)
    results = bench(counts, scenarios, scale=args.scale, cycles=args.cycles, latency=args.latency,
                    baseline=args.baseline, poll_interval=args.poll_interval)
    if args.json:
        print(json.dumps(results, indent=2))
    else:
        print(f"Till M12 offline watcher benchmark (synthetic; scale {args.scale}; real-time-equivalent seconds; "
              f"pacing {PACING} s; poll interval {args.poll_interval} s; cycle budget "
              f"{main_module.MERCHANT_POLL_BUDGET} s)")
        print(table(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
