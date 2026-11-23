"""Till payment adapters: TON address handling, wallet links and strict testnet normalization.

Contract: docs/15-milestone-2-contracts.md (adapter section) and docs/05-payment-flow.md.
Handoff notes for the manager (reported; no shared types were changed):

* ``canonical_address`` accepts raw ``workchain:hex`` and checksum-validated
  friendly addresses (mainnet or test-only tags) and returns the lowercase raw
  form. The tag alone is never treated as network safety: the watcher only
  queries the fixed testnet endpoint and the engine re-validates network.
* ``payment_links`` takes the canonical receiver (the raw form the engine
  stores), validates an exact integer nano remainder plus one full permanent
  order code, and encodes the receiver into a bounceable test-only friendly
  address (tag 0x91) for both links. Mainnet-flagged friendly inputs are
  rejected for link generation, matching the verified probe behaviour.
* ``normalize_transaction`` adapts only the verified Milestone 1 probe profile
  (probes/ton): rows carrying the narrow incoming evidence are ``accepted``; a
  small apparently valueless set is classified ``skip`` (a non-credit
  *candidate* only: since M6B it never authorizes checkpoint advancement; the
  engine's audited history assessment blocks it unless an approved non-credit
  profile verifies it, and none is approved); everything else is
  ``unsupported`` and must block checkpoint advancement. Acceptance is NOT a
  claim of complete wallet settlement, allocation or balance retention; the
  engine owns allocation, expiry and classification.
* Extra helpers beyond the doc-15 API (compatible additions, reported):
  ``format_gram`` and ``parse_nano``.
"""

from __future__ import annotations

import base64
import binascii
from datetime import datetime, timezone
import re
from urllib.parse import urlencode

from app.contracts import DomainError, NormalizedTransaction, PaymentObservation

#: Full permanent order code: TILL- + 12 characters from the restricted alphabet.
ORDER_CODE = re.compile(r"TILL-[23456789ABCDEFGHJKMNPQRSTUVWXYZ]{12}")

_RAW_ADDRESS = re.compile(r"(?:0|-1):[a-fA-F0-9]{64}")
_FRIENDLY_ADDRESS = re.compile(r"[A-Za-z0-9_-]{48}")
_MAINNET_TAGS = (0x11, 0x51)
_TEST_ONLY_TAGS = (0x91, 0xD1)
_ALL_TAGS = _MAINNET_TAGS + _TEST_ONLY_TAGS

#: Nano is stored as a signed 64-bit integer (docs/02 architecture contract).
NANO_MAX = 2**63 - 1
_DECIMAL = re.compile(r"[0-9]{1,40}")

#: The synthetic unowned fixture receiver the manager provisions for mock demos.
SYNTHETIC_RECEIVER = "0:" + "1" * 64


class _RecordError(ValueError):
    """Internal: a chain record is malformed or outside the supported profile."""


def _rfc3339(value: int) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


def _decode_friendly(address: str) -> tuple[int, int, bytes]:
    """Validate a 48-character friendly address and return (tag, workchain, hash)."""
    try:
        wire = base64.urlsafe_b64decode(address)
    except (binascii.Error, ValueError) as exc:
        raise DomainError(f"friendly address is not decodable: {exc}") from None
    if len(wire) != 36:
        raise DomainError("friendly address has an unexpected length")
    tag = wire[0]
    if tag not in _ALL_TAGS:
        raise DomainError(f"unsupported address tag {tag:#04x}")
    if wire[1] not in (0, 255):
        raise DomainError("unsupported workchain in address")
    if binascii.crc_hqx(wire[:34], 0) != int.from_bytes(wire[34:], "big"):
        raise DomainError("address checksum mismatch")
    workchain = int.from_bytes(wire[1:2], "big", signed=True)
    return tag, workchain, wire[2:34]


def canonical_address(address: str) -> str:
    """Return the canonical lowercase raw ``workchain:hex`` form of an address.

    Accepts canonical raw addresses and checksum-validated friendly addresses of
    any documented tag. Raises :class:`DomainError` for anything else; the tag
    never implies network safety by itself.
    """
    if not isinstance(address, str):
        raise DomainError("address must be a string")
    if _RAW_ADDRESS.fullmatch(address):
        return address.lower()
    if _FRIENDLY_ADDRESS.fullmatch(address):
        tag, workchain, account = _decode_friendly(address)
        if tag in _ALL_TAGS:
            return f"{workchain}:{account.hex()}"
    raise DomainError("invalid or unsupported address")


def _encode_test_only(canonical: str) -> str:
    """Encode a canonical raw address into a bounceable test-only friendly form."""
    workchain_s, _, hex_part = canonical.partition(":")
    workchain = int(workchain_s)
    payload = bytes([0x91, workchain & 0xFF]) + bytes.fromhex(hex_part)
    wire = payload + binascii.crc_hqx(payload, 0).to_bytes(2, "big")
    return base64.urlsafe_b64encode(wire).decode("ascii")


def parse_nano(value: object, *, allow_zero: bool = False) -> int:
    """Parse a decimal-string nano amount into an exact int, rejecting anything else."""
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        raise DomainError("nano amount must be a decimal string")
    amount = int(value)
    if amount > NANO_MAX:
        raise DomainError("nano amount exceeds the 64-bit bound")
    if amount == 0 and not allow_zero:
        raise DomainError("nano amount must be positive")
    if amount < 0:
        raise DomainError("nano amount must not be negative")
    return amount


def format_gram(nano: int) -> str:
    """Format an exact integer nano amount as a decimal GRAM string (1 GRAM = 1e9)."""
    if isinstance(nano, bool) or not isinstance(nano, int):
        raise DomainError("nano amount must be an integer")
    if nano < 0:
        raise DomainError("nano amount must not be negative")
    digits = str(nano).zfill(10)
    whole = digits[:-9] or "0"
    fraction = digits[-9:].rstrip("0")
    return f"{whole}.{fraction}" if fraction else whole


def payment_links(address: str, amount_nano: int, code: str) -> dict:
    """Build ``ton_uri`` and ``tonkeeper_https`` links for an exact remainder.

    ``address`` is the canonical receiver stored by the engine (raw form, or a
    checksum-validated test-only friendly form). Mainnet-flagged friendly
    addresses are rejected for link generation. ``amount_nano`` must be a
    positive int and ``code`` one complete permanent order code; the links carry
    the exact amount and the full code, never a shortened reference.
    """
    if isinstance(amount_nano, bool) or not isinstance(amount_nano, int):
        raise DomainError("amount_nano must be an integer")
    if not 0 < amount_nano <= NANO_MAX:
        raise DomainError("amount_nano must be a positive 64-bit integer")
    if not isinstance(code, str) or not ORDER_CODE.fullmatch(code):
        raise DomainError("full order code is malformed")
    if _FRIENDLY_ADDRESS.fullmatch(address) and not _RAW_ADDRESS.fullmatch(address):
        tag, _, _ = _decode_friendly(address)  # raises a safe error if undecodable
        if tag in _MAINNET_TAGS:
            raise DomainError("mainnet-flagged address rejected for payment links")
    canonical = canonical_address(address)
    suffix = f"/transfer/{_encode_test_only(canonical)}?" + urlencode(
        {"amount": str(amount_nano), "text": code}
    )
    return {
        "ton_uri": "ton:/" + suffix,
        "tonkeeper_https": "https://app.tonkeeper.com" + suffix,
    }


def _chain_uint(value: object, *, allow_zero: bool = False, maximum: int = NANO_MAX) -> int:
    """Strictly parse a decimal-string field from chain data (no bools/floats)."""
    if not isinstance(value, str) or not _DECIMAL.fullmatch(value):
        raise _RecordError("expected a decimal string")
    number = int(value)
    if number > maximum:
        raise _RecordError("value exceeds the 64-bit bound")
    if number == 0 and not allow_zero:
        raise _RecordError("value must be positive")
    return number


def _hash_hex(value: object) -> str:
    if not isinstance(value, str):
        raise _RecordError("transaction hash must be a base64 string")
    try:
        decoded = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError):
        raise _RecordError("transaction hash is not valid base64") from None
    if len(decoded) != 32:
        raise _RecordError("expected a 256-bit transaction hash")
    return decoded.hex()


def _unsupported(reason: str) -> NormalizedTransaction:
    return NormalizedTransaction(disposition="unsupported", payment=None, reason=reason)


def _skip(reason: str) -> NormalizedTransaction:
    return NormalizedTransaction(disposition="skip", payment=None, reason=reason)


def normalize_transaction(
    tx: dict, account: str, observed_at: str | None = None
) -> NormalizedTransaction:
    """Classify one raw toncenter v3 record for the configured receiving account.

    Dispositions:

    * ``accepted``: the record matches the narrow verified incoming profile
      (probes/ton). Returns a :class:`PaymentObservation`; the comment is the
      decoded text as-is (comment/code extraction and allocation belong to the
      engine). This is chain-acceptance evidence only, never a settlement,
      balance-retention or allocation claim.
    * ``skip``: an apparently valueless record (external inbound message with
      null/zero value, or an exact zero-value internal message to this
      account). A non-credit candidate only, never payment evidence and never
      by itself permission to advance (docs/34: null fields are insufficient).
    * ``unsupported``: anything else, including every unresolved phase, payload
      or metadata deviation. Blocks checkpoint advancement (fail closed).

    Configuration errors (bad ``account``/``observed_at`` arguments) raise
    :class:`DomainError`; bad chain data never raises, it classifies.
    """
    if not isinstance(account, str):
        raise DomainError("account must be a string address")
    canonical = canonical_address(account)  # DomainError = configuration error
    if observed_at is not None and not isinstance(observed_at, str):
        raise DomainError("observed_at must be an RFC 3339 string or None")
    if not isinstance(tx, dict):
        return _unsupported("record is not an object")
    try:
        return _normalize_record(tx, canonical, observed_at)
    except _RecordError as exc:
        return _unsupported(str(exc))


def _data_canonical(value: object) -> str:
    """Canonicalize a chain-data address field; failures classify, never raise."""
    if not isinstance(value, str):
        raise _RecordError("address field is missing or not a string")
    try:
        return canonical_address(value)
    except DomainError:
        raise _RecordError("address field is invalid") from None


def _normalize_record(
    tx: dict, canonical: str, observed_at: str | None
) -> NormalizedTransaction:
    if _data_canonical(tx.get("account")) != canonical:
        raise _RecordError("record reports a different account")

    tx_hash = _hash_hex(tx.get("hash"))
    tx_lt = str(_chain_uint(tx.get("lt"), allow_zero=True, maximum=2**64 - 1))

    description = tx.get("description")
    if not isinstance(description, dict):
        raise _RecordError("record has no description")
    if description.get("type") != "ord":
        raise _RecordError("record is not an ordinary transaction")
    if description.get("destroyed") is not False:
        raise _RecordError("account was destroyed in this record")
    if description.get("aborted") is not False:
        raise _RecordError("transaction was aborted")
    if description.get("bounce") is not None:
        raise _RecordError("bounce phase present")
    if tx.get("finality") != "finalized":
        raise _RecordError("record is not finalized")
    if tx.get("emulated") is not False:
        raise _RecordError("record is emulated")

    msg = tx.get("in_msg")
    if not isinstance(msg, dict):
        raise _RecordError("record has no inbound message")
    if msg.get("bounced") is not False:
        raise _RecordError("inbound message is a bounce return")
    if msg.get("value_extra_currencies") != {}:
        raise _RecordError("extra currencies attached to the inbound message")
    if _data_canonical(msg.get("destination")) != canonical:
        raise _RecordError("inbound message is addressed elsewhere")
    source = msg.get("source")
    source = None if source is None else _data_canonical(source)
    value = msg.get("value")

    if source is None:
        # External inbound message: provably carries no incoming value.
        if value is not None and _chain_uint(value, allow_zero=True) != 0:
            raise _RecordError("external message reports attached value")
        return _skip("external message with no incoming value")

    # Internal inbound message to this account.
    if value is None:
        raise _RecordError("internal message without a value field")
    amount = _chain_uint(value, allow_zero=True)
    if amount == 0:
        return _skip("zero-value internal message")

    credit = (description.get("credit_ph") or {}).get("credit") if isinstance(
        description.get("credit_ph"), dict
    ) else None
    if credit is None:
        raise _RecordError("credit phase missing")
    if _chain_uint(credit) != amount:
        raise _RecordError("credited value does not match the message value")

    compute = description.get("compute_ph")
    if not isinstance(compute, dict):
        raise _RecordError("compute phase missing")
    if compute.get("skipped") is not False or compute.get("success") is not True:
        raise _RecordError("compute phase skipped or failed")

    action = description.get("action")
    if not isinstance(action, dict):
        raise _RecordError("action phase missing")
    if (
        action.get("success") is not True
        or action.get("valid") is not True
        or action.get("no_funds") is not False
    ):
        raise _RecordError("action phase failed or was omitted")

    comment = _decode_comment(msg)
    now = tx.get("now")
    if isinstance(now, bool) or not isinstance(now, int):
        raise _RecordError("chain time missing or malformed")

    try:
        chain_time = _rfc3339(now)
    except (ValueError, OverflowError, OSError):
        raise _RecordError("chain time is outside the supported timestamp range") from None
    observation = PaymentObservation(
        receiving_account=canonical,
        tx_hash=tx_hash,
        tx_lt=tx_lt,
        chain_time=chain_time,
        amount_nano=amount,
        comment=comment,
        network="testnet",
        observed_at=observed_at,
    )
    return NormalizedTransaction(disposition="accepted", payment=observation, reason="")


def _decode_comment(msg: dict) -> str | None:
    """Recognize only the verified plain payload shapes; everything else fails closed."""
    content = msg.get("message_content")
    if not isinstance(content, dict):
        raise _RecordError("message payload metadata missing")
    decoded = content.get("decoded")
    if not isinstance(decoded, dict):
        raise _RecordError("message payload is not decoded")
    if decoded.get("@type") == "empty_cell" and msg.get("opcode", "absent") is None:
        return None
    if decoded.get("@type") != "text_comment":
        raise _RecordError("payload is not a plain text comment")
    comment = decoded.get("comment")
    if not isinstance(comment, str):
        raise _RecordError("text comment is malformed")
    if msg.get("opcode") != "0x00000000":
        raise _RecordError(f"non-plain opcode {msg.get('opcode')!r} with a text payload")
    return comment
