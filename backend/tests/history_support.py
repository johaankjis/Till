"""SYNTHETIC/OFFLINE history fixtures for M6B journal tests (no test cases here).

Rows are fabricated toncenter-v3-shaped records chained by predecessor links,
carrying explicit simulation markers. They establish implementation behaviour
only, never live chain semantics. The synthetic non-credit registry below is
built in test code only; the application never constructs or receives it.
"""
from __future__ import annotations

import base64
import copy
import hashlib
from dataclasses import replace
from datetime import datetime, timezone

from app import history
from app.contracts import Checkpoint, PaymentObservation

ZERO_PRED = base64.b64encode(b"\x00" * 32).decode("ascii")
SENDER = "0:" + hashlib.sha256(b"till-synthetic-customer").hexdigest()
FETCHED_AT = "2026-11-23T08:00:00Z"
SOURCE = history.HistorySource(provider="till-synthetic-fixture", endpoint="mock:till-synthetic-fixture",
                               simulated=True, fetched_at=FETCHED_AT)

#: Synthetic non-credit profile for infrastructure tests only (reuses the candidate
#: zero-value validator). Its ID namespace and flag make it refused by production.
SYNTHETIC_ZERO = replace(
    history.CANDIDATE_ZERO_NATIVE_INTERNAL, profile_id="synthetic_test.zero_native_internal", synthetic=True,
    approval_provenance="SYNTHETIC TEST FIXTURE ONLY - never a production approval")


def synthetic_registry() -> history.ProfileRegistry:
    return history.ProfileRegistry.synthetic_for_tests(SYNTHETIC_ZERO)


def b64(label: str) -> str:
    return base64.b64encode(hashlib.sha256(label.encode()).digest()).decode("ascii")


def hex_of(label: str) -> str:
    return hashlib.sha256(label.encode()).hexdigest()


def unix(text: str) -> int:
    return int(datetime.strptime(text, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).timestamp())


class SyntheticChain:
    """Fabricated, predecessor-linked receiving history (oldest first)."""

    def __init__(self, receiver: str, *, lt_base: int = 1000, now: int = 1795420800) -> None:
        self.receiver = receiver
        self.rows: list[dict] = []
        self._lt = lt_base
        self.now = now

    # -- row builders -------------------------------------------------------

    def _base(self, *, lt: int | None, label: str | None, now: int | None) -> dict:
        if lt is None:
            self._lt += 1
            lt = self._lt
        else:
            self._lt = max(self._lt, lt)
        previous = self.rows[-1] if self.rows else None
        return {
            "synthetic": True,
            "provenance": "SYNTHETIC test fixture (tests/history_support.py); not chain evidence",
            "account": self.receiver,
            "hash": b64(label or f"synthetic:{self.receiver}:{lt}"),
            "lt": str(lt),
            "now": self.now if now is None else now,
            "prev_trans_hash": previous["hash"] if previous else ZERO_PRED,
            "prev_trans_lt": previous["lt"] if previous else "0",
            "description": {
                "type": "ord", "aborted": False, "destroyed": False, "credit_first": False,
                "credit_ph": {"credit": "0"},
                "compute_ph": {"skipped": False, "success": True},
                "action": {"success": True, "valid": True, "no_funds": False},
            },
            "in_msg": {
                "source": SENDER, "destination": self.receiver, "value": "0",
                "value_extra_currencies": {}, "bounce": True, "bounced": False,
                "opcode": None, "message_content": {"decoded": {"@type": "empty_cell"}},
            },
            "finality": "finalized",
            "emulated": False,
        }

    def _push(self, row: dict, mutate) -> dict:
        if mutate is not None:
            mutate(row)
        self.rows.append(row)
        return copy.deepcopy(row)

    def payment(self, amount: int, comment: str | None, *, lt: int | None = None, label: str | None = None,
                now: int | None = None, mutate=None) -> dict:
        row = self._base(lt=lt, label=label, now=now)
        row["description"]["credit_ph"] = {"credit": str(amount)}
        row["in_msg"]["value"] = str(amount)
        if comment is not None:
            row["in_msg"]["opcode"] = "0x00000000"
            row["in_msg"]["message_content"] = {"decoded": {"@type": "text_comment", "comment": comment}}
        return self._push(row, mutate)

    def zero_internal(self, *, lt: int | None = None, mutate=None) -> dict:
        return self._push(self._base(lt=lt, label=None, now=None), mutate)

    def external_null(self, *, lt: int | None = None, mutate=None) -> dict:
        row = self._base(lt=lt, label=None, now=None)
        row["in_msg"]["source"] = None
        row["in_msg"]["value"] = None
        return self._push(row, mutate)

    def from_observation(self, obs: PaymentObservation, mutate=None) -> dict:
        def apply(row):
            row["account"] = obs.receiving_account  # a foreign account must stay foreign
            if mutate is not None:
                mutate(row)
        return self.payment(obs.amount_nano, obs.comment, lt=int(obs.tx_lt), label=obs.tx_hash,
                            now=unix(obs.chain_time), mutate=apply)

    # -- windows ------------------------------------------------------------

    def head(self) -> Checkpoint:
        if not self.rows:
            return Checkpoint(None, None)
        return Checkpoint(*history.row_identity(self.rows[-1]))

    def window(self, expected: Checkpoint, *, seller_id: int = 1, rows=None, head: Checkpoint | None = None,
               anchor="auto", source: history.HistorySource = SOURCE) -> history.HistoryWindow:
        """Rows strictly after ``expected`` (oldest first) up to the current head."""
        start = 0
        found = None
        if expected.tx_hash is not None:
            for index, row in enumerate(self.rows):
                if history.row_identity(row) == (expected.tx_hash, expected.tx_lt):
                    start, found = index + 1, row
                    break
        selected = self.rows[start:] if rows is None else rows
        if anchor == "auto":
            anchor = copy.deepcopy(found)
        return history.HistoryWindow(
            seller_id=seller_id, expected=expected,
            head=head or (Checkpoint(*history.row_identity(selected[-1])) if selected else expected),
            rows=tuple(copy.deepcopy(selected)), source=source, anchor=anchor)

    def commit(self, engine, seller_id: int = 1) -> dict:
        return engine.commit_verified_history_batch(self.window(engine.get_checkpoint(seller_id),
                                                                seller_id=seller_id))


def commit_observations(engine, chain: SyntheticChain, observations, seller_id: int = 1) -> list[dict]:
    """Append observations as fabricated rows and commit them through the journal.

    If the commit fails, the appended rows are removed from the fabricated chain
    (the engine state is untouched by a failed commit), and the error re-raised.
    """
    before = len(chain.rows)
    try:
        for obs in observations:
            chain.from_observation(obs)
        return chain.commit(engine, seller_id)["payments"]
    except BaseException:
        del chain.rows[before:]
        raise
