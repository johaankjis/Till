"""Till public application configuration (Milestone 4, docs/19-milestone-4-contracts.md).

``AppConfig`` is a frozen, validated description of *public* settings only. It
never loads, discovers or stores credentials: provider keys and bot tokens are
supplied separately by the operator-approved composition. Validation errors are
``ValueError`` with fixed, actionable text that never echoes the rejected input.

Payment modes:

* ``mock`` (default): offline simulation with the synthetic, unowned receiver.
  Plain HTTP is allowed so the local preview keeps working. A supplied receiver
  must be the synthetic one and ownership can never be acknowledged.
* ``testnet-demo``: real testnet payments to a separately provisioned receiver.
  Requires HTTPS public base URL and origins, an explicit test-only
  checksum-valid friendly receiver that is not the synthetic receiver, an
  explicit ``receiver_owned=True`` operator acknowledgement (never inferred),
  its own persistent database and conservative polling. The test-only address
  flag is a guard, not evidence of ownership.

``AppConfig.from_env(environ)`` reads only the documented public keys below from
an explicitly passed mapping; unknown keys are ignored and never inspected.

======================  ===========================================================
Key                     Meaning
======================  ===========================================================
TILL_MODE               ``mock`` or ``testnet-demo``
TON_NETWORK             must be ``testnet``
DATABASE_PATH           SQLite database path
PUBLIC_BASE_URL         public base URL for payment links (``https`` in testnet-demo)
ALLOWED_ORIGINS         comma-separated browser origins for CORS/WebSocket
TILL_RECEIVER_ADDRESS   test-only friendly receiver address (testnet-demo)
TILL_RECEIVER_OWNED     ``true``/``false``: operator acknowledges owning the receiver
TILL_POLL_INTERVAL      watcher polling interval in seconds (decimal)
TILL_TELEGRAM_BOT_USERNAME  optional public bot username for merchant onboarding links (M9)
======================  ===========================================================

Blank values are treated as unset.
"""
from __future__ import annotations

import base64
import binascii
import ipaddress
import math
import os
import re
from dataclasses import dataclass, field
from typing import Any, Mapping
from urllib.parse import urlsplit

from . import payments
from .contracts import DomainError

__all__ = [
    "AppConfig",
    "MODES",
    "MOCK",
    "TESTNET_DEMO",
    "DEFAULT_DATABASE_PATH",
    "DEFAULT_PUBLIC_BASE_URL",
    "DEFAULT_ORIGINS",
    "ENV_KEYS",
    "MIN_POLL_INTERVAL",
    "MAX_POLL_INTERVAL",
    "MIN_TESTNET_POLL_INTERVAL",
]

MOCK = "mock"
TESTNET_DEMO = "testnet-demo"
MODES = (MOCK, TESTNET_DEMO)

DEFAULT_DATABASE_PATH = "./till.db"
DEFAULT_PUBLIC_BASE_URL = "http://127.0.0.1:8000"
DEFAULT_ORIGINS = ("http://127.0.0.1:5173", "http://localhost:5173")
DEFAULT_POLL_INTERVAL = 0.5

MIN_POLL_INTERVAL = 0.05
MAX_POLL_INTERVAL = 3600.0
#: Live polling uses the shared anonymous testnet API; stay conservative.
MIN_TESTNET_POLL_INTERVAL = 1.0
MAX_ORIGINS = 16
MAX_URL_LENGTH = 512
MAX_PATH_LENGTH = 4096

ENV_KEYS = (
    "TILL_MODE",
    "TON_NETWORK",
    "DATABASE_PATH",
    "PUBLIC_BASE_URL",
    "ALLOWED_ORIGINS",
    "TILL_RECEIVER_ADDRESS",
    "TILL_RECEIVER_OWNED",
    "TILL_POLL_INTERVAL",
    "TILL_TELEGRAM_BOT_USERNAME",
)

_TEST_ONLY_TAGS = (0x91, 0xD1)
_FRIENDLY = re.compile(r"[A-Za-z0-9_-]{48}")
_HOST = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)*")
_PATH = re.compile(r"(?:/[A-Za-z0-9._~-]+)*/?")
_POLL = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6})?")
_LOCAL_NAMES = ("localhost", "localhost.localdomain")


def _fail(message: str) -> ValueError:
    return ValueError(message)


def _split_url(value: object, what: str, env: str) -> Any:
    """Shared URL screening: string, bounded, printable ASCII, http(s), no credentials."""
    if not isinstance(value, str) or not value:
        raise _fail(f"{what} must be a non-empty URL string ({env})")
    if len(value) > MAX_URL_LENGTH or not value.isascii() or any(
            ch.isspace() or not ch.isprintable() or ch in "<>\"'\\`" for ch in value):
        raise _fail(f"{what} contains unsupported characters or is too long ({env})")
    try:
        parts = urlsplit(value)
        port = parts.port
    except ValueError:
        raise _fail(f"{what} is not a valid URL ({env})") from None
    if parts.scheme not in ("http", "https"):
        raise _fail(f"{what} must use http or https ({env})")
    if "@" in parts.netloc or parts.username is not None or parts.password is not None:
        raise _fail(f"{what} must not contain credentials ({env})")
    if "*" in value:
        raise _fail(f"{what} must not contain wildcards ({env})")
    if parts.query or parts.fragment or "?" in value or "#" in value:
        raise _fail(f"{what} must not contain a query or fragment ({env})")
    host = parts.hostname or ""
    if not host:
        raise _fail(f"{what} must include a host ({env})")
    if not (_HOST.fullmatch(host) or _ip(host) is not None):
        raise _fail(f"{what} host is not a valid DNS name or IP address ({env})")
    if port == 0:
        raise _fail(f"{what} port is invalid ({env})")
    return parts


def _ip(host: str) -> ipaddress.IPv4Address | ipaddress.IPv6Address | None:
    try:
        return ipaddress.ip_address(host)
    except ValueError:
        return None


def _is_public_host(host: str) -> bool:
    """False for loopback/private/link-local/unspecified literals and local names."""
    host = host.lower().rstrip(".")
    address = _ip(host)
    if address is not None:
        return address.is_global
    if host in _LOCAL_NAMES or host.endswith((".localhost", ".local", ".internal")):
        return False
    return "." in host  # single-label names only resolve on local networks


def _validate_base_url(value: object, mode: str) -> str:
    env = "PUBLIC_BASE_URL"
    parts = _split_url(value, "Public base URL", env)
    if not _PATH.fullmatch(parts.path or ""):
        raise _fail(f"Public base URL path may only contain plain path segments ({env})")
    if mode == TESTNET_DEMO:
        if parts.scheme != "https":
            raise _fail(f"testnet-demo requires an https public base URL ({env})")
        if not _is_public_host(parts.hostname or ""):
            raise _fail(f"testnet-demo requires a publicly reachable host, not a local or private one ({env})")
    return value.rstrip("/") if parts.path not in ("", "/") else f"{parts.scheme}://{parts.netloc}"


def _validate_origin(value: object, mode: str) -> str:
    env = "ALLOWED_ORIGINS"
    if value == "null":
        raise _fail(f"Allowed origins must not include the opaque null origin ({env})")
    parts = _split_url(value, "Allowed origin", env)
    if parts.path not in ("",):
        raise _fail(f"Allowed origins must be scheme://host[:port] without a path ({env})")
    if mode == TESTNET_DEMO and parts.scheme != "https":
        raise _fail(f"testnet-demo requires https allowed origins ({env})")
    netloc = parts.netloc.lower()
    return f"{parts.scheme}://{netloc}"


def _validate_origins(value: object, mode: str) -> tuple[str, ...]:
    if isinstance(value, (str, bytes)) or not isinstance(value, (tuple, list)):
        raise _fail("Allowed origins must be a tuple of origin strings (ALLOWED_ORIGINS)")
    if not 1 <= len(value) <= MAX_ORIGINS:
        raise _fail(f"Configure between 1 and {MAX_ORIGINS} allowed origins (ALLOWED_ORIGINS)")
    origins = tuple(_validate_origin(item, mode) for item in value)
    if len(set(origins)) != len(origins):
        raise _fail("Allowed origins must not contain duplicates (ALLOWED_ORIGINS)")
    return origins


def _test_only_tag(address: str) -> bool:
    if not _FRIENDLY.fullmatch(address):
        return False
    try:
        wire = base64.urlsafe_b64decode(address)
    except (binascii.Error, ValueError):
        return False
    return len(wire) == 36 and wire[0] in _TEST_ONLY_TAGS


def _validate_receiver(address: object, owned: object, mode: str) -> str | None:
    env = "TILL_RECEIVER_ADDRESS"
    if type(owned) is not bool:
        raise _fail("Receiver ownership acknowledgement must be exactly true or false (TILL_RECEIVER_OWNED)")
    if address is None:
        if mode == TESTNET_DEMO:
            raise _fail(f"testnet-demo requires the separately provisioned Till-owned testnet receiver ({env})")
        if owned:
            raise _fail("Receiver ownership cannot be acknowledged without a receiver (TILL_RECEIVER_OWNED)")
        return None
    if not isinstance(address, str):
        raise _fail(f"Receiver address must be a string ({env})")
    try:
        canonical = payments.canonical_address(address)
    except (DomainError, ValueError):
        raise _fail(f"Receiver address is not a valid checksummed TON address ({env})") from None
    if mode == MOCK:
        if canonical != payments.SYNTHETIC_RECEIVER:
            raise _fail(f"mock mode only uses the synthetic unowned receiver; real receivers need testnet-demo ({env})")
        if owned:
            raise _fail("The synthetic mock receiver is unowned; do not acknowledge ownership (TILL_RECEIVER_OWNED)")
        return canonical
    if not _test_only_tag(address):
        raise _fail(f"testnet-demo requires a test-only (testnet-flagged) checksummed friendly address ({env})")
    if canonical == payments.SYNTHETIC_RECEIVER:
        raise _fail(f"The synthetic mock receiver is unowned and must never receive real payments ({env})")
    if owned is not True:
        raise _fail("testnet-demo requires explicit operator acknowledgement that Till owns the receiver "
                    "(TILL_RECEIVER_OWNED=true); ownership is never inferred")
    return canonical


def _validate_database(value: object, mode: str) -> str:
    env = "DATABASE_PATH"
    if isinstance(value, os.PathLike):
        value = os.fspath(value)
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise _fail(f"Database path must be a non-empty path without surrounding spaces ({env})")
    if len(value) > MAX_PATH_LENGTH or "\x00" in value or not value.isprintable():
        raise _fail(f"Database path contains unsupported characters or is too long ({env})")
    if mode == TESTNET_DEMO:
        if value == ":memory:" or value.startswith("file:"):
            raise _fail(f"testnet-demo requires a persistent database file, not memory or URI storage ({env})")
        if os.path.normpath(value) == os.path.normpath(DEFAULT_DATABASE_PATH):
            raise _fail(f"testnet-demo requires its own database, separate from the mock default ./till.db ({env})")
    return value


def _validate_poll(value: object, mode: str) -> float:
    env = "TILL_POLL_INTERVAL"
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _fail(f"Polling interval must be a number of seconds ({env})")
    number = float(value)
    if not math.isfinite(number) or not MIN_POLL_INTERVAL <= number <= MAX_POLL_INTERVAL:
        raise _fail(f"Polling interval must be between {MIN_POLL_INTERVAL} and {MAX_POLL_INTERVAL:g} seconds ({env})")
    if mode == TESTNET_DEMO and number < MIN_TESTNET_POLL_INTERVAL:
        raise _fail(f"testnet-demo polling must be at least {MIN_TESTNET_POLL_INTERVAL:g} second to stay "
                    f"within conservative testnet API use ({env})")
    return number


@dataclass(frozen=True)
class AppConfig:
    """Validated public configuration; contains no credentials."""

    mode: str = MOCK
    network: str = "testnet"
    database_path: str = DEFAULT_DATABASE_PATH
    public_base_url: str = DEFAULT_PUBLIC_BASE_URL
    allowed_origins: tuple[str, ...] = DEFAULT_ORIGINS
    receiver_address: str | None = None
    receiver_owned: bool = False
    poll_interval: float = DEFAULT_POLL_INTERVAL
    #: M9 (docs/72 §6): public bot username for ``https://t.me/<bot>?start=m_<slug>``; ``None`` shows
    #: only the payload. Not a credential.
    telegram_bot_username: str | None = None
    _canonical_receiver: str | None = field(default=None, init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.mode, str) or self.mode not in MODES:
            raise _fail("Mode must be mock or testnet-demo (TILL_MODE)")
        if self.network != "testnet":
            raise _fail("Network must be exactly testnet; mainnet is not supported (TON_NETWORK)")
        mode = self.mode
        setter = object.__setattr__
        setter(self, "database_path", _validate_database(self.database_path, mode))
        setter(self, "public_base_url", _validate_base_url(self.public_base_url, mode))
        setter(self, "allowed_origins", _validate_origins(self.allowed_origins, mode))
        setter(self, "_canonical_receiver",
               _validate_receiver(self.receiver_address, self.receiver_owned, mode))
        setter(self, "poll_interval", _validate_poll(self.poll_interval, mode))
        if self.telegram_bot_username is not None:
            from .merchants import BOT_USERNAME_RE
            name = self.telegram_bot_username
            if not isinstance(name, str) or not BOT_USERNAME_RE.fullmatch(name.lstrip("@")):
                raise _fail("Telegram bot username must be 4-32 letters, digits or underscores "
                            "(TILL_TELEGRAM_BOT_USERNAME)")
            setter(self, "telegram_bot_username", name.lstrip("@"))

    # -- derived views ----------------------------------------------------

    @property
    def canonical_receiver(self) -> str | None:
        """Canonical raw ``workchain:hex`` receiver, or ``None`` in mock mode when not supplied."""
        return self._canonical_receiver

    @property
    def simulation(self) -> bool:
        """Payment provenance: ``True`` unless real testnet payments are configured."""
        return self.mode != TESTNET_DEMO

    def public_summary(self) -> dict[str, Any]:
        """Safe summary: no addresses, filesystem paths, credentials or customer data."""
        return {
            "mode": self.mode,
            "network": self.network,
            "simulation": self.simulation,
            "public_base_url_https": self.public_base_url.startswith("https://"),
            "allowed_origin_count": len(self.allowed_origins),
            "allowed_origins_https": all(o.startswith("https://") for o in self.allowed_origins),
            "receiver_configured": self._canonical_receiver is not None,
            "receiver_synthetic": self._canonical_receiver == payments.SYNTHETIC_RECEIVER,
            "receiver_owned_acknowledged": self.receiver_owned,
            "database_default": os.path.normpath(self.database_path) == os.path.normpath(DEFAULT_DATABASE_PATH),
            "poll_interval": self.poll_interval,
        }

    # -- explicit mapping input --------------------------------------------

    @classmethod
    def from_env(cls, environ: Mapping[str, str]) -> "AppConfig":
        """Build from an explicitly supplied mapping; reads only :data:`ENV_KEYS`.

        Pass the mapping deliberately (for example a filtered copy); this method
        never consults ``os.environ`` itself and ignores unknown keys.
        """
        if not isinstance(environ, Mapping):
            raise _fail("Configuration source must be an explicit mapping of public settings")

        def get(key: str) -> str | None:
            value = environ.get(key)
            if value is None:
                return None
            if not isinstance(value, str):
                raise _fail(f"Configuration value must be text ({key})")
            value = value.strip()
            return value or None

        kwargs: dict[str, Any] = {}
        if (mode := get("TILL_MODE")) is not None:
            kwargs["mode"] = mode
        if (network := get("TON_NETWORK")) is not None:
            kwargs["network"] = network
        if (database := get("DATABASE_PATH")) is not None:
            kwargs["database_path"] = database
        if (base := get("PUBLIC_BASE_URL")) is not None:
            kwargs["public_base_url"] = base
        if (origins := get("ALLOWED_ORIGINS")) is not None:
            kwargs["allowed_origins"] = tuple(item.strip() for item in origins.split(","))
        if (receiver := get("TILL_RECEIVER_ADDRESS")) is not None:
            kwargs["receiver_address"] = receiver
        if (owned := get("TILL_RECEIVER_OWNED")) is not None:
            lowered = owned.lower()
            if lowered not in ("true", "false"):
                raise _fail("Receiver ownership acknowledgement must be true or false (TILL_RECEIVER_OWNED)")
            kwargs["receiver_owned"] = lowered == "true"
        if (poll := get("TILL_POLL_INTERVAL")) is not None:
            if not _POLL.fullmatch(poll):
                raise _fail("Polling interval must be a plain decimal number of seconds (TILL_POLL_INTERVAL)")
            kwargs["poll_interval"] = float(poll)
        if (bot := get("TILL_TELEGRAM_BOT_USERNAME")) is not None:
            kwargs["telegram_bot_username"] = bot
        return cls(**kwargs)
