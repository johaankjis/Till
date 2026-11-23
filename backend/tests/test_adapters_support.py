"""Shared fakes and helpers for the adapter tests (Milestone 2, OpenCode ownership).

This module is collected by pytest as a test module but contains no tests of
its own; it provides the fake :class:`FakeEngine` (an ``EnginePort``
implementation per docs/15) used while the real engine is independent, plus
probe-fixture loaders and small builders.

The fake mirrors the documented engine semantics that the adapters rely on:
``commit_verified_history_batch`` (M6B) validates the complete window with the
same pure continuity/profile code as the engine, then atomically records
payments and advances the checkpoint (``process_batch`` is refused as a
watcher bypass),
``ack_notification`` clears a pending notification, ``fail_notification``
keeps it pending for retry, and ``upsert_customer`` is idempotent on the
numeric Telegram id.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import json

from app import contracts

RECEIVER = "0:" + "1" * 64
FULL_CODE = "TILL-7F3K9Q2M6R8X"
CUSTOMER_CHAT_ID = 1001
CUSTOMER_TELEGRAM_ID = 90001


def load_probe_fixture(name: str) -> dict:
    """Load a verified probes/ton fixture (read-only; the probes stay untouched)."""
    path = Path(__file__).resolve().parents[2] / "probes" / "ton" / "fixtures" / f"{name}.json"
    return json.loads(path.read_text())


def identity_of(row: dict) -> tuple[str, str]:
    """Return (hash_hex, lt) for a raw chain record, mirroring the verified probe mapping."""
    import base64

    return base64.b64decode(row["hash"]).hex(), str(int(row["lt"]))


def run(coro):
    """Run a coroutine to completion (no pytest-asyncio in the locked dependencies)."""
    return asyncio.run(coro)


def make_order(**overrides) -> dict:
    """A serialized order dict per the docs/15 field list (engine shape)."""
    order = {
        "code": FULL_CODE,
        "display_ref": "…2M6R8X",
        "seller_id": 1,
        "customer": "alex",
        "amount_nano": "500000000",
        "received_nano": "0",
        "remaining_nano": "500000000",
        "extra_nano": "0",
        "status": "pending",
        "created_at": "2026-11-23T08:00:00Z",
        "expires_at": "2026-11-23T08:10:00Z",
        "paid_at": None,
        "cancelled_at": None,
        "terminal_at": None,
        "telegram_chat_id": None,
        "telegram_message_id": None,
        "telegram_sync_pending": 1,
        "telegram_error": None,
        # Engine-side serialization detail reported to the manager: the
        # customer's current chat id is needed for the first send.
        "chat_id": CUSTOMER_CHAT_ID,
    }
    order.update(overrides)
    return order


class FakeEngine:
    """Minimal in-memory EnginePort used by the adapter tests."""

    def __init__(self, seller: dict | None = None) -> None:
        self.seller = seller or {
            "id": 1,
            "display_name": "Sam's Coffee",
            "wallet_address": RECEIVER,
            "network": "testnet",
        }
        self.checkpoints: dict[int, contracts.Checkpoint | None] = {}
        self.process_calls: list[dict] = []
        self.direct_process_calls: list[tuple] = []
        self.history_calls: list = []
        self.blocked_calls: list[tuple[str, str]] = []
        self.observations: list[tuple] = []
        from app import history
        self.registry = history.PRODUCTION_REGISTRY
        self.recorded_payments: list[contracts.PaymentObservation] = []
        self.pending: list[dict] = []
        self.acks: list[tuple] = []
        self.failures: list[tuple[str, str]] = []
        self.upserts: list[tuple] = []
        self.customers: dict[int, dict] = {}

    # -- EnginePort ---------------------------------------------------------

    def get_seller(self, seller_id: int) -> dict:
        if seller_id != self.seller["id"]:
            raise contracts.DomainError(f"unknown seller {seller_id}")
        return dict(self.seller)

    def get_order(self, code: str, seller_id: int | None = None) -> dict | None:
        return None

    def initialize_checkpoint(self, seller_id: int, checkpoint: contracts.Checkpoint) -> None:
        if seller_id in self.checkpoints and self.checkpoints[seller_id] is not None:
            raise contracts.DomainError("checkpoint already provisioned")
        self.checkpoints[seller_id] = checkpoint

    def get_checkpoint(self, seller_id: int) -> contracts.Checkpoint | None:
        return self.checkpoints.get(seller_id)

    def process_batch(self, seller_id: int, payments, checkpoint=None) -> list[dict]:
        # M6B: the watcher must never use the payment-only batch API (docs/34 §6).
        self.direct_process_calls.append((seller_id, list(payments), checkpoint))
        raise AssertionError("watcher bypassed commit_verified_history_batch")

    def commit_verified_history_batch(self, window) -> dict:
        """Fake of the engine boundary using the same pure validation/assessment code.

        Mirrors the real engine contract: complete-manifest continuity and approved
        profile assessment of every record (production registry unless overridden);
        any blocked record raises HistoryBlocked and commits nothing. Successful
        commits are recorded in ``process_calls`` (payments + head checkpoint).
        """
        from app import history, journal

        self.history_calls.append(window)
        receiver = self.seller["wallet_address"]
        stored = self.checkpoints.get(window.seller_id)
        if stored != window.expected:
            raise history.StaleHistoryBatch("stale")
        prepared = journal.prepare(window, receiver, self.registry)
        if prepared.problems:
            code, text = prepared.problems[0]
            self.blocked_calls.append((code, text))
            raise history.HistoryBlocked(f"history continuity unverified ({code}): {text}", reason_code=code)
        for item in prepared.rows:
            if item.assessment.verdict != "eligible":
                identity = item.evidence.identity or ("?", "?")
                self.blocked_calls.append((item.assessment.reason_code, item.assessment.explanation))
                raise history.HistoryBlocked(
                    f"unsupported transaction lt {identity[1]} hash {identity[0]}: "
                    f"{item.assessment.explanation} [{item.assessment.reason_code}]",
                    reason_code=item.assessment.reason_code)
        if not prepared.rows:
            # One boundary call with the unchanged head, no ledger change.
            self.process_calls.append({"seller_id": window.seller_id, "payments": [],
                                       "checkpoint": window.head, "non_credit": 0})
            return {"status": "noop", "batch_id": None, "payments": [], "non_credit": 0}
        batch = [item.assessment.payment for item in prepared.rows if item.assessment.payment is not None]
        non_credit = len(prepared.rows) - len(batch)
        self.process_calls.append(
            {"seller_id": window.seller_id, "payments": batch, "checkpoint": window.head,
             "non_credit": non_credit}
        )
        self.recorded_payments.extend(batch)
        self.checkpoints[window.seller_id] = window.head
        return {"status": "committed", "batch_id": len(self.process_calls),
                "payments": [{"payment_id": index} for index, _ in enumerate(batch)],
                "non_credit": non_credit}

    def record_history_observation(self, seller_id, expected, reason_code, explanation, rows, source) -> int:
        self.observations.append((seller_id, expected, reason_code, explanation, len(list(rows)), source))
        return len(self.observations)

    def pending_notifications(self, seller_id: int) -> list[dict]:
        return [dict(order) for order in self.pending]

    def ack_notification(self, code: str, chat_id: int, message_id: int,
                         status: str, received_nano: str) -> None:
        self.acks.append((code, chat_id, message_id, status, received_nano))
        self.pending = [order for order in self.pending if order["code"] != code]

    def fail_notification(self, code: str, error: str) -> None:
        self.failures.append((code, error))
        for order in self.pending:
            if order["code"] == code:
                order["telegram_error"] = error

    def upsert_customer(self, seller_id: int, telegram_id: int, chat_id: int,
                        username: str | None) -> dict:
        self.upserts.append((seller_id, telegram_id, chat_id, username))
        self.customers[telegram_id] = {
            "seller_id": seller_id,
            "telegram_id": telegram_id,
            "chat_id": chat_id,
            "username": username,
        }
        return dict(self.customers[telegram_id])
