"""Audited initial provisioning boundary: capture, disclosure, plan digest, verification (M6D).

Approved contract: docs/39-m6d-initial-provisioning-boundary-proposal.md §3-§5;
handoff docs/40. Standard library only. The capture functions perform only the
reads they are handed a client for; everything else is pure. Nothing here
writes a database, calls a profile validator, creates an assessment,
disposition, payment or allocation, or chooses a different head.

Complete history, no truncation
-------------------------------
:func:`capture_boundary` pages backward from the account head (``end_lt``
inclusive, exactly like :class:`app.watcher.Watcher`) until it reaches the
record whose predecessor is the zero identity (64 zero hex digits, LT ``"0"``).
Every page must begin at the expected predecessor; every adjacent pair must link
with strictly decreasing LT; account, identity, duplicate, finality/emulation,
row-size (:data:`app.history.MAX_ROW_BYTES`), aggregate-size
(:data:`app.history.MAX_BATCH_BYTES`), row-count
(:data:`app.journal.MAX_WINDOW_ROWS`), page-count and wall-time bounds are
enforced. Any failure raises :class:`CaptureRefused`; there is no partial or
"recent window" result. An empty head page is an ``empty_account`` capture.
After the walk, an independent head re-read (``limit=1``) must return the same
head (or still nothing).

Plan digest encoding (``till-provision-plan.v1``)
-------------------------------------------------
``plan_digest = SHA-256(till-cjson.v1(plan))`` as lowercase hex, where
``till-cjson.v1`` is :func:`app.history.canonical_bytes` (UTF-8, object keys
sorted, ``,``/``:`` separators, no whitespace, integers as exact decimals,
floats refused) and ``plan`` is exactly::

    {"plan_version": "till-provision-plan.v1",
     "encoding": "till-cjson.v1",
     "network": "testnet",
     "receiver": "<canonical raw workchain:hex, lowercase>",
     "kind": "captured_head" | "empty_account",
     "head": {"tx_hash": "<64 hex>", "tx_lt": "<canonical decimal>"} | null,
     "predecessor_zero_verified": true,
     "rows": [  # oldest first; position 0 links to the zero predecessor
        {"position": 0, "tx_hash": "<64 hex>", "tx_lt": "<decimal>",
         "prev_tx_hash": "<64 hex>", "prev_tx_lt": "<decimal>",
         "raw_sha256": "<64 hex of the row's till-cjson.v1 bytes>", "raw_bytes": <int>}, ...],
     "disclosure": <disclosure, below>}

Capture time, provider and page count are deliberately *not* part of the plan
(they differ between plan and commit); the receiver, head, ordered identities,
per-row canonical SHA-256 and the disclosure are. Any difference in any row's
canonical bytes changes the digest.

Disclosure (``till-pre-boundary-disclosure.v1``)
------------------------------------------------
Observed facts only, from the row itself, never a verdict::

    {"version": "till-pre-boundary-disclosure.v1", "treatment": "pre_till_excluded",
     "row_count": <int>,
     "categories": {<name>: <int count>, ...},   # every name in CATEGORIES, zeros included
     "positive_credit_rows": <int>,
     "positive_credit_nano": "<exact decimal sum>",
     "rows": [{"tx_lt": "<decimal>", "incoming_credit_nano": "<decimal>" | null,
               "categories": [<sorted names>]}, ...]}

A row's observed incoming credit is ``description.credit_ph.credit`` when it is
a canonical decimal string, otherwise ``in_msg.value`` when that is one. It is
never netted against outgoing value, never inferred from balances, and a
positive amount is always disclosed as positive (never ``verified_non_credit``).
Positive pre-boundary credit is informational: not a ledger entry, allocation,
sale or balance claim.

Boundary digest
---------------
``boundary_digest = SHA-256(till-cjson.v1(record))`` over every stored column of
the ``provisioning_boundary`` row except ``id`` and ``boundary_digest`` itself
(see :func:`boundary_record`). Startup re-verification (:func:`verify_database`)
recomputes every evidence SHA-256, the identity chain, the manifest, the
disclosure, the plan digest and the boundary digest from the stored canonical
bytes, and refuses to start on any mismatch.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
import re
import time
from typing import Any, Callable

from . import history, payments
from .contracts import Checkpoint, DomainError

PLAN_VERSION = "till-provision-plan.v1"
DISCLOSURE_VERSION = "till-pre-boundary-disclosure.v1"
BOUNDARY_VERSION = "till-provisioning-boundary.v1"
ENCODING_VERSION = history.ENCODING_VERSION
NETWORK = "testnet"

CAPTURED_HEAD = "captured_head"
EMPTY_ACCOUNT = "empty_account"
SIMULATION_EMPTY = "simulation_empty"
KINDS = (CAPTURED_HEAD, EMPTY_ACCOUNT, SIMULATION_EMPTY)

ZERO_HASH = "0" * 64
ZERO_IDENTITY = (ZERO_HASH, "0")

#: Existing bounds reused unchanged: the watcher's page size/page bound
#: (``Watcher(page_size=20, max_pages=100)``), its per-poll wall-time deadline
#: (``runtime_supervision.POLL_DEADLINE``) and the journal row bound.
DEFAULT_PAGE_SIZE = 20
DEFAULT_MAX_PAGES = 100
DEFAULT_MAX_SECONDS = 45.0  # equals app.runtime_supervision.POLL_DEADLINE (checked in tests)
MAX_ROWS = 10_000  # equals app.journal.MAX_WINDOW_ROWS (checked in tests)

#: Observed-fact categories reported in the disclosure (a row can carry several).
CATEGORIES = (
    "positive_incoming_credit",   # observed incoming credit/value > 0
    "zero_incoming_credit",       # observed incoming credit/value exactly 0
    "incoming_value_not_reported",  # neither credit phase nor inbound value reported
    "incoming_value_unparseable",   # a reported credit/value is not a canonical decimal string
    "credit_value_mismatch",      # credit phase and inbound value both reported and different
    "extra_currencies",           # non-empty inbound extra currencies
    "aborted",                    # description.aborted is true
    "bounce_phase",               # description.bounce present
    "bounced_outgoing",           # an outgoing message flagged bounced
    "external_in_marker",         # inbound message with null source and a reported import_fee
    "outgoing_messages",          # at least one outgoing message
    "no_inbound_message",         # in_msg missing/null
)

_DECIMAL = re.compile(r"0|[1-9][0-9]{0,39}")
_HEX64 = re.compile(r"[0-9a-f]{64}")
_CONFIRM = re.compile(r"(empty|0|[1-9][0-9]{0,19}):([0-9a-f]{64})")


class CaptureRefused(ValueError):
    """History capture or provisioning refused; ``reason_code`` is stable, message is safe."""

    def __init__(self, reason_code: str, message: str) -> None:
        super().__init__(message)
        self.reason_code = reason_code


class BoundaryIntegrityError(RuntimeError):
    """Stored boundary records do not verify (startup must refuse)."""


@dataclass(frozen=True)
class CapturedRow:
    position: int
    tx_hash: str
    tx_lt: str
    prev_tx_hash: str
    prev_tx_lt: str
    raw_text: str
    raw_bytes: int
    raw_sha256: str


@dataclass(frozen=True)
class BoundaryCapture:
    """A complete, verified pre-boundary capture (oldest first)."""

    receiver: str
    kind: str
    head: tuple[str, str] | None
    rows: tuple[CapturedRow, ...]
    disclosure: dict
    plan: dict
    plan_digest: str
    provider: str
    endpoint: str
    captured_at: str
    pages: int

    @property
    def checkpoint(self) -> Checkpoint:
        return Checkpoint(None, None) if self.head is None else Checkpoint(self.head[0], self.head[1])

    @property
    def confirmation(self) -> str:
        """The exact ``--confirm-boundary`` value for this plan."""
        return confirmation(self.head, self.plan_digest)


# ---------------------------------------------------------------------------
# LT helpers (exact; canonical decimal strings)
# ---------------------------------------------------------------------------

def lt_le(a: str, b: str) -> bool:
    """Length-then-lexicographic comparison of canonical decimal strings (as in SQL)."""
    return len(a) < len(b) or (len(a) == len(b) and a <= b)


def lt_lt(a: str, b: str) -> bool:
    return len(a) < len(b) or (len(a) == len(b) and a < b)


def _canonical_decimal(value: object) -> int | None:
    if isinstance(value, str) and _DECIMAL.fullmatch(value):
        return int(value)
    return None


# ---------------------------------------------------------------------------
# Disclosure (observed facts only)
# ---------------------------------------------------------------------------

def row_facts(row: Any) -> tuple[int | None, list[str]]:
    """Return ``(observed incoming credit or None, sorted category names)`` for one row."""
    categories: set[str] = set()
    desc = row.get("description") if isinstance(row, dict) else None
    desc = desc if isinstance(desc, dict) else {}
    msg = row.get("in_msg") if isinstance(row, dict) else None
    credit_raw = None
    credit_ph = desc.get("credit_ph")
    if isinstance(credit_ph, dict) and credit_ph.get("credit") is not None:
        credit_raw = credit_ph.get("credit")
    elif credit_ph is not None and not isinstance(credit_ph, dict):
        categories.add("incoming_value_unparseable")
    value_raw = msg.get("value") if isinstance(msg, dict) else None
    credit = _canonical_decimal(credit_raw)
    value = _canonical_decimal(value_raw)
    if credit_raw is not None and credit is None:
        categories.add("incoming_value_unparseable")
    if value_raw is not None and value is None:
        categories.add("incoming_value_unparseable")
    if credit is not None and value is not None and credit != value:
        categories.add("credit_value_mismatch")
    observed = credit if credit is not None else value
    if observed is None:
        if credit_raw is None and value_raw is None:
            categories.add("incoming_value_not_reported")
    elif observed > 0:
        categories.add("positive_incoming_credit")
    else:
        categories.add("zero_incoming_credit")
    if desc.get("aborted") is True:
        categories.add("aborted")
    if desc.get("bounce") is not None:
        categories.add("bounce_phase")
    if not isinstance(msg, dict):
        categories.add("no_inbound_message")
    else:
        extra = msg.get("value_extra_currencies")
        if extra not in (None, {}):
            categories.add("extra_currencies")
        if msg.get("source") is None and msg.get("import_fee") is not None:
            categories.add("external_in_marker")
    outs = row.get("out_msgs") if isinstance(row, dict) else None
    if isinstance(outs, list) and outs:
        categories.add("outgoing_messages")
        if any(isinstance(o, dict) and o.get("bounced") is True for o in outs):
            categories.add("bounced_outgoing")
    return observed, sorted(categories)


def build_disclosure(rows: list[tuple[str, Any]]) -> dict:
    """``rows`` = ``[(tx_lt, parsed_row), ...]`` oldest first."""
    counts = {name: 0 for name in CATEGORIES}
    per_row = []
    positive_rows = 0
    positive_sum = 0
    for tx_lt, row in rows:
        observed, cats = row_facts(row)
        for name in cats:
            counts[name] += 1
        if observed is not None and observed > 0:
            positive_rows += 1
            positive_sum += observed
        per_row.append({"tx_lt": tx_lt, "incoming_credit_nano": None if observed is None else str(observed),
                        "categories": cats})
    return {"version": DISCLOSURE_VERSION, "treatment": "pre_till_excluded", "row_count": len(rows),
            "categories": counts, "positive_credit_rows": positive_rows,
            "positive_credit_nano": str(positive_sum), "rows": per_row}


# ---------------------------------------------------------------------------
# Plan
# ---------------------------------------------------------------------------

def manifest_rows(rows: tuple[CapturedRow, ...]) -> list[dict]:
    return [{"position": r.position, "tx_hash": r.tx_hash, "tx_lt": r.tx_lt, "prev_tx_hash": r.prev_tx_hash,
             "prev_tx_lt": r.prev_tx_lt, "raw_sha256": r.raw_sha256, "raw_bytes": r.raw_bytes} for r in rows]


def build_plan(receiver: str, kind: str, head: tuple[str, str] | None, rows: tuple[CapturedRow, ...],
               disclosure: dict) -> dict:
    return {
        "plan_version": PLAN_VERSION, "encoding": ENCODING_VERSION, "network": NETWORK, "receiver": receiver,
        "kind": kind, "head": None if head is None else {"tx_hash": head[0], "tx_lt": head[1]},
        "predecessor_zero_verified": True, "rows": manifest_rows(rows), "disclosure": disclosure,
    }


def plan_digest(plan: dict) -> str:
    return history.digest_of(plan)


def confirmation(head: tuple[str, str] | None, digest: str) -> str:
    return f"{'empty' if head is None else head[1]}:{digest}"


def parse_confirmation(value: object) -> tuple[str | None, str]:
    """``'<head_lt>:<plan_digest>'`` (``empty:<digest>`` for an empty account)."""
    match = _CONFIRM.fullmatch(value) if isinstance(value, str) else None
    if match is None:
        raise CaptureRefused("confirmation_invalid",
                             "--confirm-boundary must be <head_lt>:<plan_digest> exactly as printed by provision-plan")
    lt = None if match.group(1) == "empty" else match.group(1)
    return lt, match.group(2)


def capture_from_rows(receiver: str, rows_oldest_first: list[Any], *, provider: str, endpoint: str,
                      captured_at: str, pages: int = 0) -> BoundaryCapture:
    """Build and fully verify a capture from a complete oldest-first window (pure)."""
    try:
        receiver = payments.canonical_address(receiver)
    except DomainError:
        raise CaptureRefused("receiver_invalid", "receiver is not a valid testnet account") from None
    if not isinstance(rows_oldest_first, (list, tuple)):
        raise CaptureRefused("capture_invalid", "captured history is not a list")
    if len(rows_oldest_first) > MAX_ROWS:
        raise CaptureRefused("row_bound", "pre-boundary history exceeds the row bound; no truncation is allowed")
    captured: list[CapturedRow] = []
    parsed: list[tuple[str, Any]] = []
    aggregate = 0
    for position, row in enumerate(rows_oldest_first):
        _verify_capture_row(row, receiver, position)
        try:
            raw = history.canonical_bytes(row)
        except history.EvidenceError:
            raise CaptureRefused("evidence_unencodable",
                                 f"record {position} cannot be retained as canonical evidence") from None
        if len(raw) > history.MAX_ROW_BYTES:
            raise CaptureRefused("evidence_row_too_large", f"record {position} exceeds the evidence row bound")
        aggregate += len(raw)
        if aggregate > history.MAX_BATCH_BYTES:
            raise CaptureRefused("evidence_batch_too_large",
                                 "pre-boundary history exceeds the aggregate evidence bound; no truncation")
        tx_hash, tx_lt = history.row_identity(row)
        prev_hash, prev_lt = history.row_predecessor(row)
        text = raw.decode("utf-8")
        captured.append(CapturedRow(position, tx_hash, tx_lt, prev_hash, prev_lt, text, len(raw),
                                    history.sha256_hex(raw)))
        parsed.append((tx_lt, history.strict_json_loads(text)))
    _verify_chain(captured)
    head = None if not captured else (captured[-1].tx_hash, captured[-1].tx_lt)
    if captured:
        problems = history.window_problems(tuple(rows_oldest_first), receiver, Checkpoint(None, None),
                                           Checkpoint(head[0], head[1]), None)
        if problems:
            code, text = problems[0]
            raise CaptureRefused(code, f"captured history failed continuity verification: {text}")
    kind = CAPTURED_HEAD if captured else EMPTY_ACCOUNT
    disclosure = build_disclosure(parsed)
    plan = build_plan(receiver, kind, head, tuple(captured), disclosure)
    return BoundaryCapture(receiver=receiver, kind=kind, head=head, rows=tuple(captured), disclosure=disclosure,
                           plan=plan, plan_digest=plan_digest(plan), provider=provider, endpoint=endpoint,
                           captured_at=captured_at, pages=pages)


def _verify_capture_row(row: Any, receiver: str, position: int) -> None:
    if not isinstance(row, dict):
        raise CaptureRefused("malformed_identity", f"record {position} is not an object")
    try:
        if payments.canonical_address(row.get("account")) != receiver:
            raise CaptureRefused("account_mismatch", f"record {position} reports a different account")
    except DomainError:
        raise CaptureRefused("account_mismatch", f"record {position} reports an invalid account") from None
    try:
        history.row_identity(row)
        history.row_predecessor(row)
    except ValueError:
        raise CaptureRefused("malformed_identity", f"record {position} has a malformed identity") from None
    if row.get("finality") != "finalized" or row.get("emulated") is not False:
        raise CaptureRefused("non_final_record", f"record {position} is not a finalized, non-emulated record")


def _verify_chain(rows: list[CapturedRow]) -> None:
    hashes: set[str] = set()
    lts: set[str] = set()
    for index, row in enumerate(rows):
        if row.tx_hash in hashes or row.tx_lt in lts:
            raise CaptureRefused("duplicate_identity", f"record {index} duplicates an identity")
        hashes.add(row.tx_hash)
        lts.add(row.tx_lt)
        if index == 0:
            if (row.prev_tx_hash, row.prev_tx_lt) != ZERO_IDENTITY:
                raise CaptureRefused("zero_predecessor_missing",
                                     "oldest captured record does not link to the zero predecessor")
        else:
            previous = rows[index - 1]
            if (row.prev_tx_hash, row.prev_tx_lt) != (previous.tx_hash, previous.tx_lt) \
                    or not lt_lt(previous.tx_lt, row.tx_lt):
                raise CaptureRefused("continuity_gap", f"record {index} does not link to its predecessor")
        if row.tx_hash == ZERO_HASH:
            raise CaptureRefused("malformed_identity", f"record {index} has the zero hash")


# ---------------------------------------------------------------------------
# Capture through a read-only client (bounded, complete, no truncation)
# ---------------------------------------------------------------------------

def _source_ids(client: Any) -> tuple[str, str]:
    return _check_source(getattr(client, "history_provider", None), getattr(client, "history_endpoint", None))


def _check_source(provider: object, endpoint: object) -> tuple[str, str]:
    if not isinstance(provider, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", provider):
        raise CaptureRefused("source_invalid", "history client has no valid provider identity")
    if not isinstance(endpoint, str) or not 1 <= len(endpoint) <= 256 \
            or any(ch in endpoint for ch in "?#@ \t\r\n") or not endpoint.isprintable():
        raise CaptureRefused("source_invalid", "history client endpoint must be a bare URL without credentials")
    return provider, endpoint


# ---------------------------------------------------------------------------
# Provider pacing and bounded HTTP 429 backoff (M6D reliability patch).
#
# Provisioning issues several reads in quick succession (history pages, the
# capture's head re-read and the pre-publish head re-read). The anonymous
# testnet provider rate-limits bursts, so every read through a
# PacedHistoryClient is spaced by the client's ``provisioning_min_interval``
# (1.5 s for ToncenterClient; 0 for offline fixtures unless injected). HTTP 429
# is retried a bounded number of times, never sooner than Retry-After. Rows are
# returned untouched: pacing cannot change evidence, digests or validation,
# and exhaustion fails closed with a stable reason code.
# ---------------------------------------------------------------------------

RATE_LIMIT_MAX_RETRIES = 3        # 4 attempts per read at most
RATE_LIMIT_BASE_WAIT = 2.0        # seconds; doubles per retry (2, 4, 8)
RATE_LIMIT_MAX_WAIT = 20.0        # a single wait (including Retry-After) never exceeds this
RATE_LIMIT_TOTAL_WAIT = 45.0      # cumulative 429 waits across one provisioning run

_sleep = time.sleep          # module-level seams (tests patch these, never the global time module)
_monotonic = time.monotonic

_RERUN = "Nothing was provisioned and the approved boundary is unchanged; re-run the same command later."


def _rate_limited(exc: BaseException) -> bool:
    from .watcher import WatcherRateLimited
    return isinstance(exc, WatcherRateLimited)


class PacedHistoryClient:
    """Provisioning-only reader: request spacing plus bounded 429 backoff."""

    def __init__(self, client: Any, *, min_interval: float | None = None,
                 sleep: Callable[[float], None] | None = None, monotonic: Callable[[], float] | None = None,
                 max_retries: int = RATE_LIMIT_MAX_RETRIES, base_wait: float = RATE_LIMIT_BASE_WAIT,
                 max_wait: float = RATE_LIMIT_MAX_WAIT, total_wait: float = RATE_LIMIT_TOTAL_WAIT) -> None:
        interval = getattr(client, "provisioning_min_interval", 0.0) if min_interval is None else min_interval
        values = (interval, base_wait, max_wait, total_wait)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0
               for v in values) or isinstance(max_retries, bool) or not isinstance(max_retries, int) \
                or max_retries < 0:
            raise ValueError("invalid provider pacing policy")
        self._client = client
        self.history_provider = getattr(client, "history_provider", None)
        self.history_endpoint = getattr(client, "history_endpoint", None)
        self.min_interval = float(interval)
        self._sleep = sleep if sleep is not None else _sleep
        self._monotonic = monotonic if monotonic is not None else _monotonic
        self._max_retries, self._base = max_retries, float(base_wait)
        self._max_wait, self._total = float(max_wait), float(total_wait)
        self._last_end: float | None = None
        self.requests = 0
        self.rate_limited = 0
        self.waited = 0.0

    def _space(self, seconds: float) -> None:
        if self._last_end is None:
            return
        remaining = seconds - (self._monotonic() - self._last_end)
        if remaining > 0:
            self._sleep(remaining)

    def fetch_page(self, account: str, limit: int = 20, end_lt: Any = None) -> list:
        retries = 0
        spacing = self.min_interval
        while True:
            self._space(spacing)
            self.requests += 1
            try:
                return self._client.fetch_page(account, limit, end_lt)
            except Exception as exc:
                if not _rate_limited(exc):
                    raise
                self.rate_limited += 1
                retry_after = getattr(exc, "retry_after", None)
                if retry_after is not None and retry_after > self._max_wait:
                    raise CaptureRefused(
                        "provider_rate_limited",
                        f"Toncenter testnet rate limit (HTTP 429): the provider asked to wait "
                        f"{math.ceil(retry_after)} s, longer than the {self._max_wait:g} s bound. Wait at least "
                        f"that long. {_RERUN}") from None
                if retries >= self._max_retries:
                    raise CaptureRefused(
                        "provider_rate_limited",
                        f"Toncenter testnet rate limit (HTTP 429) persisted after {retries + 1} attempts. Wait a "
                        f"few minutes and make sure no other process is querying the same provider. {_RERUN}") \
                        from None
                wait = min(self._max_wait, max(self.min_interval, self._base * (2 ** retries),
                                               0.0 if retry_after is None else float(retry_after)))
                if self.waited + wait > self._total:
                    raise CaptureRefused(
                        "provider_rate_limited",
                        f"Toncenter testnet rate limit (HTTP 429): backoff would exceed the {self._total:g} s "
                        f"total bound. Wait a few minutes. {_RERUN}") from None
                self.waited += wait
                retries += 1
                spacing = wait
            finally:
                self._last_end = self._monotonic()


def paced(client: Any, **policy: Any) -> PacedHistoryClient:
    """Wrap ``client`` once; an existing PacedHistoryClient is reused (shared spacing state)."""
    if isinstance(client, PacedHistoryClient):
        if policy:
            raise ValueError("client is already paced")
        return client
    return PacedHistoryClient(client, **policy)


def _provider_refusal(exc: BaseException) -> CaptureRefused:
    """Stable reason code and safe, actionable text; never provider bodies, URLs or credentials."""
    from .watcher import WatcherNetworkError
    category = getattr(exc, "category", None) if isinstance(exc, WatcherNetworkError) else None
    status = getattr(exc, "status", None)
    if category == "rate_limited":
        return CaptureRefused("provider_rate_limited", f"Toncenter testnet rate limit (HTTP 429). {_RERUN}")
    if category == "access_refused":
        return CaptureRefused("provider_access_refused",
                              f"Toncenter testnet refused anonymous access (HTTP {status}). Using an API key "
                              "requires separate credential approval. Nothing was provisioned.")
    if category == "timeout":
        return CaptureRefused("provider_timeout",
                              f"Toncenter testnet request timed out. Check host network and DNS. {_RERUN}")
    if category == "http" and isinstance(status, int) and 500 <= status <= 599:
        return CaptureRefused("provider_unavailable",
                              f"Toncenter testnet is unavailable (HTTP {status}). {_RERUN}")
    if category == "http" and isinstance(status, int):
        return CaptureRefused("provider_http_error",
                              f"Toncenter testnet returned unexpected HTTP {status}. {_RERUN}")
    if category == "invalid_response":
        return CaptureRefused("provider_invalid_response",
                              f"Toncenter testnet returned an unusable response ({exc}). {_RERUN}")
    if category == "transport":
        return CaptureRefused("provider_unreachable",
                              f"Toncenter testnet could not be reached ({exc}). Check host network, DNS and TLS. "
                              f"{_RERUN}")
    return CaptureRefused("provider_unavailable", f"history read failed: {type(exc).__name__}. {_RERUN}")


def _fetch(client: Any, receiver: str, limit: int, end_lt: str | None) -> list:
    try:
        page = client.fetch_page(receiver, limit, end_lt)
    except CaptureRefused:
        raise
    except Exception as exc:
        raise _provider_refusal(exc) from None
    if not isinstance(page, list):
        raise CaptureRefused("capture_invalid", "history page is not a list")
    return page


def reread_head(client: Any, receiver: str) -> tuple[str, str] | None:
    """Independent single-row head read: the newest identity, or None for an empty account."""
    page = _fetch(paced(client), receiver, 1, None)
    if not page:
        return None
    if len(page) != 1:
        raise CaptureRefused("capture_invalid", "head re-read returned more than one record")
    _verify_capture_row(page[0], receiver, 0)
    return history.row_identity(page[0])


def capture_boundary(client: Any, receiver: str, *, clock: Callable[[], Any], page_size: int = DEFAULT_PAGE_SIZE,
                     max_pages: int = DEFAULT_MAX_PAGES, max_seconds: float = DEFAULT_MAX_SECONDS,
                     monotonic: Callable[[], float] = time.monotonic) -> BoundaryCapture:
    """Capture the complete account history to the zero predecessor, then re-read the head."""
    try:
        receiver = payments.canonical_address(receiver)
    except DomainError:
        raise CaptureRefused("receiver_invalid", "receiver is not a valid testnet account") from None
    if isinstance(page_size, bool) or not isinstance(page_size, int) or not 1 <= page_size <= 20:
        raise CaptureRefused("capture_invalid", "page size must be 1..20")
    provider, endpoint = _source_ids(client)
    client = paced(client)  # spacing/429 backoff shared with the caller's later head re-read
    deadline = monotonic() + float(max_seconds)
    newest_first: list = []
    seen_hash: set[str] = set()
    seen_lt: set[str] = set()
    expected: tuple[str, str] | None = None
    pages = 0
    while True:
        if pages >= max_pages:
            raise CaptureRefused("page_bound", "page bound reached before the zero predecessor; no truncation")
        if monotonic() > deadline:
            raise CaptureRefused("time_bound", "capture time bound reached before the zero predecessor")
        page = _fetch(client, receiver, page_size, None if expected is None else expected[1])
        pages += 1
        if not page:
            if expected is None:
                break  # empty account
            raise CaptureRefused("continuity_gap", "the expected predecessor page is empty")
        for offset, row in enumerate(page):
            _verify_capture_row(row, receiver, len(newest_first) + offset)
            tx_hash, tx_lt = history.row_identity(row)
            if tx_hash in seen_hash or tx_lt in seen_lt:
                raise CaptureRefused("duplicate_identity", "duplicate transaction identity in the captured window")
            seen_hash.add(tx_hash)
            seen_lt.add(tx_lt)
        if expected is not None and history.row_identity(page[0]) != expected:
            raise CaptureRefused("continuity_gap", "a page does not begin at the expected predecessor")
        for newer, older in zip(page, page[1:]):
            if history.row_predecessor(newer) != history.row_identity(older) \
                    or not lt_lt(history.row_identity(older)[1], history.row_identity(newer)[1]):
                raise CaptureRefused("continuity_gap", "account chain link mismatch inside a page")
        zero_at = None
        for index, row in enumerate(page):
            if history.row_predecessor(row) == ZERO_IDENTITY:
                zero_at = index
                break
        if zero_at is not None:
            if zero_at != len(page) - 1:
                raise CaptureRefused("continuity_gap", "records reported older than the account's first record")
            newest_first.extend(page)
            break
        newest_first.extend(page)
        if len(newest_first) > MAX_ROWS:
            raise CaptureRefused("row_bound", "pre-boundary history exceeds the row bound; no truncation")
        expected = history.row_predecessor(page[-1])
    if len(newest_first) > MAX_ROWS:
        raise CaptureRefused("row_bound", "pre-boundary history exceeds the row bound; no truncation")
    from .watcher import inspect_history_window
    problems = inspect_history_window(list(newest_first), receiver)
    if problems:
        raise CaptureRefused("continuity_gap", f"captured history failed verification: {problems[0]}")
    captured_at = history_ts(clock)
    capture = capture_from_rows(receiver, list(reversed(newest_first)), provider=provider, endpoint=endpoint,
                                captured_at=captured_at, pages=pages)
    if monotonic() > deadline:
        raise CaptureRefused("time_bound", "capture time bound reached")
    if reread_head(client, receiver) != capture.head:
        raise CaptureRefused("head_moved", "account head changed during capture; run provision-plan again")
    return capture


def history_ts(clock: Callable[[], Any]) -> str:
    from . import db
    return db.format_ts(clock())


# ---------------------------------------------------------------------------
# Stored-record construction and verification (shared by engine and startup)
# ---------------------------------------------------------------------------

def boundary_record(*, seller_id: int, receiver: str, kind: str, head: tuple[str, str] | None,
                    row_count: int, manifest_json: str, manifest_sha256: str, disclosure_json: str,
                    positive_credit_rows: int, positive_credit_nano: str, provider: str | None,
                    endpoint: str | None, captured_at: str | None, committed_at: str, plan_digest_: str | None,
                    source_version: str, schema_version: int) -> dict:
    return {
        "seller_id": seller_id, "network": NETWORK, "receiving_account": receiver, "kind": kind,
        "head_tx_hash": None if head is None else head[0], "head_tx_lt": None if head is None else head[1],
        "predecessor_zero_verified": 1 if kind != SIMULATION_EMPTY else 0, "row_count": row_count,
        "manifest_json": manifest_json, "manifest_sha256": manifest_sha256, "disclosure_json": disclosure_json,
        "positive_credit_rows": positive_credit_rows, "positive_credit_nano": positive_credit_nano,
        "provider": provider, "endpoint": endpoint, "captured_at": captured_at, "committed_at": committed_at,
        "plan_digest": plan_digest_, "boundary_version": BOUNDARY_VERSION, "source_version": source_version,
        "schema_version": schema_version,
    }


BOUNDARY_COLUMNS = ("seller_id", "network", "receiving_account", "kind", "head_tx_hash", "head_tx_lt",
                    "predecessor_zero_verified", "row_count", "manifest_json", "manifest_sha256",
                    "disclosure_json", "positive_credit_rows", "positive_credit_nano", "provider", "endpoint",
                    "captured_at", "committed_at", "plan_digest", "boundary_version", "source_version",
                    "schema_version")


def boundary_digest(record: dict) -> str:
    return history.digest_of({key: record[key] for key in BOUNDARY_COLUMNS})


def verify_capture(capture: object) -> BoundaryCapture:
    """Re-derive a capture from its own canonical bytes; refuse any inconsistency."""
    if not isinstance(capture, BoundaryCapture):
        raise CaptureRefused("capture_invalid", "provisioning requires a BoundaryCapture")
    rows = []
    for row in capture.rows:
        if not isinstance(row, CapturedRow):
            raise CaptureRefused("capture_invalid", "capture rows are invalid")
        try:
            rows.append(history.strict_json_loads(row.raw_text))
        except (history.EvidenceError, TypeError):
            raise CaptureRefused("capture_invalid", "capture evidence is not strict JSON") from None
    rebuilt = capture_from_rows(capture.receiver, rows, provider=capture.provider, endpoint=capture.endpoint,
                                captured_at=capture.captured_at, pages=capture.pages)
    if rebuilt.rows != capture.rows or rebuilt.plan != capture.plan or rebuilt.plan_digest != capture.plan_digest \
            or rebuilt.disclosure != capture.disclosure \
            or rebuilt.head != capture.head or rebuilt.kind != capture.kind:
        raise CaptureRefused("capture_inconsistent", "capture does not match its own canonical evidence")
    _check_source(capture.provider, capture.endpoint)
    try:
        from . import db
        db.parse_ts(capture.captured_at)
    except (ValueError, TypeError):
        raise CaptureRefused("capture_invalid", "capture time is invalid") from None
    return rebuilt


def verify_database(conn: Any) -> None:
    """Recompute and check every stored boundary record; raise BoundaryIntegrityError on mismatch."""
    boundaries = conn.execute("SELECT * FROM provisioning_boundary ORDER BY id").fetchall()
    for b in boundaries:
        label = f"provisioning boundary {b['id']}"
        seller = conn.execute("SELECT wallet_address, network FROM sellers WHERE id = ?", (b["seller_id"],)).fetchone()
        if seller is None or seller["wallet_address"] != b["receiving_account"] or seller["network"] != NETWORK:
            raise BoundaryIntegrityError(f"{label} does not match its seller")
        evidence = conn.execute("SELECT * FROM pre_boundary_evidence WHERE boundary_id = ? ORDER BY position",
                                (b["id"],)).fetchall()
        if len(evidence) != b["row_count"]:
            raise BoundaryIntegrityError(f"{label} evidence count does not match")
        rows = []
        parsed = []
        for position, e in enumerate(evidence):
            raw = e["raw_json"].encode("utf-8")
            if e["position"] != position or e["receiving_account"] != b["receiving_account"] \
                    or e["raw_bytes"] != len(raw) or e["raw_sha256"] != history.sha256_hex(raw) \
                    or e["encoding_version"] != ENCODING_VERSION:
                raise BoundaryIntegrityError(f"{label} evidence {position} digest mismatch")
            try:
                value = history.strict_json_loads(raw)
                if history.canonical_bytes(value) != raw:
                    raise BoundaryIntegrityError(f"{label} evidence {position} is not canonical")
                identity = history.row_identity(value)
                predecessor = history.row_predecessor(value)
            except (history.EvidenceError, ValueError):
                raise BoundaryIntegrityError(f"{label} evidence {position} is not valid evidence") from None
            if identity != (e["tx_hash"], e["tx_lt"]) or predecessor != (e["prev_tx_hash"], e["prev_tx_lt"]):
                raise BoundaryIntegrityError(f"{label} evidence {position} identity mismatch")
            rows.append(value)
            parsed.append(CapturedRow(position, e["tx_hash"], e["tx_lt"], e["prev_tx_hash"], e["prev_tx_lt"],
                                      e["raw_json"], e["raw_bytes"], e["raw_sha256"]))
        if b["kind"] == CAPTURED_HEAD:
            try:
                rebuilt = capture_from_rows(b["receiving_account"], rows, provider=b["provider"],
                                            endpoint=b["endpoint"], captured_at=b["captured_at"])
            except CaptureRefused as exc:
                raise BoundaryIntegrityError(f"{label} evidence chain does not verify: {exc}") from None
            if rebuilt.head != (b["head_tx_hash"], b["head_tx_lt"]) or rebuilt.rows != tuple(parsed):
                raise BoundaryIntegrityError(f"{label} head does not match its evidence")
            disclosure = rebuilt.disclosure
            expected_plan = rebuilt.plan_digest
        else:
            if rows or b["head_tx_hash"] is not None:
                raise BoundaryIntegrityError(f"{label} empty boundary has evidence or a head")
            disclosure = build_disclosure([])
            expected_plan = plan_digest(build_plan(b["receiving_account"], EMPTY_ACCOUNT, None, (), disclosure)) \
                if b["kind"] == EMPTY_ACCOUNT else None
        manifest = history.canonical_text(manifest_rows(tuple(parsed)))
        if b["manifest_json"] != manifest or b["manifest_sha256"] != history.sha256_hex(manifest):
            raise BoundaryIntegrityError(f"{label} manifest mismatch")
        if b["disclosure_json"] != history.canonical_text(disclosure) \
                or b["positive_credit_rows"] != disclosure["positive_credit_rows"] \
                or b["positive_credit_nano"] != disclosure["positive_credit_nano"]:
            raise BoundaryIntegrityError(f"{label} disclosure mismatch")
        if b["plan_digest"] != expected_plan:
            raise BoundaryIntegrityError(f"{label} acknowledged plan digest mismatch")
        record = {key: b[key] for key in BOUNDARY_COLUMNS}
        if b["boundary_digest"] != boundary_digest(record):
            raise BoundaryIntegrityError(f"{label} boundary digest mismatch")
        if b["boundary_version"] != BOUNDARY_VERSION:
            raise BoundaryIntegrityError(f"{label} version mismatch")
        checkpoint = conn.execute("SELECT tx_hash, tx_lt FROM watcher_checkpoints WHERE seller_id = ?",
                                  (b["seller_id"],)).fetchone()
        if checkpoint is None:
            raise BoundaryIntegrityError(f"{label} has no checkpoint")
        first = conn.execute("SELECT expected_tx_hash, expected_tx_lt FROM history_batches WHERE seller_id = ? "
                             "ORDER BY id LIMIT 1", (b["seller_id"],)).fetchone()
        start = (checkpoint["tx_hash"], checkpoint["tx_lt"]) if first is None \
            else (first["expected_tx_hash"], first["expected_tx_lt"])
        if start != (b["head_tx_hash"], b["head_tx_lt"]):
            raise BoundaryIntegrityError(f"{label} does not match the first checkpoint")
    # Every checkpoint is covered by exactly one boundary record.
    for c in conn.execute("SELECT seller_id FROM watcher_checkpoints").fetchall():
        sid = c["seller_id"]
        covered = conn.execute("SELECT count(*) FROM provisioning_boundary WHERE seller_id = ?", (sid,)).fetchone()[0]
        legacy = conn.execute("SELECT count(*) FROM legacy_unattested_boundary WHERE seller_id = ?",
                              (sid,)).fetchone()[0]
        if covered + legacy != 1:
            raise BoundaryIntegrityError(f"checkpoint of seller {sid} has no single boundary record")
    for u in conn.execute("SELECT * FROM legacy_unattested_boundary").fetchall():
        if u["unattested_digest"] != unattested_digest(dict(u)):
            raise BoundaryIntegrityError(f"legacy unattested boundary {u['id']} digest mismatch")
    origin = conn.execute("SELECT * FROM boundary_schema_origin").fetchall()
    if len(origin) != 1 or origin[0]["origin_digest"] != origin_digest(dict(origin[0])):
        raise BoundaryIntegrityError("v3 schema origin missing or mismatched")
    if origin[0]["unattested_count"] != conn.execute("SELECT count(*) FROM legacy_unattested_boundary").fetchone()[0]:
        raise BoundaryIntegrityError("legacy unattested boundary count mismatch")


UNATTESTED_COLUMNS = ("seller_id", "network", "receiving_account", "checkpoint_tx_hash", "checkpoint_tx_lt",
                      "from_schema_version", "legacy_boundary_digest", "payment_count", "ledger_digest",
                      "source_version", "migrated_at", "disclosure")
ORIGIN_COLUMNS = ("origin", "from_schema_version", "to_schema_version", "source_version", "migrated_at",
                  "unattested_count")


def unattested_digest(record: dict) -> str:
    return history.digest_of({key: record[key] for key in UNATTESTED_COLUMNS})


def origin_digest(record: dict) -> str:
    return history.digest_of({key: record[key] for key in ORIGIN_COLUMNS})


LEGACY_DISCLOSURE = ("Checkpoint predates audited provisioning (schema v3); history before it is unattested "
                     "and was not captured, classified or backfilled.")


def summary(conn: Any, seller_id: int) -> dict | None:
    """Redacted boundary summary for authenticated diagnostics (no raw evidence)."""
    b = conn.execute("SELECT kind, head_tx_hash, head_tx_lt, row_count, positive_credit_rows, positive_credit_nano, "
                     "boundary_digest, plan_digest, manifest_sha256, committed_at, captured_at "
                     "FROM provisioning_boundary WHERE seller_id = ?", (seller_id,)).fetchone()
    if b is not None:
        head = b["head_tx_lt"]
        text = (f"audited from LT {head}; {b['row_count']} pre-Till rows excluded "
                f"(digest {b['boundary_digest'][:16]}…)" if head is not None
                else "audited from the account's first transaction; no pre-Till rows")
        return {"kind": b["kind"], "head_tx_lt": head, "head_tx_hash": b["head_tx_hash"],
                "pre_boundary_rows": b["row_count"], "positive_credit_rows": b["positive_credit_rows"],
                "positive_credit_nano": b["positive_credit_nano"], "boundary_digest": b["boundary_digest"],
                "plan_digest": b["plan_digest"], "manifest_sha256": b["manifest_sha256"],
                "committed_at": b["committed_at"], "captured_at": b["captured_at"], "summary": text}
    u = conn.execute("SELECT checkpoint_tx_lt, from_schema_version, migrated_at, unattested_digest "
                     "FROM legacy_unattested_boundary WHERE seller_id = ?", (seller_id,)).fetchone()
    if u is not None:
        return {"kind": "legacy_unattested_boundary", "head_tx_lt": u["checkpoint_tx_lt"],
                "from_schema_version": u["from_schema_version"], "migrated_at": u["migrated_at"],
                "boundary_digest": u["unattested_digest"],
                "summary": "legacy checkpoint; pre-checkpoint history unattested (no boundary was fabricated)"}
    return None
