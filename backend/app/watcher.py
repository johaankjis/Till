"""Read-only TON testnet watcher: bounded Toncenter client, offline mock chain, checkpoint-recovery poller.

Contract: docs/15-milestone-2-contracts.md (adapter/watcher sections) and
docs/05-payment-flow.md ("Watcher and recovery"). Handoff notes for the manager
(reported; no shared types were changed):

* :class:`Watcher` never provisions a checkpoint. A missing checkpoint
  (``get_checkpoint`` -> None) is an error and never a silent reset to the
  latest head. The manager provisions the initial boundary (null/null for the
  explicit empty mock history, the captured head for production).
* ``poll_once()`` never raises: any failure lands in ``.status == "error"`` and
  ``.last_error`` and leaves the ledger and checkpoint untouched. Milestone
  6B (docs/34-35): it passes the complete raw window, oldest first, with the
  head captured before pagination started, to exactly one
  ``engine.commit_verified_history_batch`` call. The engine re-validates the
  whole manifest and every record against approved profiles; the watcher no
  longer classifies or skips records and never uses ``process_batch``.
  Continuity failures are recorded via ``record_history_observation``.
  It returns a small summary dict (compatible extension, reported).
* Compatible constructor extension (reported): keyword-only ``clock`` callable
  returning a timezone-aware UTC ``datetime`` for deterministic tests,
  mirroring the engine contract.
* :class:`ToncenterClient` is hard-pinned to the verified testnet v3 endpoint:
  redirects are refused before following, page size and response size are
  bounded, and credentials are only ever constructor-injected (``api_key``)
  and sent as a header; nothing is discovered from the environment.
* :class:`MockChainClient` fabricates clearly labelled simulation records
  only; it performs no network access and no signing.
* Milestone 4 compatible additions (reported; no existing behaviour
  changed): :class:`WatcherAccessRefused` distinguishes an anonymous-access
  refusal (HTTP 401/403) from other bounded network failures for read-only
  diagnostics, ``row_identity`` exposes one record's ``(tx_hash_hex, lt)``
  without I/O, and ``inspect_history_window`` runs the watcher's per-row and
  continuity verification over a supplied window with no engine access. The
  per-row verification moved from a private method to a module function;
  public watcher behaviour is unchanged.
* Milestone 6A compatible additions (reported): ``ToncenterClient`` arms a
  total per-request deadline (``total_timeout``, default twice the per-op
  ``timeout``, at most 60 s) that shuts the socket down from a timer thread,
  so a trickling response cannot hold a polling thread indefinitely.
  ``Watcher`` accepts keyword-only ``max_poll_seconds`` and ``monotonic`` and
  exposes ``request_stop()``: both are checked only between pages, before any
  engine write, and fail closed exactly like any other collection failure
  (ledger and checkpoint untouched). Defaults preserve previous behaviour.
* Milestone 6D-R2 (docs/42, compatible additions): clients may expose
  ``fetch_account_state(account)`` (validated ``(hash_hex, lt)`` or None for a
  never-used account; ``GET /api/v3/accountStates``) and
  ``fetch_page_ascending(account, start_lt, end_lt, limit)`` (inclusive bounds,
  oldest first). When the client offers the account state (always for the live
  Runtime and the mock chain), every poll compares the verified account head S
  with the listing head H: S == H proceeds as before; equal LT with a different
  hash latches ``head_conflict``; S older than the checkpoint fails closed with
  ``checkpoint_ahead_of_head``; S older than H is the transient
  ``account_state_stale``; S newer than H runs the bounded, anchored forward
  scan from the stored checkpoint to exactly S and hands the verified rows to the
  unchanged ``commit_verified_history_batch``. Listing/forward-scan lag reports
  the non-healthy, non-latching status ``provider_lagging``. Every read is
  spaced by the client's ``watcher_min_interval`` and HTTP 429 is retried a
  bounded number of times, never sooner than Retry-After.
"""

from __future__ import annotations

import base64
import binascii
import copy
from datetime import datetime, timezone
import hashlib
import http.client
import json
import math
import re
import socket
import threading
import time
from urllib.parse import urlencode, urlsplit

from app import history, payments
from app.contracts import Checkpoint, DomainError, EnginePort

_DECIMAL = re.compile(r"[0-9]{1,40}")
_ZERO_HASH = "0" * 64
_ZERO_PREDECESSOR = base64.b64encode(b"\x00" * 32).decode("ascii")


def _utc(clock) -> str:
    moment = clock()
    return moment.isoformat().replace("+00:00", "Z")


class WatcherError(RuntimeError):
    """Watcher failure carrying a redacted, seller-safe message."""


class WatcherNetworkError(WatcherError):
    """Bounded network/transport failure while reading testnet data.

    ``category`` (M6D reliability patch, compatible extension) classifies the
    failure without exposing provider bodies: ``http`` (with ``status``),
    ``timeout``, ``transport``, ``invalid_response``, ``request`` or None.
    """

    def __init__(self, message: str, *, category: str | None = None, status: int | None = None) -> None:
        super().__init__(message)
        self.category = category
        self.status = status


class WatcherRateLimited(WatcherNetworkError):
    """HTTP 429 from the fixed testnet endpoint.

    ``retry_after`` is the provider's bounded Retry-After in seconds, or None
    when absent/invalid. Ordinary watcher polling treats it exactly like any
    other transient network failure (it is a WatcherNetworkError).
    """

    def __init__(self, message: str, *, retry_after: float | None = None) -> None:
        super().__init__(message, category="rate_limited", status=429)
        self.retry_after = retry_after


RETRY_AFTER_MAX_SECONDS = 86_400


def parse_retry_after(value: object, now: datetime | None = None) -> float | None:
    """Parse an HTTP Retry-After value (delta-seconds or HTTP-date) to seconds.

    Returns None for a missing, oversized or malformed value; never raises.
    """
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text or len(text) > 64:
        return None
    if text.isascii() and text.isdigit():
        seconds = int(text)
        return float(seconds) if seconds <= RETRY_AFTER_MAX_SECONDS else None
    try:
        from email.utils import parsedate_to_datetime
        when = parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError, OverflowError):
        return None
    if when is None or when.tzinfo is None:
        return None
    current = now if now is not None else datetime.now(timezone.utc)
    seconds = (when - current).total_seconds()
    if not math.isfinite(seconds) or seconds > RETRY_AFTER_MAX_SECONDS:
        return None
    return max(0.0, seconds)


class WatcherHistoryError(WatcherError):
    """Collected history failed continuity verification (reason code retained).

    ``lagging`` (M6D-R2) marks a provider whose listing has not yet caught up with
    the verified account head: the poll reports ``provider_lagging`` (transient,
    non-healthy, never latched) instead of ``error``.
    """

    def __init__(self, message: str, reason_code: str, *, lagging: bool = False) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.lagging = lagging


class WatcherHeadConflict(history.HistoryIntegrityError):
    """Two provider views disagree about the record at one logical time (``head_conflict``).

    A history-integrity failure: not a WatcherError, so runtime supervision latches it.
    """

    def __init__(self, message: str) -> None:
        super().__init__(message, reason_code="head_conflict")


class WatcherAccessRefused(WatcherNetworkError):
    """The fixed testnet endpoint refused anonymous access (HTTP 401/403).

    Read-only diagnostics treat this distinctly from transport failures: the
    endpoint was reached and refused anonymous use, and authenticated use
    requires separate operator authorization (never attempted here).
    """


def _hash_hex(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("transaction hash must be a base64 string")
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("transaction hash is not valid base64") from None
    if len(decoded) != 32:
        raise ValueError("expected a 256-bit transaction hash")
    return decoded.hex()


def _lt(value: object) -> int:
    if isinstance(value, bool):
        raise ValueError("logical time must be a decimal string")
    if isinstance(value, int):
        if not 0 <= value <= 2**64 - 1:
            raise ValueError("logical time out of bounds")
        return value
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        raise ValueError("logical time must be a decimal string")
    number = int(value)
    if number > 2**64 - 1:
        raise ValueError("logical time out of bounds")
    return number


_CANONICAL_LT = re.compile(r"0|[1-9][0-9]{0,19}")


def parse_account_state(payload: object, account: str) -> tuple[str, str] | None:
    """Validate a v3 ``accountStates`` response for exactly ``account`` (M6D-R2).

    Returns the account head ``(tx_hash_hex, lt)``, or None for a never-used
    account (both ``last_transaction_lt`` and ``last_transaction_hash`` null).
    Exactly one account matching the canonical address is required; both head
    fields must be present, strictly typed (canonical decimal string LT within
    uint64, base64 256-bit hash) and either both set or both null. Anything else
    raises a sanitized :class:`WatcherNetworkError` (``invalid_response``).
    """
    def invalid(reason: str) -> WatcherNetworkError:
        return WatcherNetworkError(f"account state response is invalid: {reason}", category="invalid_response")

    canonical = payments.canonical_address(account)
    if not isinstance(payload, dict) or not isinstance(payload.get("accounts"), list):
        raise invalid("no account list")
    accounts = payload["accounts"]
    if len(accounts) != 1 or not isinstance(accounts[0], dict):
        raise invalid("expected exactly one account")
    state = accounts[0]
    address = state.get("address")
    try:
        if not isinstance(address, str) or payments.canonical_address(address) != canonical:
            raise invalid("reports a different account")
    except DomainError:
        raise invalid("reports an invalid account") from None
    if "last_transaction_lt" not in state or "last_transaction_hash" not in state:
        raise invalid("head fields are missing")
    lt, tx_hash = state["last_transaction_lt"], state["last_transaction_hash"]
    if lt is None and tx_hash is None:
        return None
    if lt is None or tx_hash is None:
        raise invalid("head hash and logical time must both be set or both be null")
    if not isinstance(lt, str) or not _CANONICAL_LT.fullmatch(lt) or int(lt) > 2**64 - 1 or lt == "0":
        raise invalid("head logical time is not a canonical decimal string")
    try:
        return _hash_hex(tx_hash), lt
    except ValueError:
        raise invalid("head hash is not a 256-bit base64 hash") from None


def _row_identity(row: dict) -> tuple[str, str]:
    """Return (hash_hex, lt) for a raw v3 record; raises ValueError if malformed."""
    return _hash_hex(row["hash"]), str(_lt(row["lt"]))


def _row_predecessor(row: dict) -> tuple[str, str]:
    return _hash_hex(row["prev_trans_hash"]), str(_lt(row["prev_trans_lt"]))


def row_identity(row: dict) -> tuple[str, str]:
    """Public read-only accessor: ``(tx_hash_hex, lt)`` for one raw v3 record.

    Raises the same :class:`ValueError` as the watcher's internal checks for
    malformed identity fields. Diagnostic use only (authorized live checks);
    it performs no I/O.
    """
    try:
        return _row_identity(row)
    except (ValueError, KeyError, TypeError):
        raise ValueError("malformed transaction identity") from None


def _verify_row(row: object, address: str) -> None:
    """Verify one fetched record against the watched account (no I/O)."""
    if not isinstance(row, dict):
        raise WatcherError("malformed transaction record in fetched history")
    row_account = row.get("account")
    try:
        if not isinstance(row_account, str) or payments.canonical_address(row_account) != address:
            raise WatcherError("fetched record reports a different account")
        _row_identity(row)
        _row_predecessor(row)
    except DomainError:
        raise WatcherError("fetched record reports an invalid account") from None
    except (ValueError, KeyError, TypeError):
        # Missing/ill-typed identity fields classify as malformed instead of
        # escaping as an unredacted internal error (docs/19: runtime errors
        # remain redacted).
        raise WatcherError("malformed transaction identity in fetched history") from None


def inspect_history_window(rows: object, address: str) -> list[str]:
    """Read-only watcher-view verification of a fetched history window.

    Applies the same per-row and in-window continuity checks the watcher
    applies while collecting history: account match, well-formed
    identity/predecessor fields, duplicate identities, strictly descending
    logical time and predecessor links between adjacent rows. Returns
    redacted problem descriptions; an empty list means the window is shaped
    exactly as the watcher requires. Purely a diagnostic: it performs no
    network access and has no engine, ledger or checkpoint access, so it can
    never write, allocate, advance or reset anything.
    """
    if not isinstance(rows, list):
        return ["history window is not a list"]
    try:
        canonical = payments.canonical_address(address)
    except DomainError:
        return ["receiver address is invalid"]
    problems: list[str] = []
    seen: set[tuple[str, str]] = set()
    identities: list[tuple[str, str] | None] = []
    for row in rows:
        try:
            _verify_row(row, canonical)
        except WatcherError as exc:
            problems.append(str(exc))
            identities.append(None)
            continue
        identity = _row_identity(row)
        if identity in seen:
            problems.append("duplicate transaction identity in the window")
        seen.add(identity)
        identities.append(identity)
    for index in range(len(rows) - 1):
        newer_id, older_id = identities[index], identities[index + 1]
        if newer_id is None or older_id is None:
            continue
        if _row_predecessor(rows[index]) != older_id \
                or _lt(rows[index]["lt"]) <= _lt(rows[index + 1]["lt"]):
            problems.append("account chain link mismatch inside the window")
    return problems


class ToncenterClient:
    """Anonymous, bounded, read-only client for the fixed testnet v3 endpoint.

    The endpoint is a class constant: there is no way to point this client at
    a mainnet or custom host. Redirects are refused before any ``Location``
    is followed, ``limit`` is explicit (1..20), the response is size-bounded
    and every request has a bounded timeout. No credential discovery: an
    optional ``api_key`` is constructor-injected for future authorized use and
    sent as the ``X-API-Key`` header only.
    """

    ENDPOINT = "https://testnet.toncenter.com/api/v3/transactions"
    ACCOUNT_STATES_ENDPOINT = "https://testnet.toncenter.com/api/v3/accountStates"
    history_provider = "toncenter-testnet-v3"
    history_endpoint = ENDPOINT
    # Minimum spacing between provisioning history/head requests (anonymous
    # Toncenter rate limit; M6D reliability patch).
    provisioning_min_interval = 1.5
    # M6D-R2: every watcher read (listing, account state, forward pages) is spaced
    # by the same anonymous-rate-limit interval.
    watcher_min_interval = provisioning_min_interval

    def __init__(self, *, timeout: float = 10.0, max_response_bytes: int = 8_000_000,
                 api_key: str | None = None, total_timeout: float | None = None) -> None:
        if isinstance(timeout, bool) or not isinstance(timeout, (int, float)) or not math.isfinite(timeout) or not 0 < timeout <= 30:
            raise ValueError("timeout must be a positive number")
        if total_timeout is None:
            total_timeout = 2 * float(timeout)
        if isinstance(total_timeout, bool) or not isinstance(total_timeout, (int, float)) \
                or not math.isfinite(total_timeout) or not timeout <= total_timeout <= 60:
            raise ValueError("total_timeout must be between timeout and 60 seconds")
        self._total_timeout = float(total_timeout)
        if isinstance(max_response_bytes, bool) or not isinstance(max_response_bytes, int) \
                or max_response_bytes <= 0:
            raise ValueError("max_response_bytes must be a positive integer")
        self._timeout = float(timeout)
        self._max_response = max_response_bytes
        self._api_key = api_key

    def fetch_page(self, account: str, limit: int = 20, end_lt: int | str | None = None) -> list[dict]:
        """Return one descending account page (newest first) from the fixed endpoint.

        ``end_lt`` is inclusive, matching the verified probe pagination.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise WatcherNetworkError("limit must be an integer between 1 and 20", category="request")
        canonical = payments.canonical_address(account)
        params = {"account": canonical, "limit": str(limit), "sort": "desc"}
        if end_lt is not None:
            try:
                params["end_lt"] = str(_lt(end_lt))
            except ValueError as exc:
                raise WatcherNetworkError(f"invalid end_lt: {exc}", category="request") from None
        return self._transactions(params)

    def fetch_page_ascending(self, account: str, start_lt: int | str, end_lt: int | str,
                             limit: int = 20) -> list[dict]:
        """Return one ascending page (oldest first) with inclusive ``start_lt``/``end_lt`` (M6D-R2).

        Genuine evidence (docs/42 §2): ``sort=asc&start_lt=<checkpoint lt>`` returns the
        checkpoint record itself first, then its successors.
        """
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise WatcherNetworkError("limit must be an integer between 1 and 20", category="request")
        canonical = payments.canonical_address(account)
        try:
            start, end = _lt(start_lt), _lt(end_lt)
        except ValueError as exc:
            raise WatcherNetworkError(f"invalid logical-time bound: {exc}", category="request") from None
        if start > end:
            raise WatcherNetworkError("start_lt must not exceed end_lt", category="request")
        return self._transactions({"account": canonical, "start_lt": str(start), "end_lt": str(end),
                                   "limit": str(limit), "sort": "asc"})

    def fetch_account_state(self, account: str) -> tuple[str, str] | None:
        """Validated account head from ``GET /api/v3/accountStates`` (M6D-R2), see
        :func:`parse_account_state`. Bounded, size-limited and redirect-refusing exactly
        like :meth:`fetch_page`."""
        canonical = payments.canonical_address(account)
        parsed = self._get_json(self.ACCOUNT_STATES_ENDPOINT, {"address": canonical, "include_boc": "false"})
        return parse_account_state(parsed, canonical)

    def _transactions(self, params: dict[str, str]) -> list[dict]:
        parsed = self._get_json(self.ENDPOINT, params)
        if not isinstance(parsed, dict) or not isinstance(parsed.get("transactions"), list):
            raise WatcherNetworkError("response payload is not a transaction list", category="invalid_response")
        return parsed["transactions"]

    def _get_json(self, endpoint: str, params: dict[str, str]) -> object:
        """One bounded GET against a fixed testnet v3 endpoint; strict JSON or a sanitized error."""
        target = urlsplit(endpoint)
        headers: dict[str, str] = {}
        if self._api_key is not None:
            headers["X-API-Key"] = str(self._api_key)
        connection = http.client.HTTPSConnection(target.hostname, timeout=self._timeout)
        expired = threading.Event()

        def _expire() -> None:
            # Per-operation socket timeouts do not bound a trickling response;
            # shutting the socket down unblocks the reading thread promptly.
            expired.set()
            sock = getattr(connection, "sock", None)
            if sock is not None:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except (OSError, AttributeError, TypeError):
                    pass

        watchdog = threading.Timer(self._total_timeout, _expire)
        watchdog.daemon = True
        watchdog.start()
        try:
            connection.request("GET", target.path + "?" + urlencode(params), headers=headers)
            response = connection.getresponse()
            if 300 <= response.status < 400:
                raise WatcherNetworkError("redirect rejected before following Location", category="http",
                                          status=response.status)
            if response.status in (401, 403):
                raise WatcherAccessRefused(
                    f"HTTP {response.status}: anonymous testnet access unavailable; "
                    "credential use requires separate authorization",
                    category="access_refused", status=response.status,
                )
            if response.status == 429:
                raise WatcherRateLimited("testnet HTTP 429 (rate limited)",
                                         retry_after=parse_retry_after(response.getheader("Retry-After")))
            if response.status != 200:
                raise WatcherNetworkError(f"testnet HTTP {response.status}", category="http",
                                          status=response.status)
            body = response.read(self._max_response + 1)
            if len(body) > self._max_response:
                raise WatcherNetworkError("response exceeds the size bound", category="invalid_response")
            try:
                # Duplicate keys / non-finite constants rejected; exact numbers only.
                parsed = history.strict_json_loads(body)
            except history.EvidenceError:
                raise WatcherNetworkError("response is not valid strict JSON", category="invalid_response") from None
            if expired.is_set():
                raise WatcherNetworkError("testnet request exceeded its total deadline", category="timeout")
            return parsed
        except WatcherNetworkError:
            raise
        except (http.client.HTTPException, OSError, ValueError) as exc:
            if expired.is_set():
                raise WatcherNetworkError("testnet request exceeded its total deadline", category="timeout") from None
            category = "timeout" if isinstance(exc, (socket.timeout, TimeoutError)) else "transport"
            raise WatcherNetworkError(f"testnet request failed: {type(exc).__name__}", category=category) from None
        finally:
            watchdog.cancel()
            connection.close()


class ProviderPacer:
    """M12 (docs/88 §3.B): ONE read pacing shared by every watcher that reads from one provider.

    The docs/42 §3 spacing is per watcher: it spaces one merchant's reads. With several merchants on one
    provider, a merchant's first read used to follow the previous merchant's last read immediately. A
    shared pacer keeps every request START at least ``spacing`` seconds after the previous request's
    start and after the latest completed read, across all watchers and threads, so N merchants never read
    faster than one client may. Only the slot is reserved under the lock: a slow in-flight read does not
    hold the pacer, so it cannot block the other merchants' reads. Thread-safe.

    M13 (docs/91 B-1): a reservation only orders the callers. A caller can wake from its wait late (GIL
    hand-off, OS scheduling), so a slot reserved for time T may really start at T + d while the next caller
    starts on time at T + spacing: the two real starts were spacing - d apart. ``begin`` closes that gap: the
    caller commits its start under the lock at the moment it really starts, and is told to wait again if that
    moment is closer than ``spacing`` to the latest committed start or the latest completed read. Only the
    commit is under the lock; the read itself still runs outside it."""

    def __init__(self, *, clock=None) -> None:
        self._lock = threading.Lock()
        self._clock = clock or time.monotonic
        self._mark: float | None = None
        self._last_start: float | None = None   # latest committed real start (begin)
        self._last_done: float | None = None    # latest completed read (completed)
        self.reads = 0
        self.rewaits = 0                         # begin() calls that had to wait again (late wake-ups)
        self.waited = 0.0

    def reserve(self, spacing: float) -> float:
        """Reserve the next request slot; returns how many seconds to wait before starting it."""
        with self._lock:
            now = self._clock()
            if self._mark is None or spacing <= 0:
                start = now
            else:
                start = max(now, self._mark + spacing)
            self._mark = start if self._mark is None else max(self._mark, start)
            self.reads += 1
            self.waited += start - now
            return start - now

    def begin(self, spacing: float) -> float:
        """Commit a request start NOW if it is at least ``spacing`` after the latest committed start and the
        latest completed read; returns 0.0 when committed (start the request immediately), otherwise the
        seconds to wait before calling again (nothing is committed)."""
        with self._lock:
            now = self._clock()
            if spacing > 0:
                earliest = max((t for t in (self._last_start, self._last_done) if t is not None), default=None)
                if earliest is not None and now < earliest + spacing:
                    self.rewaits += 1
                    return earliest + spacing - now
            self._last_start = now
            self._mark = now if self._mark is None else max(self._mark, now)
            return 0.0

    def completed(self) -> None:
        """A read finished (successfully or not): the next start is spaced from now at the earliest."""
        with self._lock:
            now = self._clock()
            self._mark = now if self._mark is None else max(self._mark, now)
            self._last_done = now if self._last_done is None else max(self._last_done, now)


class MockChainClient:
    """Offline fabricated receiving history; no network access and no signing.

    The chain starts empty. ``append_payment`` fabricates an ordinary receiving
    transaction of the narrow supported shape and chains it to the previous
    mock head; every record carries explicit simulation marker fields so it can
    never be mistaken for chain evidence. ``fetch_page`` mirrors
    :class:`ToncenterClient` (descending, inclusive ``end_lt``, explicit
    bounded limit).
    """

    simulated = True
    history_provider = "till-mock-chain"
    history_endpoint = "mock:till-mock-chain"
    _LT_BASE = 100_000_000_000_000

    def __init__(self) -> None:
        self._chains: dict[str, list[dict]] = {}
        self._lt_next: dict[str, int] = {}

    @staticmethod
    def _sender() -> str:
        return "0:" + hashlib.sha256(b"till-mock-customer-wallet").hexdigest()

    @staticmethod
    def _b64_hash(label: str) -> str:
        return base64.b64encode(hashlib.sha256(label.encode()).digest()).decode("ascii")

    def history(self, account: str) -> list[dict]:
        """Return the full fabricated history for an account, oldest first (test support)."""
        return copy.deepcopy(self._chains.get(payments.canonical_address(account), []))

    def append_payment(self, account: str, amount_nano: int, comment: str | None,
                       chain_time: int | None = None, *,
                       mutate=None) -> dict:
        """Fabricate one clearly labelled ordinary receiving transaction.

        The record chains to the previous mock head (or to the verified zero
        predecessor for the first record) and carries full fake metadata that
        supports the normalizer. ``mutate`` is a test hook applied before the
        record is stored, e.g. to fabricate an unsupported phase.
        """
        canonical = payments.canonical_address(account)
        if isinstance(amount_nano, bool) or not isinstance(amount_nano, int):
            raise ValueError("amount_nano must be an integer")
        if not 0 < amount_nano <= payments.NANO_MAX:
            raise ValueError("amount_nano out of the positive 64-bit range")
        if comment is not None and not isinstance(comment, str):
            raise ValueError("comment must be a string or None")
        if chain_time is not None and (isinstance(chain_time, bool) or not isinstance(chain_time, int)):
            raise ValueError("chain_time must be an integer unix timestamp or None")
        chain = self._chains.setdefault(canonical, [])
        lt = self._lt_next.get(canonical, self._LT_BASE) + 1
        self._lt_next[canonical] = lt
        previous = chain[-1] if chain else None
        tx = {
            "mock": True,
            "mock_provenance": "fabricated by watcher.MockChainClient; simulation data, not chain evidence",
            "account": canonical,
            "hash": self._b64_hash(f"till-mock:{canonical}:{lt}"),
            "lt": str(lt),
            "now": chain_time if chain_time is not None else int(time.time()),
            "prev_trans_hash": previous["hash"] if previous else _ZERO_PREDECESSOR,
            "prev_trans_lt": previous["lt"] if previous else "0",
            "description": {
                "type": "ord",
                "aborted": False,
                "destroyed": False,
                "credit_first": False,
                "credit_ph": {"credit": str(amount_nano)},
                "compute_ph": {"skipped": False, "success": True},
                "action": {"success": True, "valid": True, "no_funds": False},
            },
            "in_msg": {
                "hash": self._b64_hash(f"till-mock-msg:{canonical}:{lt}"),
                "source": self._sender(),
                "destination": canonical,
                "value": str(amount_nano),
                "value_extra_currencies": {},
                "fwd_fee": "44446",
                "ihr_fee": "0",
                "created_lt": str(lt),
                "created_at": chain_time if chain_time is not None else 0,
                "opcode": "0x00000000" if comment is not None else None,
                "decoded_opcode": "text_comment" if comment is not None else None,
                "bounce": True,
                "bounced": False,
                "import_fee": None,
                "message_content": {
                    "hash": self._b64_hash(f"till-mock-body:{canonical}:{lt}"),
                    "decoded": (
                        {"@type": "text_comment", "comment": comment, "type": "text_comment"}
                        if comment is not None
                        else {"@type": "empty_cell"}
                    ),
                },
                "init_state": None,
            },
            "finality": "finalized",
            "emulated": False,
        }
        if mutate is not None:
            mutate(tx)
        chain.append(tx)
        return copy.deepcopy(tx)

    def fetch_page(self, account: str, limit: int = 20, end_lt: int | str | None = None) -> list[dict]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit must be an integer between 1 and 20")
        canonical = payments.canonical_address(account)
        rows = self._chains.get(canonical, [])
        if end_lt is not None:
            bound = _lt(end_lt)
            rows = [row for row in rows if _lt(row["lt"]) <= bound]
        ordered = sorted(rows, key=lambda row: _lt(row["lt"]), reverse=True)
        return copy.deepcopy(ordered[:limit])

    def fetch_page_ascending(self, account: str, start_lt: int | str, end_lt: int | str,
                             limit: int = 20) -> list[dict]:
        """Oldest-first page with inclusive bounds, mirroring :class:`ToncenterClient` (M6D-R2)."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit must be an integer between 1 and 20")
        canonical = payments.canonical_address(account)
        low, high = _lt(start_lt), _lt(end_lt)
        rows = [row for row in self._chains.get(canonical, []) if low <= _lt(row["lt"]) <= high]
        return copy.deepcopy(sorted(rows, key=lambda row: _lt(row["lt"]))[:limit])

    def fetch_account_state(self, account: str) -> tuple[str, str] | None:
        """The fabricated chain's head, consistent with :meth:`fetch_page` (M6D-R2)."""
        rows = self._chains.get(payments.canonical_address(account), [])
        if not rows:
            return None
        return _row_identity(max(rows, key=lambda row: _lt(row["lt"])))


#: Watcher statuses (M6D-R2 adds the transient, non-healthy ``provider_lagging``).
STATUS_HEALTHY = "healthy"
STATUS_CATCHING_UP = "catching_up"
STATUS_ERROR = "error"
STATUS_PROVIDER_LAGGING = "provider_lagging"

#: Bounded HTTP 429 policy for watcher reads (M6D-R2). Stricter than provisioning:
#: one poll never waits more than WATCHER_RATE_LIMIT_TOTAL_WAIT on 429 backoff and
#: never sleeps past its poll deadline or a stop request.
WATCHER_RATE_LIMIT_MAX_RETRIES = 2
WATCHER_RATE_LIMIT_BASE_WAIT = 2.0
WATCHER_RATE_LIMIT_MAX_WAIT = 10.0
WATCHER_RATE_LIMIT_TOTAL_WAIT = 15.0
FORWARD_SCAN_PROVIDER_SUFFIX = ".forward-scan"


class Watcher:
    """Predecessor-bounded checkpoint-recovery poller for one seller account.

    ``poll_once`` fetches the fixed head once, then pages backward with
    inclusive ``end_lt`` to the stored checkpoint (or, for the explicit
    null/null empty-history checkpoint, to the verified zero predecessor),
    verifying every hash/LT/account link on the way. The complete window is
    committed oldest first with one ``engine.commit_verified_history_batch``
    call that atomically advances the checkpoint to the captured head. Any
    blocked record (including zero/null-value records without an approved
    non-credit profile), gap, bound exhaustion or network failure leaves the
    ledger and checkpoint untouched and reports ``status == "error"``.

    M6D-R2 (docs/42): with account-head verification (``verify_account_head``;
    automatic when the client offers ``fetch_account_state``) the listing head is
    compared with the verified account head and ``healthy`` is reported only when
    the committed (or no-op) head equals it; a lagging listing is recovered by the
    anchored forward scan or reported as ``provider_lagging``.
    """

    def __init__(self, engine: EnginePort, client, seller_id: int = 1,
                 page_size: int = 20, max_pages: int = 100, *, clock=None,
                 max_poll_seconds: float | None = None, monotonic=None,
                 verify_account_head: bool | None = None, min_request_interval: float | None = None,
                 sleep=None, pacing_monotonic=None, pacer: "ProviderPacer | None" = None) -> None:
        if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= 20:
            raise ValueError("page_size must be an integer between 1 and 20")
        if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
            raise ValueError("max_pages must be a positive integer")
        if max_poll_seconds is not None and (isinstance(max_poll_seconds, bool)
                or not isinstance(max_poll_seconds, (int, float))
                or not math.isfinite(max_poll_seconds) or max_poll_seconds <= 0):
            raise ValueError("max_poll_seconds must be a positive finite number")
        if verify_account_head is not None and not isinstance(verify_account_head, bool):
            raise ValueError("verify_account_head must be a boolean or None")
        if min_request_interval is None:
            min_request_interval = getattr(client, "watcher_min_interval", 0.0)
        if isinstance(min_request_interval, bool) or not isinstance(min_request_interval, (int, float)) \
                or not math.isfinite(min_request_interval) or not 0 <= min_request_interval <= 10:
            raise ValueError("min_request_interval must be a finite number of seconds between 0 and 10")
        self._max_poll_seconds = None if max_poll_seconds is None else float(max_poll_seconds)
        self._monotonic = monotonic or time.monotonic
        self._stop = threading.Event()
        self._poll_deadline: float | None = None
        self._engine = engine
        self._client = client
        self._seller_id = seller_id
        self._page_size = page_size
        self._max_pages = max_pages
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        # None = automatic (verify whenever the current client offers the account state);
        # True = required (the live Runtime): a client without it fails closed.
        self._verify_policy = verify_account_head
        # Read pacing (docs/42 §3): spacing measured on its own clock (real time unless
        # injected), interruptible by request_stop().
        self._min_interval = float(min_request_interval)
        self._sleep = sleep if sleep is not None else self._stop.wait
        self._pace_clock = pacing_monotonic or time.monotonic
        self._last_read_end: float | None = None
        # M12: optional pacing shared with the other merchants' watchers of the same provider.
        if pacer is not None and not isinstance(pacer, ProviderPacer):
            raise ValueError("pacer must be a ProviderPacer")
        self._pacer = pacer
        self._rate_waited = 0.0
        self.rate_limited = 0
        self._status = STATUS_CATCHING_UP
        self._last_checked_at: str | None = None
        self._last_error: str | None = None
        self._last_failure: Exception | None = None
        self._last_reason: str | None = None
        self._collected: list = []  # rows fetched by the current poll (audit record on failure)
        self._pages = 0
        self._forward_attempted = False

    @property
    def status(self) -> str:
        return self._status

    @property
    def last_checked_at(self) -> str | None:
        return self._last_checked_at

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def last_failure(self) -> Exception | None:
        """Internal supervision evidence; never included in wire summaries."""
        return self._last_failure

    @property
    def last_reason(self) -> str | None:
        """Stable reason code of the last failed poll (M6D-R2 diagnostics), or None."""
        return self._last_reason

    @property
    def _verify_head(self) -> bool:
        if self._verify_policy is not None:
            return self._verify_policy
        return callable(getattr(self._client, "fetch_account_state", None))

    @property
    def verifies_account_head(self) -> bool:
        return self._verify_head

    def request_stop(self) -> None:
        """Ask an in-flight poll to stop at its next page/commit boundary (thread-safe).

        A stopped poll fails closed before any engine write; it never applies a
        partial batch. Subsequent polls also refuse to start (shutdown only).
        """
        self._stop.set()

    def _check_continue(self) -> None:
        if self._stop.is_set():
            raise WatcherError("poll stopped before completion; checkpoint unchanged")
        if self._poll_deadline is not None and self._monotonic() > self._poll_deadline:
            raise WatcherError("poll deadline exceeded before the stored checkpoint was verified")

    def poll_once(self) -> dict:
        """Run one bounded recovery poll. Never raises; returns a summary dict."""
        summary: dict = {"status": "error", "applied": 0, "skipped": 0, "non_credit": 0,
                         "new_rows": 0, "pages": 0, "checkpoint": None, "error": None}
        self._last_reason = None
        try:
            summary = self._poll()
        except WatcherError as exc:
            self._status = STATUS_PROVIDER_LAGGING if getattr(exc, "lagging", False) else STATUS_ERROR
            self._last_failure = exc
            self._last_error = str(exc)
            self._last_reason = getattr(exc, "reason_code", None)
            summary["status"] = self._status
        except history.HistoryBlocked as exc:
            self._status = "error"
            self._last_failure = exc
            self._last_error = str(exc)
            self._last_reason = exc.reason_code
        except DomainError as exc:
            self._status = "error"
            self._last_failure = exc
            self._last_error = f"engine rejected watcher input: {exc}"
        except history.HistoryIntegrityError as exc:
            self._status = "error"
            self._last_failure = exc  # non-transient: runtime supervision latches it
            self._last_error = f"history integrity conflict: {exc}"
            self._last_reason = exc.reason_code
        except Exception as exc:  # defensive: the scheduler must survive worker bugs
            self._status = "error"
            self._last_failure = exc
            self._last_error = f"unexpected watcher failure: {type(exc).__name__}"
        summary.setdefault("status", self._status)
        summary.setdefault("error", None if self._status == "healthy" else self._last_error)
        if self._status != "healthy":
            summary["error"] = self._last_error
        self._last_checked_at = _utc(self._clock)
        summary["last_checked_at"] = self._last_checked_at
        return summary

    def _source(self, observed_at: str, pages: int, *, forward: bool = False) -> history.HistorySource:
        client = self._client
        simulated = getattr(client, "simulated", False) is True
        provider = getattr(client, "history_provider", None)
        endpoint = getattr(client, "history_endpoint", None)
        if not isinstance(provider, str):
            provider = "unidentified-" + ("simulation" if simulated else "client")
        if not isinstance(endpoint, str):
            endpoint = "unspecified:" + type(client).__name__[:64]
        if forward:
            # docs/42 §4: the committed source records that the anchored forward scan was used.
            provider = provider[:64 - len(FORWARD_SCAN_PROVIDER_SUFFIX)] + FORWARD_SCAN_PROVIDER_SUFFIX
        return history.HistorySource(provider=provider, endpoint=endpoint, simulated=simulated,
                                     fetched_at=observed_at, pages=pages)

    # -- paced provider reads (docs/42 §3) ------------------------------------

    def _space(self, seconds: float) -> None:
        if self._last_read_end is None or seconds <= 0:
            return
        remaining = seconds - (self._pace_clock() - self._last_read_end)
        if remaining > 0:
            self._sleep(remaining)

    def _read(self, fn, *args):
        """One provider read: spaced, 429-aware (bounded, Retry-After honoured), stop/deadline-checked."""
        retries = 0
        spacing = self._min_interval
        while True:
            if self._pacer is None:
                self._space(spacing)
                self._check_continue()
            else:
                wait = self._pacer.reserve(spacing)
                if wait > 0:
                    self._sleep(wait)
                # M13 (docs/91 B-1): commit the real start; a late wake-up waits again instead of
                # starting closer than ``spacing`` to another caller's start or completed read.
                while True:
                    self._check_continue()
                    wait = self._pacer.begin(spacing)
                    if wait <= 0:
                        break
                    self._sleep(wait)
            try:
                return fn(*args)
            except WatcherRateLimited as exc:
                self.rate_limited += 1
                retry_after = exc.retry_after
                if retry_after is not None and retry_after > WATCHER_RATE_LIMIT_MAX_WAIT:
                    raise WatcherRateLimited(
                        f"testnet HTTP 429 (rate limited): provider asked to wait {math.ceil(retry_after)} s, "
                        f"longer than the {WATCHER_RATE_LIMIT_MAX_WAIT:g} s bound; retrying next poll",
                        retry_after=retry_after) from None
                if retries >= WATCHER_RATE_LIMIT_MAX_RETRIES:
                    raise WatcherRateLimited(
                        f"testnet HTTP 429 (rate limited) persisted after {retries + 1} attempts; "
                        "retrying next poll", retry_after=retry_after) from None
                wait = min(WATCHER_RATE_LIMIT_MAX_WAIT,
                           max(self._min_interval, WATCHER_RATE_LIMIT_BASE_WAIT * (2 ** retries),
                               0.0 if retry_after is None else float(retry_after)))
                if self._rate_waited + wait > WATCHER_RATE_LIMIT_TOTAL_WAIT or (
                        self._poll_deadline is not None and self._monotonic() + wait > self._poll_deadline):
                    raise WatcherRateLimited(
                        "testnet HTTP 429 (rate limited): backoff would exceed the poll's wait bound; "
                        "retrying next poll", retry_after=retry_after) from None
                self._rate_waited += wait
                retries += 1
                spacing = wait
            finally:
                self._last_read_end = self._pace_clock()
                if self._pacer is not None:
                    self._pacer.completed()

    def _client_read(self, method: str, *args):
        fn = getattr(self._client, method, None)
        if not callable(fn):
            raise WatcherError(f"chain client does not support {method}; refusing to verify the account head")
        try:
            return self._read(fn, *args)
        except WatcherError:
            raise
        except Exception as exc:
            raise WatcherError(f"chain client failure: {type(exc).__name__}") from None

    def _account_head(self, address: str) -> tuple[str, str] | None:
        state = self._client_read("fetch_account_state", address)
        if state is None:
            return None
        if not (isinstance(state, tuple) and len(state) == 2 and isinstance(state[0], str)
                and isinstance(state[1], str) and re.fullmatch(r"[0-9a-f]{64}", state[0])
                and _CANONICAL_LT.fullmatch(state[1]) and state[1] != "0"):
            raise WatcherNetworkError("chain client returned an invalid account head", category="invalid_response")
        return state

    # -- poll -------------------------------------------------------------

    def _poll(self) -> dict:
        seller = self._engine.get_seller(self._seller_id)
        if not isinstance(seller, dict):
            raise WatcherError("seller record is unavailable")
        if seller.get("network") != "testnet":
            raise WatcherError("seller network is not testnet; refusing to poll")
        address = payments.canonical_address(seller.get("wallet_address"))
        checkpoint = self._engine.get_checkpoint(self._seller_id)
        if checkpoint is None:
            raise WatcherError("checkpoint is not provisioned; refusing to reset to the latest head")
        self._status = "catching_up"
        self._poll_deadline = (None if self._max_poll_seconds is None
                               else self._monotonic() + self._max_poll_seconds)
        self._rate_waited = 0.0
        observed_at = _utc(self._clock)
        self._collected: list = []
        self._pages = 0
        self._forward_attempted = False
        forward = False
        account_head: tuple[str, str] | None = None
        try:
            try:
                rows, pages, head, anchor = self._collect(address, checkpoint)
                listing_failure = None
            except WatcherHistoryError as exc:
                # A listing behind (or without) the stored checkpoint may only be a lagging
                # provider listing: decided by the verified account head below (docs/42 §3).
                if not self._verify_head or exc.reason_code not in ("checkpoint_ahead_of_head", "head_page_empty"):
                    raise
                listing_failure = exc
                rows, pages, head, anchor = [], self._pages, None, None
            if self._verify_head:
                account_head = self._account_head(address)
                plan = self._compare_heads(checkpoint, account_head, head, listing_failure)
                if plan == "forward":
                    rows, pages, anchor = self._forward_scan(address, checkpoint, account_head, rows, pages)
                    head = account_head
                    forward = True
        except (WatcherHistoryError, WatcherHeadConflict) as exc:
            # Retain bounded evidence of the failed window (append-only, deduplicated).
            # An audit failure replaces the error and keeps the watcher blocked.
            self._engine.record_history_observation(
                self._seller_id, checkpoint, exc.reason_code, str(exc), list(self._collected),
                self._source(observed_at, self._pages, forward=self._forward_attempted))
            raise
        self._check_continue()
        summary = {"status": "healthy", "applied": 0, "skipped": 0, "non_credit": 0,
                   "new_rows": len(rows), "pages": pages,
                   "checkpoint": Checkpoint(tx_hash=head[0], tx_lt=head[1]) if head else None, "error": None,
                   "account_head_verified": self._verify_head, "forward_scan": forward}
        if head is not None:
            window = history.HistoryWindow(
                seller_id=self._seller_id, expected=checkpoint,
                head=Checkpoint(tx_hash=head[0], tx_lt=head[1]),
                rows=tuple(rows) if forward else tuple(reversed(rows)),  # oldest first
                source=self._source(observed_at, pages, forward=forward), anchor=anchor,
                check_continue=self._check_continue)
            self._check_continue()
            # The only checkpoint-advancing path: the engine re-validates and commits
            # the complete history atomically (no payment-only fallback).
            result = self._engine.commit_verified_history_batch(window)
            if not isinstance(result, dict) or result.get("status") not in ("committed", "noop", "replay"):
                raise WatcherError("engine did not confirm the history commit")
            summary["applied"] = len(result.get("payments") or [])
            summary["non_credit"] = summary["skipped"] = int(result.get("non_credit") or 0)
        if self._verify_head and head != account_head:
            # Defensive: healthy only when the committed/no-op head is the verified account head.
            raise WatcherHistoryError("committed head differs from the verified account head",
                                      "account_state_stale", lagging=True)
        self._status = "healthy"
        self._last_error = None
        self._last_failure = None
        return summary

    @staticmethod
    def _compare_heads(checkpoint: Checkpoint, state: tuple[str, str] | None, listing: tuple[str, str] | None,
                       listing_failure: WatcherHistoryError | None) -> str:
        """docs/42 §3 state table. Returns ``"listing"`` (S == H) or ``"forward"`` (S newer); raises otherwise."""
        empty = checkpoint.tx_hash is None and checkpoint.tx_lt is None
        cp_lt = None if empty else _lt(checkpoint.tx_lt)
        if listing_failure is not None and cp_lt is not None and (state is None or _lt(state[1]) < cp_lt):
            raise listing_failure  # the account head confirms the listing's own (unchanged) failure
        if state is None:
            if cp_lt is not None:
                raise WatcherHistoryError("account state reports no transactions but a checkpoint is stored",
                                          "checkpoint_ahead_of_head")
            if listing is None and listing_failure is None:
                return "listing"  # never-used account with the explicit null/null checkpoint
            raise WatcherHistoryError("account state is older than the transaction listing",
                                      "account_state_stale", lagging=True)
        state_lt = _lt(state[1])
        if cp_lt is not None:
            if state_lt < cp_lt:
                raise WatcherHistoryError("verified account head is older than the stored checkpoint",
                                          "checkpoint_ahead_of_head")
            if state_lt == cp_lt and state[0] != checkpoint.tx_hash:
                raise WatcherHeadConflict("account state reports a different record at the checkpoint logical time")
        if listing_failure is not None:
            # The listing is behind the stored checkpoint (or empty) while the verified account
            # head is not: S.lt > H.lt. The anchored forward scan re-verifies the checkpoint
            # record and, when S == checkpoint, ends right at that anchor (a verified no-op).
            return "forward"
        if listing is None:
            return "forward"  # empty listing for the null checkpoint, but the account has history
        listing_lt = _lt(listing[1])
        if state_lt == listing_lt:
            if state[0] != listing[0]:
                raise WatcherHeadConflict("account state and transaction listing disagree at the head logical time")
            return "listing"
        if state_lt < listing_lt:
            raise WatcherHistoryError("account state is older than the transaction listing",
                                      "account_state_stale", lagging=True)
        return "forward"

    def _forward_scan(self, address: str, checkpoint: Checkpoint, target: tuple[str, str],
                      listing_rows: list[dict], pages: int) -> tuple[list[dict], int, dict | None]:
        """Anchored ascending scan from the stored checkpoint to exactly ``target`` (docs/42 §4).

        Returns ``(rows_oldest_first, pages, anchor)``. ``start_lt``/``end_lt`` are
        inclusive: the first row of the first page must be the stored checkpoint record
        (the anchor), and each next page must begin with the previous page's last row,
        which is verified and dropped. Every kept row links to its predecessor with a
        strictly increasing logical time, and the scan ends exactly at ``target``.
        """
        empty = checkpoint.tx_hash is None and checkpoint.tx_lt is None
        target_lt = _lt(target[1])
        start = "0" if empty else str(checkpoint.tx_lt)
        previous: tuple[str, str] | None = None
        anchor: dict | None = None
        seen: set[tuple[str, str]] = set()
        if not empty:
            seen.add((str(checkpoint.tx_hash), str(checkpoint.tx_lt)))
        rows: list[dict] = []
        forward_pages = 0
        self._forward_attempted = True
        while True:
            if forward_pages >= self._max_pages:
                raise WatcherHistoryError("page bound exhausted before the verified account head was reached",
                                          "page_bound")
            self._check_continue()
            # Each page repeats the previous page's last row (inclusive start_lt), so it needs >= 2 rows.
            page = self._client_read("fetch_page_ascending", address, start, target[1], max(2, self._page_size))
            forward_pages += 1
            pages += 1
            self._pages = pages
            if not isinstance(page, list):
                raise WatcherError("chain client returned a non-list forward page")
            self._collected.extend(page[: max(0, journal_row_cap() - len(self._collected))])
            if not page:
                raise WatcherHistoryError("forward scan ended before reaching the verified account head",
                                          "continuity_gap", lagging=True)
            for row in page:
                try:
                    _verify_row(row, address)
                except WatcherError as exc:
                    code = "account_mismatch" if "account" in str(exc) else "malformed_identity"
                    raise WatcherHistoryError(str(exc), code) from None
            first = _row_identity(page[0])
            if previous is None:
                if empty:
                    previous = (_ZERO_HASH, "0")
                    index = 0
                else:
                    want = (str(checkpoint.tx_hash), str(checkpoint.tx_lt))
                    if first != want:
                        if _lt(first[1]) == _lt(want[1]):
                            raise WatcherHistoryError(
                                "stored checkpoint conflicts with a different record at the same logical time",
                                "anchor_conflict")
                        raise WatcherHistoryError("forward scan does not begin at the stored checkpoint record",
                                                  "checkpoint_not_found")
                    anchor = page[0]
                    previous = first
                    index = 1
                    if previous == target:
                        # S == stored checkpoint: the refetched anchor is the verified head (no-op).
                        if len(page) != 1:
                            raise WatcherHistoryError("forward scan passed the verified account head",
                                                      "continuity_gap")
                        self._cross_check_listing(listing_rows, rows)
                        return rows, pages, anchor
            else:
                if first != previous:
                    raise WatcherHistoryError("forward page does not begin with the previous page's last record",
                                              "continuity_gap")
                index = 1
            progressed = False
            for position in range(index, len(page)):
                row = page[position]
                identity = _row_identity(row)
                if identity in seen:
                    raise WatcherHistoryError("duplicate transaction identity in the forward scan",
                                              "duplicate_identity")
                seen.add(identity)
                if _row_predecessor(row) != previous or _lt(identity[1]) <= _lt(previous[1]):
                    raise WatcherHistoryError("account chain link mismatch in the forward scan", "continuity_gap")
                if _lt(identity[1]) > target_lt:
                    raise WatcherHistoryError("forward scan passed the verified account head", "continuity_gap")
                if _lt(identity[1]) == target_lt and identity[0] != target[0]:
                    raise WatcherHeadConflict("forward scan reports a different record at the account head logical time")
                rows.append(row)
                previous = identity
                progressed = True
                if identity == target:
                    if position != len(page) - 1:
                        raise WatcherHistoryError("forward scan passed the verified account head", "continuity_gap")
                    self._cross_check_listing(listing_rows, rows)
                    return rows, pages, anchor
            if not progressed:
                raise WatcherHistoryError("forward scan made no progress before the verified account head",
                                          "continuity_gap", lagging=True)
            start = previous[1]

    @staticmethod
    def _cross_check_listing(listing_rows: list[dict], forward_rows: list[dict]) -> None:
        """Every listing record newer than the checkpoint must be the forward-scan record at its LT."""
        by_lt = {_row_identity(row)[1]: _row_identity(row)[0] for row in forward_rows}
        for row in listing_rows:
            tx_hash, lt = _row_identity(row)
            if lt not in by_lt:
                raise WatcherHistoryError("transaction listing reports a record the forward scan lacks",
                                          "continuity_gap")
            if by_lt[lt] != tx_hash:
                raise WatcherHeadConflict("transaction listing and forward scan disagree at one logical time")

    # -- history collection -------------------------------------------------

    def _collect(self, address: str, checkpoint: Checkpoint) -> tuple[list[dict], int, tuple[str, str] | None, dict | None]:
        """Collect the rows strictly newer than the checkpoint, newest first.

        Returns (rows, pages, captured_head, anchor); captured_head is None only
        for a verified empty account with the explicit null/null checkpoint, and
        anchor is the refetched checkpoint record (None for the empty boundary).
        Continuity failures raise :class:`WatcherHistoryError` with a reason code;
        rows fetched so far are kept in ``self._collected`` for the audit record.
        """
        rows: list[dict] = []
        seen: set[tuple[str, str]] = set()
        expected: tuple[str, str] | None = None
        head: tuple[str, str] | None = None
        pages = 0
        empty_checkpoint = checkpoint.tx_hash is None and checkpoint.tx_lt is None
        while True:
            if pages >= self._max_pages:
                raise WatcherHistoryError("page bound exhausted before the stored checkpoint was verified",
                                          "page_bound")
            self._check_continue()
            try:
                page = self._read(self._client.fetch_page,
                                  address, self._page_size, expected[1] if expected else None)
            except WatcherError:
                raise
            except Exception as exc:
                raise WatcherError(f"chain client failure: {type(exc).__name__}") from None
            pages += 1
            self._pages = pages
            if isinstance(page, list):
                self._collected.extend(page[: max(0, journal_row_cap() - len(self._collected))])
            if not page:
                if expected is None:
                    if empty_checkpoint:
                        return [], pages, None, None
                    raise WatcherHistoryError(
                        "account history unavailable: the head page is empty but a checkpoint exists",
                        "head_page_empty")
                raise WatcherHistoryError("history gap: the expected predecessor page is empty", "continuity_gap")
            for row in page:
                try:
                    _verify_row(row, address)
                except WatcherError as exc:
                    code = "account_mismatch" if "account" in str(exc) else "malformed_identity"
                    raise WatcherHistoryError(str(exc), code) from None
                identity = _row_identity(row)
                if identity in seen:
                    raise WatcherHistoryError("duplicate transaction identity in the fetched window",
                                              "duplicate_identity")
                seen.add(identity)
            first = _row_identity(page[0])
            if expected is not None and first != expected:
                raise WatcherHistoryError("history gap: the page does not begin at the expected predecessor",
                                          "continuity_gap")
            if head is None:
                head = first
                if not empty_checkpoint and _lt(first[1]) < _lt(checkpoint.tx_lt):
                    raise WatcherHistoryError("stored checkpoint is newer than the account head",
                                              "checkpoint_ahead_of_head")
            for newer, older in zip(page, page[1:]):
                if _row_predecessor(newer) != _row_identity(older) or _lt(newer["lt"]) <= _lt(older["lt"]):
                    raise WatcherHistoryError("account chain link mismatch inside a page", "continuity_gap")
            rows.extend(page)
            stop, index = self._scan_stop(rows, checkpoint)
            if stop == "checkpoint":
                return rows[:index], pages, head, rows[index]
            if stop == "zero":
                return rows[: index + 1], pages, head, None
            expected = _row_predecessor(page[-1])

    @staticmethod
    def _scan_stop(rows: list[dict], checkpoint: Checkpoint) -> tuple[str, int | None]:
        """Find the stored checkpoint row, or the verified account beginning."""
        empty_checkpoint = checkpoint.tx_hash is None and checkpoint.tx_lt is None
        target: tuple[str, int] | None = None
        if not empty_checkpoint:
            target = (str(checkpoint.tx_hash), _lt(checkpoint.tx_lt))
        for index, row in enumerate(rows):
            identity = _row_identity(row)
            if target is not None:
                if identity[0] == target[0] and _lt(identity[1]) == target[1]:
                    return ("checkpoint", index)
                if _lt(identity[1]) == target[1]:
                    raise WatcherHistoryError(
                        "stored checkpoint conflicts with a different record at the same logical time",
                        "anchor_conflict")
            if _row_predecessor(row) == (_ZERO_HASH, "0"):
                if target is None:
                    return ("zero", index)
                raise WatcherHistoryError("reached the account beginning without finding the stored checkpoint",
                                          "checkpoint_not_found")
        return ("continue", None)


def journal_row_cap() -> int:
    from app.journal import MAX_WINDOW_ROWS
    return MAX_WINDOW_ROWS
