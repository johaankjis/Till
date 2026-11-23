"""Audited receiving-account history: evidence encoding, profiles and assessment (M6B).

Approved contract: docs/34-f1-recovery-contract-proposal.md, handoff docs/35.
Standard library only; no I/O, no engine or database access. The engine
(``app.orders`` / ``app.journal``) calls these pure functions itself so it
never trusts an adapter's verdict.

* **Strict JSON** (:func:`strict_json_loads`): duplicate object keys and the
  non-finite constants are rejected; non-integer numbers are preserved exactly
  as :class:`JsonDecimal` (never a binary float).
* **Canonical encoding** ``till-cjson.v1`` (:func:`canonical_bytes`): UTF-8,
  sorted keys, ``,``/``:`` separators, no whitespace, integers as exact
  decimals, :class:`JsonDecimal` as its original text. Python floats,
  non-string keys and other types are refused. This is a reproducible encoding
  of the *parsed row*, not a copy of the original HTTP bytes.
* **Bounds**: one complete canonical row at most :data:`MAX_ROW_BYTES`, one
  captured batch at most :data:`MAX_BATCH_BYTES` aggregate canonical bytes.
* **Profiles**: an immutable, versioned :class:`HistoryProfile` with a
  deterministic validator, rule text, fixture/source references and approval
  provenance. :data:`PRODUCTION_REGISTRY` contains only the existing positive
  native-coin payment profile; its non-credit allowlist is **empty**. The two
  candidate non-credit profiles are defined for review but are not released;
  :class:`ProfileRegistry` refuses any unreleased non-synthetic profile, so a
  production non-credit profile can only be published by a reviewed code
  change to :data:`RELEASED_PROFILES`. Synthetic test registries must be built
  explicitly in code (tests only) and are marked synthetic end to end.
"""
from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass, field
import hashlib
import json
import re
from typing import Any, Callable, Literal

from . import payments
from .contracts import Checkpoint, DomainError

ENCODING_VERSION = "till-cjson.v1"
PROJECTION_VERSION = "till-projection.v1"
ASSESSOR_VERSION = "till-history-assessor.v1"
ADAPTER_VERSION = "toncenter-v3-row.v1"

MAX_ROW_BYTES = 1_048_576
MAX_BATCH_BYTES = 16_777_216
MAX_DEPTH = 64
MAX_EXPLANATION = 300
MAX_PROVIDER = 64
MAX_ENDPOINT = 256

PAYMENT_RECORDED = "payment_recorded"
VERIFIED_NON_CREDIT = "verified_non_credit"
DISPOSITION_KINDS = (PAYMENT_RECORDED, VERIFIED_NON_CREDIT)

_HEX64 = re.compile(r"[0-9a-f]{64}")
_DECIMAL = re.compile(r"(0|[1-9][0-9]{0,19})")
_REASON = re.compile(r"[a-z][a-z0-9_]{0,63}")
_PROVIDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}")
_ZERO_PREDECESSOR = ("0" * 64, "0")


class EvidenceError(ValueError):
    """A fetched row cannot be retained as complete canonical evidence."""


class HistoryBlocked(DomainError):
    """The captured window cannot advance; blocked evidence was retained.

    A :class:`DomainError` (bounded retry from the same checkpoint), never a
    reason to skip, reset or partially apply the batch.
    """

    def __init__(self, message: str, *, reason_code: str = "blocked",
                 evidence_ids: tuple[int, ...] = ()) -> None:
        super().__init__(message)
        self.reason_code = reason_code
        self.evidence_ids = evidence_ids


class StaleHistoryBatch(DomainError):
    """The expected checkpoint no longer matches the stored boundary; recollect."""


class HistoryIntegrityError(RuntimeError):
    """A journal/ledger identity or financial-fact conflict.

    Deliberately *not* a ``DomainError``/``WatcherError``: runtime supervision
    latches it as a fault, so it can never self-heal to healthy.
    """

    def __init__(self, message: str, *, reason_code: str = "integrity_conflict") -> None:
        super().__init__(message)
        self.reason_code = reason_code


# ---------------------------------------------------------------------------
# Strict JSON and canonical encoding
# ---------------------------------------------------------------------------

class JsonDecimal:
    """An exact non-integer JSON number, kept as its original text (no float)."""

    __slots__ = ("text",)
    _RE = re.compile(r"-?(0|[1-9][0-9]*)(\.[0-9]+)?([eE][+-]?[0-9]+)?")

    def __init__(self, text: str) -> None:
        if not isinstance(text, str) or len(text) > 64 or not self._RE.fullmatch(text):
            raise EvidenceError("invalid JSON number")
        self.text = text

    def __eq__(self, other: object) -> bool:
        return isinstance(other, JsonDecimal) and other.text == self.text

    def __hash__(self) -> int:
        return hash(("JsonDecimal", self.text))

    def __repr__(self) -> str:
        return f"JsonDecimal({self.text!r})"

    def __deepcopy__(self, memo: dict) -> "JsonDecimal":
        return self


def _reject_constant(name: str) -> Any:
    raise EvidenceError(f"non-finite JSON constant {name} rejected")


def _unique_object(pairs: list[tuple[str, Any]]) -> dict:
    result: dict = {}
    for key, value in pairs:
        if key in result:
            raise EvidenceError("duplicate JSON object key rejected")
        result[key] = value
    return result


def strict_json_loads(data: bytes | str) -> Any:
    """Parse JSON rejecting duplicate keys/non-finite values; exact numbers only."""
    try:
        return json.loads(data, object_pairs_hook=_unique_object, parse_constant=_reject_constant,
                          parse_float=JsonDecimal)
    except EvidenceError:
        raise
    except (ValueError, TypeError, RecursionError) as exc:
        raise EvidenceError(f"invalid JSON: {type(exc).__name__}") from None


def _encode(value: Any, out: list[str], depth: int) -> None:
    if depth > MAX_DEPTH:
        raise EvidenceError("evidence nesting exceeds the bound")
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, int):
        out.append(str(int(value)))
    elif isinstance(value, JsonDecimal):
        out.append(value.text)
    elif isinstance(value, str):
        out.append(json.dumps(value, ensure_ascii=False))
    elif isinstance(value, dict):
        keys = list(value)
        if any(not isinstance(key, str) for key in keys):
            raise EvidenceError("evidence object keys must be strings")
        out.append("{")
        for index, key in enumerate(sorted(keys)):
            if index:
                out.append(",")
            out.append(json.dumps(key, ensure_ascii=False))
            out.append(":")
            _encode(value[key], out, depth + 1)
        out.append("}")
    elif isinstance(value, list):
        out.append("[")
        for index, item in enumerate(value):
            if index:
                out.append(",")
            _encode(item, out, depth + 1)
        out.append("]")
    else:
        # float (binary round trip), bytes, tuples and arbitrary objects are refused.
        raise EvidenceError(f"unsupported evidence value type {type(value).__name__}")


def canonical_bytes(value: Any) -> bytes:
    """Deterministic ``till-cjson.v1`` bytes for a parsed JSON value."""
    out: list[str] = []
    _encode(value, out, 0)
    try:
        return "".join(out).encode("utf-8")
    except UnicodeEncodeError:
        raise EvidenceError("evidence contains unpaired surrogates") from None


def canonical_text(value: Any) -> str:
    return canonical_bytes(value).decode("utf-8")


def sha256_hex(data: bytes | str) -> str:
    if isinstance(data, str):
        data = data.encode("utf-8")
    return hashlib.sha256(data).hexdigest()


def digest_of(value: Any) -> str:
    return sha256_hex(canonical_bytes(value))


# ---------------------------------------------------------------------------
# Identity helpers (mirroring watcher verification, no I/O)
# ---------------------------------------------------------------------------

def _b64_hash_hex(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("hash must be a base64 string")
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise ValueError("hash is not valid base64") from None
    if len(decoded) != 32:
        raise ValueError("expected a 256-bit hash")
    return decoded.hex()


def _lt_text(value: object) -> str:
    if isinstance(value, bool):
        raise ValueError("logical time must be a decimal")
    if isinstance(value, int):
        number = value
    elif isinstance(value, str) and re.fullmatch(r"[0-9]{1,20}", value):
        number = int(value)
    else:
        raise ValueError("logical time must be a decimal")
    if not 0 <= number <= 2**64 - 1:
        raise ValueError("logical time out of range")
    return str(number)


def row_identity(row: object) -> tuple[str, str]:
    if not isinstance(row, dict):
        raise ValueError("row is not an object")
    return _b64_hash_hex(row.get("hash")), _lt_text(row.get("lt"))


def row_predecessor(row: object) -> tuple[str, str]:
    if not isinstance(row, dict):
        raise ValueError("row is not an object")
    return _b64_hash_hex(row.get("prev_trans_hash")), _lt_text(row.get("prev_trans_lt"))


# ---------------------------------------------------------------------------
# Financially relevant projection
# ---------------------------------------------------------------------------

_ABSENT = {"absent": True}

#: Paths retained in the projection. Values are kept exactly (no coercion).
PROJECTION_PATHS: tuple[tuple[str, ...], ...] = (
    ("account",), ("hash",), ("lt",), ("prev_trans_hash",), ("prev_trans_lt",), ("now",),
    ("finality",), ("emulated",),
    ("description", "type"), ("description", "aborted"), ("description", "destroyed"),
    ("description", "bounce"), ("description", "credit_ph"),
    ("description", "compute_ph", "skipped"), ("description", "compute_ph", "success"),
    ("description", "action", "success"), ("description", "action", "valid"),
    ("description", "action", "no_funds"),
    ("in_msg", "source"), ("in_msg", "destination"), ("in_msg", "value"),
    ("in_msg", "value_extra_currencies"), ("in_msg", "bounced"), ("in_msg", "opcode"),
    ("in_msg", "message_content", "decoded"),
    ("out_msgs",),
)

#: Facts whose disagreement between two variants of one identity is a known
#: contradiction (docs/34 §6): identity/predecessor, account, time, value,
#: credit, currencies, sender/receiver and allocation-relevant payload. A
#: present-versus-absent difference is *not* a contradiction (later complete
#: evidence may supply missing proof); phase flags may become complete.
FINANCIAL_FACT_PATHS: frozenset[tuple[str, ...]] = frozenset({
    ("account",), ("hash",), ("lt",), ("prev_trans_hash",), ("prev_trans_lt",), ("now",),
    ("description", "credit_ph"),
    ("in_msg", "source"), ("in_msg", "destination"), ("in_msg", "value"),
    ("in_msg", "value_extra_currencies"), ("in_msg", "message_content", "decoded"),
})


def _lookup(row: Any, path: tuple[str, ...]) -> Any:
    node = row
    for key in path:
        if not isinstance(node, dict) or key not in node:
            return _ABSENT
        node = node[key]
    return node


def projection(row: Any) -> list:
    """Ordered ``[path, value]`` pairs; ``{"absent": true}`` marks a missing path."""
    return [[".".join(path), _lookup(row, path)] for path in PROJECTION_PATHS]


def contradictions(first: list, second: list) -> list[str]:
    """Financial-fact paths where both projections carry different present values."""
    left = {path: value for path, value in first}
    right = {path: value for path, value in second}
    problems = []
    for path in sorted(".".join(p) for p in FINANCIAL_FACT_PATHS):
        a, b = left.get(path, _ABSENT), right.get(path, _ABSENT)
        if a == _ABSENT or b == _ABSENT:
            continue
        if canonical_bytes(a) != canonical_bytes(b):
            problems.append(path)
    return problems


# ---------------------------------------------------------------------------
# Evidence and source metadata
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class HistorySource:
    """Provider identity for retained evidence. Never carries credentials.

    ``endpoint`` must be a bare scheme/host/path (no query, userinfo or
    fragment); ``provider`` is a short identifier. Request headers, API keys,
    bearer tokens and Telegram material have no field here by design.
    """

    provider: str
    endpoint: str
    simulated: bool
    fetched_at: str
    pages: int = 0

    def validate(self) -> None:
        if not isinstance(self.provider, str) or not _PROVIDER.fullmatch(self.provider):
            raise DomainError("history source provider is invalid")
        if (not isinstance(self.endpoint, str) or not 1 <= len(self.endpoint) <= MAX_ENDPOINT
                or any(ch in self.endpoint for ch in "?#@ \t\r\n")
                or not self.endpoint.isprintable()):
            raise DomainError("history source endpoint must be a bare URL without credentials")
        if not isinstance(self.simulated, bool):
            raise DomainError("history source simulation flag must be a boolean")
        if not isinstance(self.fetched_at, str) or len(self.fetched_at) > 64:
            raise DomainError("history source fetch time is invalid")
        if isinstance(self.pages, bool) or not isinstance(self.pages, int) or not 0 <= self.pages <= 10_000:
            raise DomainError("history source page count is invalid")


@dataclass(frozen=True)
class HistoryWindow:
    """A complete captured window for :meth:`OrderEngine.commit_verified_history_batch`.

    ``rows`` are every fetched record strictly newer than ``expected``, oldest
    first, ending at ``head``. ``anchor`` is the refetched checkpoint record
    when available (conflict detection only). The engine re-validates all of
    it; nothing here is a verdict.
    """

    seller_id: int
    expected: Checkpoint
    head: Checkpoint
    rows: tuple
    source: HistorySource
    anchor: Any = None
    # Internal cancellation/deadline hook, excluded from financial identities.
    check_continue: Callable[[], None] | None = field(default=None, compare=False, repr=False)

    def ensure_active(self) -> None:
        if self.check_continue is not None:
            self.check_continue()


@dataclass(frozen=True)
class Evidence:
    identity: tuple[str, str] | None
    predecessor: tuple[str, str] | None
    raw_text: str | None
    raw_bytes: int
    raw_sha256: str
    projection_text: str | None
    projection_sha256: str | None
    evidence_digest: str | None
    error: str | None = None


def build_evidence(row: Any, source: HistorySource, receiver: str) -> Evidence:
    """Canonical evidence for one fetched row; oversize/invalid rows keep only a digest."""
    try:
        raw = canonical_bytes(row)
    except EvidenceError as exc:
        return Evidence(None, None, None, 0, sha256_hex(repr(type(row)).encode()), None, None, None,
                        error=f"evidence_unencodable: {exc}")
    raw_sha = sha256_hex(raw)
    try:
        identity = row_identity(row)
    except ValueError:
        identity = None
    try:
        predecessor = row_predecessor(row)
    except ValueError:
        predecessor = None
    if len(raw) > MAX_ROW_BYTES:
        return Evidence(identity, predecessor, None, len(raw), raw_sha, None, None, None,
                        error="evidence_row_too_large")
    proj_text = canonical_text(projection(row))
    proj_sha = sha256_hex(proj_text)
    digest = digest_of({
        "encoding": ENCODING_VERSION, "projection": PROJECTION_VERSION, "adapter": ADAPTER_VERSION,
        "receiver": receiver, "provider": source.provider, "endpoint": source.endpoint,
        "simulated": source.simulated, "raw_sha256": raw_sha, "projection_sha256": proj_sha,
    })
    return Evidence(identity, predecessor, raw.decode("utf-8"), len(raw), raw_sha, proj_text, proj_sha,
                    digest)


# ---------------------------------------------------------------------------
# Profiles
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class ProfileVerdict:
    eligible: bool
    reason_code: str
    explanation: str
    value_nano: int | None = None
    payment: Any = None
    support: tuple = ()


Validator = Callable[[dict, str], ProfileVerdict]


@dataclass(frozen=True)
class HistoryProfile:
    profile_id: str
    version: int
    disposition_kind: str
    validator_version: str
    validator_digest: str
    rule_text: str
    reason_code: str
    fixture_refs: tuple[tuple[str, str], ...]
    approval_provenance: str
    validator: Validator = field(compare=False, repr=False)
    synthetic: bool = False

    def approval_record(self) -> dict:
        return {
            "profile_id": self.profile_id, "profile_version": self.version,
            "disposition_kind": self.disposition_kind, "validator_version": self.validator_version,
            "validator_digest": self.validator_digest, "rule_text": self.rule_text,
            "reason_code": self.reason_code,
            "fixture_refs": [[path, digest] for path, digest in self.fixture_refs],
            "approval_provenance": self.approval_provenance, "synthetic": self.synthetic,
        }

    @property
    def approval_digest(self) -> str:
        return digest_of(self.approval_record())

    def check(self) -> None:
        if not isinstance(self.profile_id, str) or not re.fullmatch(r"[a-z][a-z0-9_.]{0,63}", self.profile_id):
            raise ValueError("profile id is invalid")
        if isinstance(self.version, bool) or not isinstance(self.version, int) or self.version < 1:
            raise ValueError("profile version must be a positive integer")
        if self.disposition_kind not in DISPOSITION_KINDS:
            raise ValueError("profile disposition kind is invalid")
        if not _HEX64.fullmatch(self.validator_digest or ""):
            raise ValueError("validator digest must be lowercase SHA-256 hex")
        if not _REASON.fullmatch(self.reason_code or ""):
            raise ValueError("profile reason code is invalid")
        if not self.rule_text or not self.approval_provenance or not self.validator_version:
            raise ValueError("profile rule text, provenance and validator version are required")
        for path, digest in self.fixture_refs:
            if not isinstance(path, str) or not _HEX64.fullmatch(digest):
                raise ValueError("fixture reference must carry a SHA-256 digest")
        if self.synthetic != self.profile_id.startswith("synthetic_test."):
            raise ValueError("synthetic profiles must use the synthetic_test. namespace (and only they)")
        if not callable(self.validator):
            raise ValueError("profile validator must be callable")


def _support(row: dict, *paths: tuple[str, ...]) -> tuple:
    return tuple([".".join(path), _lookup(row, path)] for path in paths)


def validate_native_incoming_payment(row: dict, receiver: str) -> ProfileVerdict:
    """Existing positive native-coin profile (docs/05, docs/15; probes/ton evidence).

    Delegates to the unchanged :func:`payments.normalize_transaction`; only an
    ``accepted`` result is eligible. ``skip`` is *not* a verdict here.
    """
    result = payments.normalize_transaction(row, receiver)
    if result.disposition == "accepted":
        return ProfileVerdict(True, "native_incoming_payment", "accepted positive native-coin payment",
                              result.payment.amount_nano, result.payment,
                              _support(row, ("in_msg", "value"), ("description", "credit_ph")))
    if result.disposition == "skip":
        return ProfileVerdict(False, "non_credit_candidate", result.reason)
    return ProfileVerdict(False, "unsupported_record", result.reason)


def _zero_payload_supported(msg: dict) -> bool:
    content = msg.get("message_content")
    decoded = content.get("decoded") if isinstance(content, dict) else None
    if not isinstance(decoded, dict):
        return False
    if decoded.get("@type") == "empty_cell" and "opcode" in msg and msg.get("opcode") is None:
        return True
    return (decoded.get("@type") == "text_comment" and isinstance(decoded.get("comment"), str)
            and msg.get("opcode") == "0x00000000")


def validate_zero_native_internal_candidate(row: dict, receiver: str) -> ProfileVerdict:
    """Candidate ``zero_native_internal.v1`` predicate (docs/34 §4). NOT released.

    Requires an ordinary finalized non-emulated record for this receiver with
    no abort/destroy/bounce, an internal inbound message from a valid sender
    with exact ``"0"`` value, no extra currencies, explicit credit ``"0"``,
    successful compute/action phases and a supported plain payload. Missing
    fields are never inferred; any deviation blocks.
    """
    def block(reason: str) -> ProfileVerdict:
        return ProfileVerdict(False, "zero_native_internal_mismatch", reason)
    if not isinstance(row, dict):
        return block("record is not an object")
    try:
        if payments.canonical_address(row.get("account")) != receiver:
            return block("record reports a different account")
        row_identity(row)
        row_predecessor(row)
    except (DomainError, ValueError, TypeError):
        return block("record identity or account is invalid")
    desc = row.get("description")
    msg = row.get("in_msg")
    if not isinstance(desc, dict) or not isinstance(msg, dict):
        return block("description or inbound message missing")
    if (desc.get("type") != "ord" or desc.get("aborted") is not False or desc.get("destroyed") is not False
            or "bounce" in desc and desc.get("bounce") is not None):
        return block("not an ordinary successful non-bounce transaction")
    if row.get("finality") != "finalized" or row.get("emulated") is not False:
        return block("record is not finalized/non-emulated")
    if msg.get("bounced") is not False or msg.get("value_extra_currencies") != {}:
        return block("bounced message or extra currencies")
    try:
        if payments.canonical_address(msg.get("destination")) != receiver:
            return block("message addressed elsewhere")
        if not isinstance(msg.get("source"), str):
            return block("internal sender missing")
        payments.canonical_address(msg.get("source"))
    except DomainError:
        return block("message address invalid")
    if msg.get("value") != "0":
        return block("value is not an explicit exact zero")
    credit = desc.get("credit_ph")
    if not isinstance(credit, dict) or credit.get("credit") != "0":
        return block("credit phase is not an explicit exact zero")
    compute, action = desc.get("compute_ph"), desc.get("action")
    if not isinstance(compute, dict) or compute.get("skipped") is not False or compute.get("success") is not True:
        return block("compute phase not explicitly successful")
    if (not isinstance(action, dict) or action.get("success") is not True or action.get("valid") is not True
            or action.get("no_funds") is not False):
        return block("action phase not explicitly successful")
    if not _zero_payload_supported(msg):
        return block("unsupported payload")
    return ProfileVerdict(True, "zero_native_internal", "verified exact-zero internal message", 0, None,
                          _support(row, ("in_msg", "value"), ("description", "credit_ph"),
                                   ("in_msg", "source"), ("in_msg", "bounced")))


def validate_external_in_no_credit_candidate(row: dict, receiver: str) -> ProfileVerdict:
    """Candidate ``external_in_no_credit.v1``: deferred (docs/34 §4). Always blocks.

    A null ``source``/``value`` is insufficient, and no provider field mapping
    that positively establishes an external message kind has been approved.
    """
    return ProfileVerdict(False, "external_mapping_unapproved",
                          "external no-credit mapping is not approved; null source/value is insufficient")


#: Deterministic digests of each validator's reviewed source (functions listed
#: in ``VALIDATOR_SOURCES``). A test recomputes them, so changing a validator
#: without a reviewed profile version/digest update fails the suite, and an
#: existing database refuses a changed digest for the same profile version.
VALIDATOR_DIGESTS = {
    "native_incoming_payment.v1": "fb04985cf9eb29b69d4756836d07f9d8c8464f219e2adc2df7346bda11756f2f",
    "zero_native_internal.v1": "3d0d419dbced64c1954c99586d02a1d2947e85c9ea500f077e7eaeb906e8d745",
    "external_in_no_credit.v1": "a9b5fbc7dfa6ca751c619012f03889326fd6e8d9a29d75a2b4e673c3d3ab1c50",
}

VALIDATOR_SOURCES: dict[str, tuple[str, ...]] = {
    "native_incoming_payment.v1": (
        "app.history:validate_native_incoming_payment", "app.payments:normalize_transaction",
        "app.payments:_normalize_record", "app.payments:_decode_comment", "app.payments:_chain_uint",
        "app.payments:_hash_hex", "app.payments:_data_canonical", "app.payments:canonical_address",
        "app.payments:_decode_friendly", "app.payments:_rfc3339",
    ),
    "zero_native_internal.v1": (
        "app.history:validate_zero_native_internal_candidate", "app.history:_zero_payload_supported",
        "app.payments:canonical_address", "app.payments:_decode_friendly",
    ),
    "external_in_no_credit.v1": ("app.history:validate_external_in_no_credit_candidate",),
}

def compute_validator_digest(validator_version: str) -> str:
    """SHA-256 over the exact source of a validator's reviewed functions (review aid/tests)."""
    import importlib
    import inspect
    parts = []
    for ref in VALIDATOR_SOURCES[validator_version]:
        module_name, _, attr = ref.partition(":")
        parts.append([ref, inspect.getsource(getattr(importlib.import_module(module_name), attr))])
    return digest_of([validator_version, parts])


PROBE_FIXTURES = (
    ("probes/ton/fixtures/live-generic-comment.json",
     "fbe3436a9eabd98219a10a17f3a677fb38f7fd9229aaaa05ee8897c165de7b23"),
    ("probes/ton/fixtures/synthetic-till-code.json",
     "83a98ad543969e7d5f509317f6e4c1a3df2d59293a6796811b512c023a0cc81f"),
)

NATIVE_INCOMING_PAYMENT = HistoryProfile(
    profile_id="native_incoming_payment", version=1, disposition_kind=PAYMENT_RECORDED,
    validator_version="native_incoming_payment.v1",
    validator_digest=VALIDATOR_DIGESTS["native_incoming_payment.v1"],
    rule_text=("Ordinary finalized non-emulated receiving record for the watched testnet account; "
               "no abort/destroy/bounce phase; internal inbound message from a valid sender with a "
               "positive exact decimal value equal to the credit phase, no extra currencies, successful "
               "compute and action phases and an empty or plain text-comment payload (payments.py)."),
    reason_code="native_incoming_payment",
    fixture_refs=PROBE_FIXTURES,
    approval_provenance=("existing approved Milestone 1/2 positive payment profile "
                         "(docs/05, docs/15, probes/ton); carried forward unchanged by M6B"),
    validator=validate_native_incoming_payment,
)

#: Reviewed-but-unreleased candidates (docs/34 §4). Never in a production registry.
CANDIDATE_ZERO_NATIVE_INTERNAL = HistoryProfile(
    profile_id="zero_native_internal", version=1, disposition_kind=VERIFIED_NON_CREDIT,
    validator_version="zero_native_internal.v1",
    validator_digest=VALIDATOR_DIGESTS["zero_native_internal.v1"],
    rule_text="Candidate only: explicit exact-zero internal inbound message with complete successful phases.",
    reason_code="zero_native_internal", fixture_refs=(),
    approval_provenance="CANDIDATE - not approved; requires genuine read-only fixture and user approval",
    validator=validate_zero_native_internal_candidate,
)
CANDIDATE_EXTERNAL_IN_NO_CREDIT = HistoryProfile(
    profile_id="external_in_no_credit", version=1, disposition_kind=VERIFIED_NON_CREDIT,
    validator_version="external_in_no_credit.v1",
    validator_digest=VALIDATOR_DIGESTS["external_in_no_credit.v1"],
    rule_text="Candidate only: deferred; no approved provider mapping for external no-credit messages.",
    reason_code="external_in_no_credit", fixture_refs=(),
    approval_provenance="CANDIDATE - deferred pending evidence; null source/value is insufficient",
    validator=validate_external_in_no_credit_candidate,
)

#: Released (production) profiles, by (id, version, approval digest). Adding a
#: non-credit profile here is the reviewed release step; this release adds none.
RELEASED_PROFILES: frozenset[tuple[str, int, str]] = frozenset()  # filled below


class ProfileRegistry:
    """Immutable set of approved profiles. No runtime whitelist or per-record override."""

    def __init__(self, profiles: tuple[HistoryProfile, ...], *, synthetic: bool = False) -> None:
        if not isinstance(synthetic, bool):
            raise ValueError("synthetic flag must be a boolean")
        profiles = tuple(profiles)
        seen = set()
        for profile in profiles:
            if not isinstance(profile, HistoryProfile):
                raise ValueError("registry members must be HistoryProfile instances")
            profile.check()
            key = (profile.profile_id, profile.version)
            if key in seen:
                raise ValueError("duplicate profile in registry")
            seen.add(key)
            released = (profile.profile_id, profile.version, profile.approval_digest) in RELEASED_PROFILES
            if profile.synthetic:
                if not synthetic:
                    raise ValueError("synthetic test profiles are refused by a production registry")
            elif not released:
                raise ValueError(f"profile {profile.profile_id}.v{profile.version} is not a released profile")
        payment_profiles = [p for p in profiles if p.disposition_kind == PAYMENT_RECORDED]
        if [(p.profile_id, p.version) for p in payment_profiles] != [("native_incoming_payment", 1)]:
            raise ValueError("registry must contain exactly the released positive payment profile")
        self.synthetic = synthetic
        self.profiles = profiles
        self.payment_profile = payment_profiles[0]
        self.non_credit_profiles = tuple(p for p in profiles if p.disposition_kind == VERIFIED_NON_CREDIT)

    @classmethod
    def synthetic_for_tests(cls, *non_credit: HistoryProfile) -> "ProfileRegistry":
        """A clearly synthetic registry for deterministic tests. Never used by the application."""
        return cls((NATIVE_INCOMING_PAYMENT,) + tuple(non_credit), synthetic=True)


RELEASED_PROFILES = frozenset({
    (NATIVE_INCOMING_PAYMENT.profile_id, NATIVE_INCOMING_PAYMENT.version,
     NATIVE_INCOMING_PAYMENT.approval_digest),
})

#: The only registry the application uses. Non-credit allowlist: empty.
PRODUCTION_REGISTRY = ProfileRegistry((NATIVE_INCOMING_PAYMENT,))


# ---------------------------------------------------------------------------
# Assessment
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class RowAssessment:
    verdict: Literal["eligible", "blocked"]
    reason_code: str
    explanation: str
    support: tuple = ()
    profile: HistoryProfile | None = None
    value_nano: int | None = None
    payment: Any = None

    @property
    def kind(self) -> str | None:
        return None if self.profile is None else self.profile.disposition_kind


def _bounded(text: object) -> str:
    value = " ".join(str(text).split())
    value = "".join(ch if ch.isprintable() else " " for ch in value)
    return value[:MAX_EXPLANATION] or "no explanation"


def assess_row(row: Any, receiver: str, registry: ProfileRegistry) -> RowAssessment:
    """Run the approved deterministic validators. Unknowns always block."""
    if not isinstance(row, dict):
        return RowAssessment("blocked", "unsupported_record", "record is not an object")
    positive = registry.payment_profile.validator(row, receiver)
    if positive.eligible:
        if not isinstance(positive.value_nano, int) or positive.value_nano <= 0:
            return RowAssessment("blocked", "unsupported_record", "positive profile returned no value")
        return RowAssessment("eligible", positive.reason_code, positive.explanation, positive.support,
                             registry.payment_profile, positive.value_nano, positive.payment)
    if positive.reason_code != "non_credit_candidate":
        return RowAssessment("blocked", "unsupported_record", _bounded(positive.explanation))
    attempts = []
    for profile in registry.non_credit_profiles:
        verdict = profile.validator(row, receiver)
        if verdict.eligible:
            if verdict.value_nano != 0 or verdict.payment is not None:
                return RowAssessment("blocked", "non_credit_value_unknown",
                                     "non-credit profile did not establish exact zero value")
            return RowAssessment("eligible", verdict.reason_code, _bounded(verdict.explanation),
                                 verdict.support, profile, 0, None)
        attempts.append(f"{profile.profile_id}.v{profile.version}: {verdict.explanation}")
    detail = "; ".join(attempts) if attempts else "production non-credit allowlist is empty"
    return RowAssessment("blocked", "non_credit_profile_not_approved",
                         _bounded(f"no approved non-credit profile ({positive.explanation}); {detail}"))


# ---------------------------------------------------------------------------
# Window continuity (engine-side revalidation)
# ---------------------------------------------------------------------------

def checkpoint_pair(checkpoint: Checkpoint) -> tuple[str | None, str | None]:
    return (checkpoint.tx_hash, checkpoint.tx_lt)


def window_problems(rows: tuple, receiver: str, expected: Checkpoint, head: Checkpoint,
                    anchor: Any) -> list[tuple[str, str]]:
    """Complete-manifest continuity check. Returns ``(reason_code, explanation)`` items.

    Rows must be the entire oldest-first set strictly after ``expected``: the
    first links to ``expected`` (or the verified zero predecessor for the
    explicit empty boundary), each next row links to the previous one with a
    strictly increasing logical time, all report this receiver, there are no
    duplicates and the last row is exactly ``head``.
    """
    problems: list[tuple[str, str]] = []
    empty = expected.tx_hash is None and expected.tx_lt is None
    if not rows:
        if checkpoint_pair(head) != checkpoint_pair(expected):
            problems.append(("manifest_incomplete", "captured head differs but no records were supplied"))
        return problems
    identities: list[tuple[str, str] | None] = []
    seen_hash: set[str] = set()
    seen_lt: set[str] = set()
    for index, row in enumerate(rows):
        try:
            identity = row_identity(row)
            predecessor = row_predecessor(row)
            if payments.canonical_address(row.get("account")) != receiver:
                problems.append(("account_mismatch", f"record {index} reports a different account"))
        except (ValueError, DomainError, TypeError, AttributeError):
            problems.append(("malformed_identity", f"record {index} has a malformed identity/account"))
            identities.append(None)
            continue
        if identity[0] in seen_hash or identity[1] in seen_lt:
            problems.append(("duplicate_identity", f"record {index} duplicates an identity in the window"))
        seen_hash.add(identity[0])
        seen_lt.add(identity[1])
        identities.append(identity)
        if index == 0:
            want = _ZERO_PREDECESSOR if empty else (expected.tx_hash, expected.tx_lt)
            if predecessor != want:
                problems.append(("continuity_gap", "first record does not link to the expected checkpoint"))
        else:
            previous = identities[index - 1]
            if previous is not None and (predecessor != previous or int(identity[1]) <= int(previous[1])):
                problems.append(("continuity_gap", f"record {index} does not link to its predecessor"))
    last = identities[-1]
    if last is None or (head.tx_hash, head.tx_lt) != last:
        problems.append(("head_mismatch", "captured head is not the newest supplied record"))
    if not empty and identities[0] is not None and int(identities[0][1]) <= int(expected.tx_lt):
        problems.append(("continuity_gap", "first record is not newer than the expected checkpoint"))
    if anchor is not None:
        try:
            if row_identity(anchor) != (expected.tx_hash, expected.tx_lt):
                problems.append(("anchor_conflict", "refetched checkpoint record has a different identity"))
        except ValueError:
            problems.append(("anchor_conflict", "refetched checkpoint record is malformed"))
    return problems
