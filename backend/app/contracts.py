"""Milestone 2 shared worker interfaces. Money is integer nano internally."""
from dataclasses import dataclass
from typing import Any, Literal, Protocol, Sequence


@dataclass(frozen=True)
class Checkpoint:
    tx_hash: str | None
    tx_lt: str | None


@dataclass(frozen=True)
class PaymentObservation:
    receiving_account: str
    tx_hash: str
    tx_lt: str
    chain_time: str
    amount_nano: int
    comment: str | None
    network: str = "testnet"
    observed_at: str | None = None


@dataclass(frozen=True)
class NormalizedTransaction:
    disposition: Literal["accepted", "skip", "unsupported"]
    payment: PaymentObservation | None = None
    reason: str = ""


class DomainError(ValueError):
    """Expected invalid operation; safe message for the seller."""


class EnginePort(Protocol):
    def get_seller(self, seller_id: int) -> dict[str, Any]: ...
    def get_order(self, code: str, seller_id: int | None = None) -> dict[str, Any] | None: ...
    def process_batch(self, seller_id: int, payments: Sequence[PaymentObservation], checkpoint: Checkpoint | None = None) -> list[dict[str, Any]]: ...
    # M6B (docs/34): the watcher's only checkpoint-advancing path; ``window`` is app.history.HistoryWindow.
    def commit_verified_history_batch(self, window: Any) -> dict[str, Any]: ...
    def record_history_observation(self, seller_id: int, expected: Checkpoint, reason_code: str, explanation: str, rows: Sequence[Any], source: Any) -> int: ...
    def get_checkpoint(self, seller_id: int) -> Checkpoint | None: ...
    def initialize_checkpoint(self, seller_id: int, checkpoint: Checkpoint) -> None: ...
    def pending_notifications(self, seller_id: int) -> list[dict[str, Any]]: ...
    def ack_notification(self, code: str, chat_id: int, message_id: int, status: str, received_nano: str) -> None: ...
    def fail_notification(self, code: str, error: str) -> None: ...
    def upsert_customer(self, seller_id: int, telegram_id: int, chat_id: int, username: str | None) -> dict[str, Any]: ...
