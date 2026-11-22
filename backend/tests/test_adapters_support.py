"""Shared fakes and helpers for the adapter tests (Milestone 2, OpenCode ownership).

This module is collected by pytest as a test module but contains no tests of
its own; it provides the fake :class:`FakeEngine` (an ``EnginePort``
implementation per docs/15) used while the real engine is independent, plus
probe-fixture loaders and small builders.

The fake mirrors the documented engine semantics that the adapters rely on:
``process_batch`` atomically records payments and advances the checkpoint,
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
        batch = list(payments)
        self.process_calls.append(
            {"seller_id": seller_id, "payments": batch, "checkpoint": checkpoint}
        )
        self.recorded_payments.extend(batch)
        if checkpoint is not None:
            self.checkpoints[seller_id] = checkpoint
        return [{"payment_id": index} for index, _ in enumerate(batch)]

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
