"""Milestone 6A runtime reliability helpers: polling policy, health, single-flight work.

Policy (docs/32 F3/F4/F6), all values in seconds and derived only from the
configured ``poll_interval`` (``base``):

* Polling: one serialized poller. After a verified successful poll the next
  poll waits ``base``. After ``k`` consecutive failed iterations it waits
  ``min(base * 2**k, max(base, BACKOFF_CAP))``; one verified success resets it.
* Health is derived, never assumed. It is ``catching_up`` until the first poll
  completes, ``error`` immediately after any failed poll (no failure grace),
  ``error`` when the supervisor task has died, when an unexpected/storage fault
  has been latched, or when the last verified successful poll is older than
  ``stale_after = STALE_POLLS * base + STALE_ALLOWANCE``. Freshness can only
  make health stricter: it never turns a failed poll healthy.
* ``POLL_DEADLINE`` is checked between pages, during normalization and before
  commit. A live request has a watchdog (watcher.py); an in-flight request or
  uninterruptible resolver can overshoot the poll deadline. Late results cannot
  advance the checkpoint after the deadline is observed.
* Shutdown asks the poll thread to stop and waits up to ``SHUTDOWN_JOIN`` for
  it to finish before the engine may be closed; thread cancellation is not
  thread termination, so the engine is left open (and reported) if the thread
  has not finished.
"""
from __future__ import annotations

import asyncio
import sqlite3


BACKOFF_CAP = 20.0
STALE_POLLS = 3
STALE_ALLOWANCE = 15.0
POLL_DEADLINE = 45.0
SHUTDOWN_JOIN = 25.0
NOTIFY_WAIT = 1.5
SEND_TIMEOUT = 2.0

# WebSocket close codes. 4401 is reserved for actual invalid/expired/revoked
# authorization; transient delivery failures use non-auth codes so the
# companion keeps its stored session and reconnects.
CLOSE_AUTH = 4401
CLOSE_ORIGIN = 4403
CLOSE_TRY_AGAIN = 1013
CLOSE_INTERNAL = 1011
CLOSE_GOING_AWAY = 1001


class PollPolicy:
    """Capped exponential backoff with reset after a verified success."""

    def __init__(self, base: float, *, cap: float = BACKOFF_CAP) -> None:
        self.base = float(base)
        self.cap = max(self.base, float(cap))
        self.failures = 0

    @property
    def stale_after(self) -> float:
        return STALE_POLLS * self.base + STALE_ALLOWANCE

    def record(self, success: bool) -> float:
        """Record one completed iteration and return the delay before the next."""
        if success:
            self.failures = 0
            return self.base
        self.failures += 1
        return min(self.base * (2 ** min(self.failures, 32)), self.cap)


def is_transient(exc: BaseException) -> bool:
    """Recoverable iteration errors; everything else latches a visible fault.

    Only busy/locked SQLite (``OperationalError``) and bounded transport/timeouts are
    retried. Integrity/corruption/closed-storage and unknown runtime errors are
    never treated as transient, so they cannot later appear healthy.
    """
    from .contracts import DomainError
    from .telegram import TelegramError
    from .watcher import WatcherError
    if isinstance(exc, sqlite3.OperationalError):
        code = getattr(exc, "sqlite_errorcode", None)
        if code is not None:
            return (code & 0xff) in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
        # Explicit fallback for test doubles / older Python SQLite wrappers.
        return str(exc).lower() in {
            "database is locked", "database table is locked", "database is busy",
        }
    if isinstance(exc, sqlite3.Error):
        return False
    return isinstance(exc, (asyncio.TimeoutError, OSError, TelegramError, WatcherError, DomainError))


class SingleFlight:
    """Serialize one kind of async work; coalesce requests that arrive mid-run.

    ``request()`` marks work as wanted and starts one drain task if none runs.
    A request made while a run is in progress causes exactly one more run after
    it, so state committed during a slow external call is always re-rendered.
    ``wait(ticket, timeout)`` waits (bounded) for a run that began after the
    ticket was issued; it never cancels the shared drain task.
    """

    def __init__(self, work, *, on_error=None) -> None:
        self._work = work
        self._on_error = on_error
        self._requested = 0
        self._completed = 0
        self._task: asyncio.Task | None = None
        self._changed = asyncio.Event()
        self.runs = 0

    @property
    def task(self) -> asyncio.Task | None:
        return self._task

    def request(self) -> int:
        self._requested += 1
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._drain())
        return self._requested

    async def wait(self, ticket: int, timeout: float) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while self._completed < ticket:
            remaining = deadline - loop.time()
            if remaining <= 0 or self._task is None or self._task.done():
                return self._completed >= ticket
            event = self._changed
            try:
                await asyncio.wait_for(event.wait(), remaining)
            except asyncio.TimeoutError:
                return self._completed >= ticket
        return True

    async def _drain(self) -> None:
        try:
            while self._completed < self._requested:
                target = self._requested
                self.runs += 1
                try:
                    await self._work()
                except asyncio.CancelledError:
                    raise
                except Exception as exc:  # observed, never silently dropped
                    if self._on_error is not None:
                        self._on_error(exc)
                self._completed = target
                self._signal()
        finally:
            self._signal()

    def _signal(self) -> None:
        event, self._changed = self._changed, asyncio.Event()
        event.set()

    async def cancel(self) -> None:
        task = self._task
        if task is not None and not task.done():
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            except Exception:
                pass


class ClientChannel:
    """Ordered, bounded delivery to one authenticated socket.

    Every frame to one socket goes through one lock, and snapshots are built
    inside it immediately before sending, so a socket never receives an older
    committed snapshot after a newer one. The lock is per socket: a slow client
    never holds shared runtime state or delays other clients.
    """

    def __init__(self, socket, seller: int, token: str) -> None:
        self.socket = socket
        self.seller = seller
        self.token = token
        self.lock = asyncio.Lock()

    async def send(self, frame_or_factory, timeout: float | None = None) -> None:
        if timeout is None:
            timeout = SEND_TIMEOUT
        async def deliver():
            async with self.lock:
                frame = frame_or_factory() if callable(frame_or_factory) else frame_or_factory
                await asyncio.wait_for(self.socket.send_json(frame), timeout)
        # The bound covers waiting behind an earlier slow frame plus this send.
        await asyncio.wait_for(deliver(), timeout * 2)
