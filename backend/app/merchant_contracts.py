"""M9 multi-merchant contract constants (docs/72). Manager-owned: change only through the manager.

Mirrors ``g2-app/src/merchant-contract.ts``. Constants only; no logic.
"""
from __future__ import annotations

CAPABILITY = "merchants"

MERCHANT_SCHEMA_VERSION = 6
MERCHANT_RULE_VERSION = "till-multi-merchant.v1"

#: Merchant console key: prefix + token_urlsafe(32) (43 chars). Stored only as SHA-256 hex.
MERCHANT_KEY_PREFIX = "till_mk_"
MERCHANT_KEY_LENGTH = len(MERCHANT_KEY_PREFIX) + 43

#: Telegram deep-link payload: "m_" + 12 chars of [a-z2-9]. Legacy "s_1" is accepted for seller 1 only.
ONBOARDING_PREFIX = "m_"
ONBOARDING_SLUG_LENGTH = 12
ONBOARDING_SLUG_ALPHABET = "abcdefghijklmnopqrstuvwxyz23456789"
LEGACY_ONBOARDING_PAYLOAD = "s_1"

DISPLAY_NAME_MAX = 64
TIMEZONE_MAX = 64
DEFAULT_MIGRATED_TIMEZONE = "Asia/Dubai"  # the pre-M9 fixed business timezone
MERCHANT_STATUSES = ("active", "suspended")

#: Registration rate limit (per process).
REGISTER_LIMIT = 5
REGISTER_WINDOW_S = 600

#: Seed-phrase heuristic: this many or more whitespace-separated words is refused.
SEED_PHRASE_MIN_WORDS = 12
KEY_MATERIAL_MESSAGE = ("Till never needs a seed phrase or private key. "
                        "Enter only your receiving wallet address.")

#: Stable error codes: ``{"detail": {"code": ..., "message": ...}}``.
MERCHANT_ERROR_CODES = (
    "invalid_display_name", "invalid_timezone", "invalid_wallet", "seed_phrase_refused",
    "private_key_refused", "wallet_in_use", "wallet_immutable", "unauthorized", "merchant_inactive",
    "rate_limited", "unsupported_field", "invalid_request",  # docs/75 F-3: malformed/oversized body
)

#: MerchantProfile / MerchantSummary field names (docs/72 §5).
PROFILE_FIELDS = ("id", "display_name", "wallet_address", "wallet_short", "timezone", "status",
                  "onboarding_payload", "onboarding_link", "created_at")
SUMMARY_FIELDS = ("id", "display_name", "wallet_short", "timezone")

ROUTE_REGISTER = "/merchants/register"
ROUTE_ME = "/merchant/me"
ROUTE_PROFILE = "/merchant/profile"
ROUTE_PAIRING_CODE = "/merchant/pairing-code"
ROUTE_REVOKE_SESSIONS = "/merchant/sessions/revoke"
ROUTE_LOGOUT = "/session/logout"

#: Two-merchant fixture (docs/72 §9).
FIXTURE_MERCHANT_2_NAME = "Noor Bakery (SIMULATION)"
FIXTURE_MERCHANT_2_TIMEZONE = "Europe/London"
FIXTURE_SHARED_CUSTOMERS = ("alex", "maria_santos")
FIXTURE_MERCHANT_2_ONLY = ("lina_k",)

#: S-1 (docs/72 §8): words allowed in a pure amount correction, besides number words, digits and units.
#: "bill" and "invoice" are deliberately absent (they double as names).
CORRECTION_WORDS = frozenset({
    "actually", "make", "that", "it", "change", "to", "instead", "no", "sorry", "please", "the",
    "amount", "okay", "ok", "um", "uh", "wait", "set", "charge", "a", "of", "oh", "so", "and",
    "just", "let's", "lets", "be", "should", "is", "now", "then", "only", "rather", "correction",
})
