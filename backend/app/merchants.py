"""M9 merchant identity and configuration (docs/72 §2-§4): validation, slugs and console keys.

Pure helpers plus the error type shared by the engine, the HTTP routes and the operator CLI.
Nothing here logs, and no error message ever contains a submitted value: a rejected wallet
field may be key material (docs/72 §4), so every message is a fixed string.
"""
from __future__ import annotations

import functools
import hashlib
import re
import secrets
from typing import Any

from . import merchant_contracts as mc
from .contracts import DomainError

STATUS_ACTIVE, STATUS_SUSPENDED = mc.MERCHANT_STATUSES

_SLUG_RE = re.compile(rf"[{mc.ONBOARDING_SLUG_ALPHABET}]{{{mc.ONBOARDING_SLUG_LENGTH}}}")
_KEY_RE = re.compile(re.escape(mc.MERCHANT_KEY_PREFIX) + r"[A-Za-z0-9_-]{43}")
_RAW_WALLET_RE = re.compile(r"(0|-1):[0-9a-fA-F]{64}")
_FRIENDLY_RE = re.compile(r"[A-Za-z0-9_-]{48}")
_PRIVATE_KEY_RE = re.compile(r"(?:0x)?(?:[0-9a-fA-F]{64}|[0-9a-fA-F]{128})")
_TZ_RE = re.compile(r"[A-Za-z0-9_+\-/]{1,64}")

MSG_DISPLAY_NAME = f"Name must be 1-{mc.DISPLAY_NAME_MAX} printable characters"
MSG_TIMEZONE = "Time zone must be an IANA name such as Europe/London"
MSG_WALLET = "Enter a testnet receiving wallet address (raw 0:<64 hex> or a test-only friendly address)"
MSG_WALLET_IN_USE = "This wallet already belongs to another merchant"
MSG_WALLET_IMMUTABLE = "The wallet cannot be changed; register a new merchant for a new wallet"
MSG_UNAUTHORIZED = "Merchant key invalid"
MSG_INACTIVE = "Merchant is not active"
MSG_RATE_LIMITED = "Too many registrations; retry later"
MSG_UNSUPPORTED = "Unsupported field"


class MerchantError(DomainError):
    """A refused merchant request: stable ``code`` (``MERCHANT_ERROR_CODES``), HTTP ``status`` and a
    fixed message that never contains the submitted value."""

    def __init__(self, code: str, message: str, status: int = 400) -> None:
        if code not in mc.MERCHANT_ERROR_CODES:
            raise ValueError("unknown merchant error code")
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status

    def detail(self) -> dict:
        return {"code": self.code, "message": self.message}


# --------------------------------------------------------------------------- validation

def validate_display_name(value: Any) -> str:
    """The existing ``provision_seller`` rule: 1-64 printable characters after collapsing whitespace."""
    if not isinstance(value, str):
        raise MerchantError("invalid_display_name", MSG_DISPLAY_NAME)
    name = " ".join(value.split())
    if not 1 <= len(name) <= mc.DISPLAY_NAME_MAX or not name.isprintable():
        raise MerchantError("invalid_display_name", MSG_DISPLAY_NAME)
    return name


#: Zones usable without a system/tzdata time-zone database: the pre-M9 fixed zone (Dubai has had no DST
#: since the 1970s) and UTC. Only used when ``zoneinfo.available_timezones()`` is empty.
_FALLBACK_ZONES = {"Asia/Dubai": (4, "Asia/Dubai"), "UTC": (0, "UTC")}


@functools.lru_cache(maxsize=1)
def _zones() -> frozenset[str]:
    import zoneinfo
    return frozenset(zoneinfo.available_timezones()) or frozenset(_FALLBACK_ZONES)


def is_valid_timezone(value: Any) -> bool:
    return (isinstance(value, str) and len(value) <= mc.TIMEZONE_MAX and _TZ_RE.fullmatch(value) is not None
            and value in _zones())


def validate_timezone(value: Any) -> str:
    if not is_valid_timezone(value):
        raise MerchantError("invalid_timezone", MSG_TIMEZONE)
    return value


def zone(name: str):
    """``ZoneInfo`` for a stored (already validated) name; a fixed offset for the fallback zones when the
    host has no time-zone database."""
    from zoneinfo import ZoneInfo, ZoneInfoNotFoundError
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        if name not in _FALLBACK_ZONES:
            raise
        from datetime import timedelta, timezone
        hours, label = _FALLBACK_ZONES[name]
        return timezone(timedelta(hours=hours), label)


def validate_wallet(value: Any) -> str:
    """Canonical raw ``workchain:hex`` of a receiving address (docs/72 §4).

    Key material is refused first and never echoed: 12 or more words is a seed phrase; bare 64 or
    128 hex characters (no workchain) is a private key. A friendly address must pass the existing
    ``payments.canonical_address`` checks (base64url, CRC) and carry a test-only tag (mainnet flags
    are refused)."""
    from . import payments
    if not isinstance(value, str) or len(value) > 4096:
        raise MerchantError("invalid_wallet", MSG_WALLET)
    text = value.strip()
    if len(text.split()) >= mc.SEED_PHRASE_MIN_WORDS:
        raise MerchantError("seed_phrase_refused", mc.KEY_MATERIAL_MESSAGE)
    if _PRIVATE_KEY_RE.fullmatch(text):
        raise MerchantError("private_key_refused", mc.KEY_MATERIAL_MESSAGE)
    if _RAW_WALLET_RE.fullmatch(text):
        return text.lower()
    if _FRIENDLY_RE.fullmatch(text):
        try:
            tag = payments._decode_friendly(text)[0]
            canonical = payments.canonical_address(text)
        except DomainError:
            raise MerchantError("invalid_wallet", MSG_WALLET) from None
        if tag not in payments._TEST_ONLY_TAGS:
            raise MerchantError("invalid_wallet", MSG_WALLET)
        return canonical
    raise MerchantError("invalid_wallet", MSG_WALLET)


def refuse_secret_like(value: Any) -> None:
    """M11 (docs/84): refuse operator text that looks like key material or a Till credential before any
    database or service access. Fixed messages only; the value is never echoed."""
    if not isinstance(value, str):
        return
    text = value.strip()
    if len(text.split()) >= mc.SEED_PHRASE_MIN_WORDS:
        raise MerchantError("seed_phrase_refused", mc.KEY_MATERIAL_MESSAGE)
    for token in text.split():
        if _PRIVATE_KEY_RE.fullmatch(token) or token.startswith(mc.MERCHANT_KEY_PREFIX) \
                or re.fullmatch(r"[0-9]{6,}:[A-Za-z0-9_-]{30,}", token):  # also a Telegram bot token shape
            raise MerchantError("private_key_refused", mc.KEY_MATERIAL_MESSAGE)


def wallet_short(address: str) -> str:
    """``"0:abcd…wxyz"`` (docs/72 §5)."""
    workchain, _, account = address.partition(":")
    return f"{workchain}:{account[:4]}…{account[-4:]}"


# --------------------------------------------------------------------------- slugs and keys

def new_slug() -> str:
    return "".join(secrets.choice(mc.ONBOARDING_SLUG_ALPHABET) for _ in range(mc.ONBOARDING_SLUG_LENGTH))


def unused_slug(conn) -> str:
    """A fresh slug not used by any profile (retries on the astronomically unlikely collision)."""
    for _ in range(32):
        slug = new_slug()
        if conn.execute("SELECT 1 FROM merchant_profiles WHERE onboarding_slug = ?", (slug,)).fetchone() is None:
            return slug
    raise RuntimeError("could not allocate a unique onboarding slug")


def is_slug(value: Any) -> bool:
    return isinstance(value, str) and _SLUG_RE.fullmatch(value) is not None


def new_key() -> str:
    """A fresh merchant console key: ``till_mk_`` + ``token_urlsafe(32)`` (43 characters)."""
    key = mc.MERCHANT_KEY_PREFIX + secrets.token_urlsafe(32)
    assert len(key) == mc.MERCHANT_KEY_LENGTH
    return key


def is_key_shape(value: Any) -> bool:
    return isinstance(value, str) and len(value) == mc.MERCHANT_KEY_LENGTH and _KEY_RE.fullmatch(value) is not None


def key_hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def onboarding_payload(slug: str) -> str:
    return mc.ONBOARDING_PREFIX + slug


def onboarding_link(slug: str, bot_username: str | None) -> str | None:
    if not bot_username:
        return None
    return f"https://t.me/{bot_username}?start={onboarding_payload(slug)}"


def parse_onboarding_payload(text: Any) -> tuple[str, Any] | None:
    """``("slug", slug)`` for ``m_<slug>``, ``("legacy", 1)`` for ``s_1``; anything else ``None``."""
    if not isinstance(text, str):
        return None
    if text == mc.LEGACY_ONBOARDING_PAYLOAD:
        return "legacy", 1
    if text.startswith(mc.ONBOARDING_PREFIX) and is_slug(text[len(mc.ONBOARDING_PREFIX):]):
        return "slug", text[len(mc.ONBOARDING_PREFIX):]
    return None


#: Telegram bot usernames: 5-32 characters, letters, digits and underscores, ending in "bot".
BOT_USERNAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_]{3,31}")


def profile_dict(row: Any, bot_username: str | None = None) -> dict:
    """``MerchantProfile`` (docs/72 §5) from a joined sellers/merchant_profiles row."""
    result = {
        "id": row["id"],
        "display_name": row["display_name"],
        "wallet_address": row["wallet_address"],
        "wallet_short": wallet_short(row["wallet_address"]),
        "timezone": row["timezone"],
        "status": row["status"],
        "onboarding_payload": onboarding_payload(row["onboarding_slug"]),
        "onboarding_link": onboarding_link(row["onboarding_slug"], bot_username),
        "created_at": row["created_at"],
    }
    assert tuple(result) == mc.PROFILE_FIELDS
    return result


def summary_dict(profile: dict) -> dict:
    """``MerchantSummary`` (docs/72 §5) from a profile dict."""
    return {key: profile[key] for key in mc.SUMMARY_FIELDS}
