"""M13 B-1 (docs/91 §2.1): the shared provider pacer spaces REAL request starts, not reservations.

Cause of the M12 Mac reading (`min_read_spacing_s` 1.37 < 1.40 at scale 0.03): ``ProviderPacer.reserve``
handed out time slots in advance. A caller that woke from its wait late (GIL hand-off, OS scheduling) started
its request at slot + d while the next caller started on time at slot + spacing, so two real starts were
spacing - d apart. The same was possible in production (d of a few milliseconds on a 1.5 s spacing).
``ProviderPacer.begin`` now commits the start under the lock at the moment it really happens and makes a late
caller wait again. The M12 completion rule is unchanged: a slot reserved after a read completed is spaced from
that completion (a slot reserved earlier is not re-spaced by it; start-to-start spacing still holds).

Everything is offline: fake clocks, in-memory callables, no provider, no network.
"""
from __future__ import annotations

import random
import threading
import time

import pytest

from app.watcher import ProviderPacer, Watcher, WatcherRateLimited

SPACING = 1.5   # ToncenterClient.watcher_min_interval (live)
EPS = 1e-9


class FakeTime:
    """A deterministic monotonic clock; ``sleep`` advances it (plus an optional late wake-up)."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start
        self.oversleep = 0.0

    def clock(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> bool:
        self.now += max(0.0, seconds) + self.oversleep
        return False


class RecordingPacer(ProviderPacer):
    """The production pacer, recording every committed start (test instrumentation only)."""

    def __init__(self, **kw) -> None:
        super().__init__(**kw)
        self.committed: list[float] = []

    def begin(self, spacing: float) -> float:
        wait = super().begin(spacing)
        if wait <= 0:
            self.committed.append(self._last_start)
        return wait


def gaps(starts):
    starts = sorted(starts)
    return [b - a for a, b in zip(starts, starts[1:])]


def bare_watcher(pacer, *, sleep, clock, interval=SPACING) -> Watcher:
    """A Watcher used only for its paced ``_read`` (no engine call is made)."""
    return Watcher(object(), object(), min_request_interval=interval, sleep=sleep, pacing_monotonic=clock,
                   monotonic=clock, pacer=pacer)


# ----------------------------------------------------------------------------- deterministic clock

def test_a_late_wake_up_waits_again_instead_of_starting_closer_than_the_spacing():
    t = FakeTime()
    pacer = RecordingPacer(clock=t.clock)
    assert pacer.reserve(SPACING) == 0.0          # A: slot now
    assert pacer.reserve(SPACING) == SPACING      # B: slot now + 1.5
    t.now += 0.004                                 # A is scheduled 4 ms late (the M12 Mac reading)
    assert pacer.begin(SPACING) == 0.0            # A really starts at +0.004
    t.now = 1000.0 + SPACING                       # B wakes on time for its reserved slot ...
    assert pacer.begin(SPACING) == pytest.approx(0.004)   # ... and is told to wait for A's REAL start
    assert pacer.rewaits == 1 and pacer.committed == [1000.004]
    t.now += 0.004
    assert pacer.begin(SPACING) == 0.0
    assert min(gaps(pacer.committed)) >= SPACING - EPS


def test_the_old_reservation_alone_let_real_starts_come_closer_than_the_spacing():
    """Evidence of the cause: the slots ``reserve`` returns are spaced, the real starts were not."""
    t = FakeTime()
    pacer = ProviderPacer(clock=t.clock)
    slot_a = t.now + pacer.reserve(SPACING)
    slot_b = t.now + pacer.reserve(SPACING)
    real_a, real_b = slot_a + 0.004, slot_b        # A woke 4 ms late, B on time
    assert slot_b - slot_a == SPACING and real_b - real_a == pytest.approx(1.496)


def test_completions_keep_their_m12_effect_and_never_shorten_start_spacing():
    t = FakeTime()
    pacer = RecordingPacer(clock=t.clock)
    assert pacer.reserve(SPACING) == 0.0 and pacer.begin(SPACING) == 0.0      # A starts at 0
    assert pacer.reserve(SPACING) == SPACING                                   # B reserved 1.5 before A ends
    t.now += 1.4
    pacer.completed()                                                          # A's read ends at 1.4
    assert pacer.reserve(SPACING) == pytest.approx(1.6)  # C, reserved after it: max(B + 1.5, end + 1.5) = 3.0
    t.now += 0.1
    assert pacer.begin(SPACING) == 0.0                   # B starts on its slot (M12 behaviour, unchanged)
    t.now += 1.4
    assert pacer.begin(SPACING) == pytest.approx(0.1)    # C woke early for its slot: waits again
    t.now += 0.1
    assert pacer.begin(SPACING) == 0.0
    assert min(gaps(pacer.committed)) >= SPACING - EPS


def test_unpaced_clients_never_wait_and_the_m12_reservation_contract_is_unchanged():
    t = FakeTime()
    pacer = ProviderPacer(clock=t.clock)
    for _ in range(3):
        assert pacer.reserve(0) == 0.0 and pacer.begin(0) == 0.0
    assert pacer.rewaits == 0


def test_watchers_on_a_deterministic_clock_with_late_wake_ups_start_reads_at_least_the_spacing_apart():
    """Interleave three watchers' paced reads step by step; every sleep wakes 30 ms late."""
    t = FakeTime()
    t.oversleep = 0.03
    pacer = RecordingPacer(clock=t.clock)
    observed = []
    watchers = [bare_watcher(pacer, sleep=t.sleep, clock=t.clock) for _ in range(3)]
    for _ in range(10):
        for w in watchers:
            w._read(lambda: observed.append(t.now))
    assert len(observed) == 30
    assert min(gaps(observed)) >= SPACING - EPS
    assert min(gaps(pacer.committed)) >= SPACING - EPS


# ----------------------------------------------------------------------------- HTTP 429

def test_a_429_retry_starts_its_backoff_after_the_rejected_read_and_keeps_the_shared_spacing():
    t = FakeTime()
    pacer = RecordingPacer(clock=t.clock)
    w = bare_watcher(pacer, sleep=t.sleep, clock=t.clock)
    other = bare_watcher(pacer, sleep=t.sleep, clock=t.clock)
    attempts = []

    def limited():
        attempts.append(t.now)
        t.now += 0.2                                  # the rejected request takes 200 ms
        if len(attempts) == 1:
            raise WatcherRateLimited("testnet HTTP 429 (rate limited)", retry_after=3.0)
        return "page"

    assert w._read(limited) == "page"
    assert w.rate_limited == 1 and len(attempts) == 2
    assert attempts[1] - (attempts[0] + 0.2) >= 3.0 - EPS     # Retry-After honoured from the 429 response
    other._read(lambda: None)                                 # another merchant still keeps the spacing
    assert min(gaps(pacer.committed)) >= SPACING - EPS


def test_a_429_without_retry_after_uses_the_bounded_backoff_and_never_starts_early():
    t = FakeTime()
    t.oversleep = 0.01
    pacer = RecordingPacer(clock=t.clock)
    w = bare_watcher(pacer, sleep=t.sleep, clock=t.clock)
    attempts = []

    def limited():
        attempts.append(t.now)
        t.now += 0.05
        if len(attempts) < 3:
            raise WatcherRateLimited("testnet HTTP 429 (rate limited)")
        return "ok"

    assert w._read(limited) == "ok"
    ends = [a + 0.05 for a in attempts]
    assert attempts[1] - ends[0] >= 2.0 - EPS and attempts[2] - ends[1] >= 4.0 - EPS   # 2 s, then 4 s
    assert min(gaps(pacer.committed)) >= SPACING - EPS


# ----------------------------------------------------------------------------- multi-thread stress

SCALE = 0.03                       # the M12 benchmark scale: 1.5 s pacing = 45 ms real


def _stress(reads_per_thread: int, threads: int, *, burners: int, seed: int):
    """Real threads, real time, GIL contention from CPU-bound threads and random late wake-ups.

    Returns (committed starts, observed request starts) in SCALED seconds."""
    rng = random.Random(seed)
    pacer = RecordingPacer(clock=lambda: time.monotonic() / SCALE)
    stop_burn = threading.Event()
    observed = []
    lock = threading.Lock()

    def burn():
        x = 0
        while not stop_burn.is_set():
            x += 1

    def late_sleep(seconds):     # wake up 0 to 8 ms (real) late: 0 to 0.27 s scaled
        time.sleep(seconds * SCALE + rng.random() * 0.008)
        return False

    def request():
        with lock:
            observed.append(time.monotonic() / SCALE)
        time.sleep(rng.random() * 0.03)   # in-flight read: 0 to 1 s scaled, outside the pacer

    def worker():
        w = bare_watcher(pacer, sleep=late_sleep, clock=lambda: time.monotonic() / SCALE)
        for _ in range(reads_per_thread):
            w._read(request)

    burn_threads = [threading.Thread(target=burn, daemon=True) for _ in range(burners)]
    for b in burn_threads:
        b.start()
    try:
        ts = [threading.Thread(target=worker) for _ in range(threads)]
        for th in ts:
            th.start()
        for th in ts:
            th.join(60)
            assert not th.is_alive()
    finally:
        stop_burn.set()
        for b in burn_threads:
            b.join(5)
    return pacer, observed


def test_threads_under_gil_contention_and_late_wake_ups_commit_starts_at_least_the_spacing_apart():
    # One CPU-bound thread is enough GIL contention to delay wake-ups (more only slows the run down).
    pacer, observed = _stress(reads_per_thread=10, threads=4, burners=1, seed=13)
    assert len(pacer.committed) == len(observed) == 40
    # The guarantee: committed starts (taken under the pacer lock, at the real start) are >= 1.5 s apart.
    assert min(gaps(pacer.committed)) >= SPACING - EPS
    # The requests themselves start right after the commit: the remaining jitter is the few bytecodes between
    # the lock release and the request's first line (well under the M12 benchmark's 0.1 s scaled tolerance).
    assert min(gaps(observed)) >= 1.4
    assert pacer.rewaits > 0      # late wake-ups really happened and were absorbed
