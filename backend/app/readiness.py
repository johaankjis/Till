"""Till readiness diagnostics (Milestone 4, docs/19-milestone-4-contracts.md).

``readiness_report`` turns validated public configuration plus explicit
capability flags supplied by the composition into a fixed, safe dictionary.

It performs no requests and reads no files, environment or credentials.
"Configured" therefore never means "live verified": every provider entry
carries ``live_verified: False`` and the report states its evidence scope.
It contains no credentials, receiver addresses, database paths, URLs,
customer identifiers or tokens.

``check_database_alignment`` is a compatible addition for the startup
composition: it rejects a database whose provisioned receiver or checkpoint
does not match the configuration *before* any service is contacted.
"""
from __future__ import annotations

from typing import Any

from . import payments
from .config import MOCK, TESTNET_DEMO, AppConfig
from .contracts import DomainError

__all__ = ["readiness_report", "check_database_alignment", "WATCHER_STATUSES", "EVIDENCE_SCOPE"]

WATCHER_STATUSES = ("uninitialized", "catching_up", "healthy", "error", "provider_lagging")
EVIDENCE_SCOPE = ("Configuration and local state only. This diagnostic performs no external check; "
                  "configured providers are not live-verified.")

_WATCHER_ACTIONS = {
    "uninitialized": ("watcher_uninitialized",
                      "Provision the seller and its verified watcher checkpoint, then start the watcher; "
                      "charges stay disabled until it is healthy."),
    "catching_up": ("watcher_catching_up",
                    "Watcher is catching up with receiver history; charges stay disabled until it is healthy."),
    "error": ("watcher_error",
              "Watcher reported an error; check testnet connectivity and receiver history. "
              "The checkpoint is never reset; charges stay disabled until it is healthy."),
    "provider_lagging": ("watcher_provider_lagging",
                         "The testnet provider's transaction listing is behind the verified account head "
                         "(delayed indexing). Till retries from the same checkpoint; nothing is skipped or reset. "
                         "Charges stay disabled until it is healthy."),
    "unknown": ("watcher_unknown",
                "Watcher status is not recognized; charges stay disabled until it reports healthy."),
}


def _flag(value: object, name: str) -> bool:
    if type(value) is not bool:
        raise ValueError(f"{name} must be exactly true or false")
    return value


def _requirement(rid: str, component: str, message: str, *, blocking: bool) -> dict[str, Any]:
    return {"id": rid, "component": component, "blocking": blocking, "message": message}


def readiness_report(config: AppConfig, *, telegram_configured: bool = False, deepgram_configured: bool = False,
                     parser_configured: bool = False, verified_audio: bool = False,
                     watcher_status: str = "uninitialized") -> dict:
    """Return fixed, safe readiness diagnostics for ``config``.

    ``ready`` means the selected payment mode has every *configured* prerequisite
    for charges; it is never a claim of live verification. Voice is reported
    independently: offline voice simulation is always available, live voice is
    configured only with Deepgram, parser and verified audio format together.
    """
    if not isinstance(config, AppConfig):
        raise ValueError("readiness_report requires a validated AppConfig")
    telegram = _flag(telegram_configured, "telegram_configured")
    deepgram = _flag(deepgram_configured, "deepgram_configured")
    parser = _flag(parser_configured, "parser_configured")
    audio = _flag(verified_audio, "verified_audio")
    watcher = watcher_status if isinstance(watcher_status, str) and watcher_status in WATCHER_STATUSES \
        else "unknown"
    live_payments = config.mode == TESTNET_DEMO
    requirements: list[dict[str, Any]] = []

    # -- payments ---------------------------------------------------------
    receiver = config.canonical_receiver
    payment_entry = {
        "provider": "toncenter-testnet" if live_payments else "mock-chain",
        "configured": receiver is not None if live_payments else True,
        "simulation": not live_payments,
        "live_verified": False,
        "receiver": {
            "configured": receiver is not None,
            "synthetic": receiver == payments.SYNTHETIC_RECEIVER if receiver is not None else not live_payments,
            "owned_acknowledged": config.receiver_owned,
            "ownership_verified": False,
        },
    }
    if live_payments:
        requirements.append(_requirement(
            "receiver_ownership_unverified", "payments",
            "Receiver ownership is the operator's acknowledgement; Till does not verify it. Confirm the "
            "provisioned testnet receiver is Till-owned before sending test funds.", blocking=False))
        requirements.append(_requirement(
            "payments_live_check", "payments",
            "Testnet chain access is configured, not verified. Run the separately authorized live check "
            "before relying on payment detection.", blocking=False))
    else:
        requirements.append(_requirement(
            "payments_simulated", "payments",
            "Mock mode: payments and the receiver are simulated. Never fund the synthetic receiver.",
            blocking=False))

    # -- watcher ----------------------------------------------------------
    watcher_entry = {"status": watcher, "healthy": watcher == "healthy", "simulation": not live_payments}
    if watcher != "healthy":
        rid, message = _WATCHER_ACTIONS[watcher]
        requirements.append(_requirement(rid, "watcher", message, blocking=True))

    # -- Telegram ---------------------------------------------------------
    if live_payments:
        telegram_entry = {"provider": "telegram-bot-api", "configured": telegram, "simulation": False,
                          "live_verified": False}
        if not telegram:
            requirements.append(_requirement(
                "telegram_not_configured", "telegram",
                "Provide the Telegram bot credentials through the operator-approved startup procedure; "
                "testnet-demo payment requests cannot be delivered without them.", blocking=True))
        else:
            requirements.append(_requirement(
                "telegram_live_check", "telegram",
                "Telegram is configured, not verified. Delivery acceptance needs a separately authorized check.",
                blocking=False))
    else:
        telegram_entry = {"provider": "mock-telegram", "configured": True, "simulation": True,
                          "live_verified": False}
        if telegram:
            requirements.append(_requirement(
                "telegram_ignored_in_mock", "telegram",
                "A live Telegram configuration is not used in mock mode; messages stay simulated.",
                blocking=False))

    # -- voice (independent of payment mode) ------------------------------
    live_voice = deepgram and parser and audio
    voice_entry = {
        "mode": "live" if live_voice else "offline",
        "live_configured": live_voice,
        "offline_available": True,
        "live_verified": False,
        "stt": {"provider": "deepgram", "configured": deepgram, "live_verified": False},
        "parser": {"provider": "claude", "configured": parser, "live_verified": False},
        "verified_audio_format": audio,
    }
    if live_voice:
        requirements.append(_requirement(
            "voice_live_check", "voice",
            "Live voice is configured, not verified. Run separately authorized speech and parser checks.",
            blocking=False))
    else:
        missing = [name for name, ok in (("speech-to-text provider", deepgram), ("charge parser", parser),
                                         ("verified audio format gate", audio)) if not ok]
        requirements.append(_requirement(
            "voice_offline", "voice",
            "Offline voice simulation is in use; live voice also needs: " + ", ".join(missing) + ".",
            blocking=False))

    blocking = any(item["blocking"] for item in requirements)
    return {
        "mode": config.mode,
        "network": config.network,
        "simulation": not live_payments,
        "ready": not blocking,
        "live_verified": False,
        "evidence_scope": EVIDENCE_SCOPE,
        "config": {
            "public_base_url_https": config.public_base_url.startswith("https://"),
            "allowed_origins_https": all(o.startswith("https://") for o in config.allowed_origins),
            "poll_interval": config.poll_interval,
        },
        "providers": {
            "payments": payment_entry,
            "watcher": watcher_entry,
            "telegram": telegram_entry,
            "voice": voice_entry,
        },
        "requirements": requirements,
    }


def check_database_alignment(config: AppConfig, engine: Any, seller_id: int = 1) -> None:
    """Reject a database that does not belong to this configuration.

    Raises ``ValueError`` with safe, actionable text (no addresses or paths) when
    the seller is missing, its immutable receiver differs from the configured
    receiver (synthetic receiver for mock mode), or no watcher checkpoint was
    initialized. Read-only apart from the engine's own expiry bookkeeping.
    """
    if not isinstance(config, AppConfig):
        raise ValueError("Database alignment requires a validated AppConfig")
    try:
        seller = engine.get_seller(seller_id)
    except DomainError:
        raise ValueError("Database has no provisioned seller; run the provisioning command for this mode first") \
            from None
    expected = config.canonical_receiver if config.mode == TESTNET_DEMO else payments.SYNTHETIC_RECEIVER
    stored = seller.get("wallet_address")
    if stored != expected:
        if config.mode == TESTNET_DEMO and stored == payments.SYNTHETIC_RECEIVER:
            raise ValueError("Database was provisioned for mock mode; testnet-demo needs its own separately "
                             "provisioned database")
        if config.mode == MOCK:
            raise ValueError("Database belongs to a live receiver; mock mode must use its own database")
        raise ValueError("Database receiver does not match the configured receiver; the receiver is immutable, "
                         "use the database provisioned for this receiver")
    if seller.get("network") != config.network:
        raise ValueError("Database network does not match the configured network")
    if engine.get_checkpoint(seller_id) is None:
        raise ValueError("Database has no initialized watcher checkpoint; provision the verified checkpoint first")


# ---------------------------------------------------------------------------
# M12 (docs/88 §3.B): per-merchant startup readiness (local state only)
# ---------------------------------------------------------------------------

def merchant_readiness_rows(conn: Any, *, testnet: bool) -> list[dict[str, Any]]:
    """One row per merchant from local state only (no service, no credential): audit state, whether the
    runtime would watch it (the ``Runtime._sync_watchers`` rule: active, and on testnet a receiver that is
    not ``unverified``), and whether its watcher checkpoint exists. Works on a read-only connection."""
    from .orders import OrderEngine
    rows = []
    for record in conn.execute("SELECT s.id, s.display_name, p.status FROM sellers s "
                               "JOIN merchant_profiles p ON p.seller_id = s.id ORDER BY s.id").fetchall():
        sid = record[0]
        state = OrderEngine.audit_state_in(conn, sid)
        checkpoint = conn.execute("SELECT 1 FROM watcher_checkpoints WHERE seller_id = ?", (sid,)).fetchone() \
            is not None
        reason = None
        if record[2] != "active":
            reason = "suspended"
        elif testnet and state == OrderEngine.UNVERIFIED:
            reason = OrderEngine.receiver_problem_in(conn, sid) or "receiver evidence does not verify"
        elif not checkpoint:
            reason = "no watcher checkpoint"
        rows.append({"merchant": sid, "name": record[1], "status": record[2], "audit_state": state,
                     "watcher_eligible": reason is None, "checkpoint": checkpoint, "reason": reason})
    return rows


def format_merchant_readiness(rows: list[dict[str, Any]], *, heading: str) -> str:
    """Operator-facing table (stderr). No receiver address, key, path or customer data."""
    lines = [heading, "merchant\tstatus\taudit\twatcher\tcheckpoint\tname\treason"]
    for r in rows:
        lines.append(f"{r['merchant']}\t{r['status']}\t{r['audit_state']}\t"
                     f"{'eligible' if r['watcher_eligible'] else 'NOT WATCHED'}\t"
                     f"{'present' if r['checkpoint'] else 'MISSING'}\t{r['name']}\t{r['reason'] or '-'}")
    if not rows:
        lines.append("(no merchant provisioned)")
    return "\n".join(lines)


def database_readiness_text(config: AppConfig) -> str:
    """``diagnose``: the per-merchant table read from the configured database READ-ONLY (it is never
    created, migrated or written), or a one-line explanation of why it cannot be read."""
    import sqlite3
    from pathlib import Path
    from . import db
    heading = "MERCHANT READINESS (local database, read-only; no service contacted)"
    path = Path(config.database_path)
    if not path.is_file():
        return heading + "\nno database at the configured path yet; provision it first"
    try:
        conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    except sqlite3.Error:
        return heading + "\nthe database cannot be opened read-only"
    try:
        conn.row_factory = sqlite3.Row
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        if version != db.SCHEMA_VERSION:
            return (heading + f"\nthe database is schema v{version}; this binary needs v{db.SCHEMA_VERSION}. Stop Till, "
                    "back up and verify the whole database, then run 'python -m app.cli migrate --backup-verified'")
        db.verify_current(conn)
        return format_merchant_readiness(merchant_readiness_rows(conn, testnet=config.mode == TESTNET_DEMO),
                                         heading=heading)
    except db.SchemaError:
        return heading + "\nthe database does not verify; do not start Till on it"
    except sqlite3.Error:
        return heading + "\nthe database could not be read"
    finally:
        conn.close()
