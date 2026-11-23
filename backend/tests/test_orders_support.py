"""Shared fixtures for OrderEngine tests (no test cases here).

All data below is SYNTHETIC/OFFLINE: the receiver is the documented unowned mock
receiver, hashes/LTs are fabricated, and no chain, Telegram or wallet service is used.
These tests are engine evidence only, never live payment evidence.
"""
from __future__ import annotations

import itertools
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.contracts import Checkpoint, PaymentObservation
from app.orders import ManualClock, OrderEngine
from history_support import SyntheticChain, commit_observations

WALLET = "0:" + "1" * 64          # documented synthetic unowned receiver (seller 1)
WALLET_2 = "0:" + "2" * 64        # second synthetic seller
START = datetime(2026, 11, 23, 8, 0, 0, tzinfo=timezone.utc)   # 12:00 Dubai
HALF = 500_000_000


def codes(*codes_: str):
    """Deterministic code factory yielding the given codes in order."""
    iterator = iter(codes_)
    return lambda: next(iterator)


class EngineCase(unittest.TestCase):
    db_name = "till.db"

    def setUp(self) -> None:
        self.tmp = Path(tempfile.mkdtemp(prefix="till-orders-test-"))
        self.path = self.tmp / self.db_name
        self.clock = ManualClock(START)
        self._lt = itertools.count(1000)
        self.engine = self.make_engine()
        self.engine.provision_seller("Sam's Coffee", WALLET)
        self.engine.upsert_customer(1, 1001, 1001, "alex")
        self.engine.initialize_checkpoint(1, Checkpoint(None, None))
        self.chain = SyntheticChain(WALLET)  # fabricated receiving history (M6B journal)

    def tearDown(self) -> None:
        self.engine.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def make_engine(self, **kwargs) -> OrderEngine:
        kwargs.setdefault("clock", self.clock)
        return OrderEngine(self.path, **kwargs)

    def order(self, draft: str = "d1", amount=HALF, seller: int = 1, customer: int = 1001,
              username: str = "alex", **kw):
        return self.engine.create_order(seller, customer, username, amount, draft, **kw)

    def obs(self, amount: int, comment: str | None, *, tx_hash: str | None = None,
            lt: int | None = None, chain_time: str | None = None, account: str = WALLET,
            network: str = "testnet", observed_at: str | None = None) -> PaymentObservation:
        lt = next(self._lt) if lt is None else lt
        return PaymentObservation(
            receiving_account=account,
            tx_hash=tx_hash or f"hash{lt}",
            tx_lt=str(lt),
            chain_time=chain_time or self.clock().strftime("%Y-%m-%dT%H:%M:%SZ"),
            amount_nano=amount,
            comment=comment,
            network=network,
            observed_at=observed_at,
        )

    def pay(self, *observations, seller: int = 1, checkpoint=None):
        """Payment-only API: records/allocates; never advances the checkpoint (M6B)."""
        return self.engine.process_batch(seller, list(observations), checkpoint)

    def commit(self, *observations):
        """Commit observations as one audited complete history batch (advances the checkpoint)."""
        return commit_observations(self.engine, self.chain, observations)

    def raw(self, sql: str, params=()):
        with self.engine.transaction() as conn:
            return conn.execute(sql, params).fetchall()
