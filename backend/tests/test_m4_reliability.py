"""M4 order lifecycle, ledger consistency and restart recovery regressions.

All data is SYNTHETIC/OFFLINE: the receiver is a fabricated canonical testnet-style
account (not Till-owned, never fund it), hashes/LTs are fabricated and no chain,
Telegram or wallet service is used. Engine evidence only, never live evidence.
"""
from __future__ import annotations

import random
import shutil
import sqlite3
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from app.contracts import Checkpoint, DomainError, PaymentObservation
from app.orders import ManualClock, OrderEngine, extract_code
from history_support import SyntheticChain, commit_observations

RECEIVER = "0:" + "ab" * 32  # fabricated non-synthetic receiver (testnet-demo shaped)
START = datetime(2026, 11, 23, 8, 0, 0, tzinfo=timezone.utc)
FMT = "%Y-%m-%dT%H:%M:%SZ"


class ReliabilityCase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="till-m4-reliability-"))
        self.path = self.tmp / "testnet-demo.db"
        self.clock = ManualClock(START)
        self.engine = OrderEngine(self.path, clock=self.clock)
        self.engine.provision_seller("Reliability seller", RECEIVER)
        self.engine.upsert_customer(1, 1001, 1001, "alex")
        self.engine.upsert_customer(1, 1002, 1002, "bea")
        self.engine.initialize_checkpoint(1, Checkpoint(None, None))
        self.lt = 1000
        # M6B: checkpoint advancement only through the audited history journal, so
        # observations are committed as fabricated (SYNTHETIC) receiving rows.
        self.chain = SyntheticChain(RECEIVER)

    def tearDown(self):
        self.engine.close()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def restart(self):
        self.engine.close()
        self.engine = OrderEngine(self.path, clock=self.clock)

    def obs(self, amount, comment, *, lt=None, chain_time=None, tx_hash=None):
        if lt is None:
            self.lt += 1
            lt = self.lt
        return PaymentObservation(RECEIVER, tx_hash or f"h{lt}", str(lt),
                                  chain_time or self.clock().strftime(FMT), amount, comment)

    def head(self, observations=None):
        return self.chain.head()

    def commit(self, observations):
        """Commit observations as one complete audited history batch (oldest first)."""
        return commit_observations(self.engine, self.chain, observations)

    # -- invariant oracle ---------------------------------------------------

    def assert_consistent(self):
        """Cross-check every order against the immutable ledger, using raw SQL."""
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        try:
            orders = {r["code"]: r for r in conn.execute("SELECT * FROM orders")}
            payments = conn.execute("SELECT * FROM payments ORDER BY id").fetchall()
            delayed = {r["tx_hash"]: r for r in conn.execute("SELECT * FROM delayed_confirmations")}
            checkpoint = conn.execute("SELECT * FROM watcher_checkpoints WHERE seller_id = 1").fetchone()
        finally:
            conn.close()
        allocated: dict[str, int] = {}
        for p in payments:
            self.assertEqual(p["receiving_account"], RECEIVER)
            if p["classification"] == "allocated":
                order = orders[p["order_code"]]
                self.assertGreaterEqual(p["chain_time"], order["created_at"])
                if p["tx_hash"] in delayed:  # M6D-R2 docs/42 §5: verified chain-time reconciliation
                    record = delayed[p["tx_hash"]]
                    self.assertEqual((record["order_code"], record["chain_time"], record["processed_at"]),
                                     (order["code"], p["chain_time"], p["observed_at"]))
                    self.assertLess(p["chain_time"], order["expires_at"])
                    self.assertGreaterEqual(p["observed_at"], order["expires_at"])
                else:
                    self.assertLess(p["observed_at"], order["expires_at"])  # allocated only while active
                if order["cancelled_at"]:
                    self.assertLessEqual(p["observed_at"], order["cancelled_at"])
                allocated[order["code"]] = allocated.get(order["code"], 0) + p["amount_nano"]
            else:
                self.assertIsNone(p["order_code"])
            code = extract_code(p["comment"])
            self.assertEqual(p["referenced_code"], code)
            if p["classification"] == "invalid_comment":
                self.assertIsNone(code)
            if p["classification"] == "unknown_code":
                self.assertNotIn(code, orders)
        for code, order in orders.items():
            received = allocated.get(code, 0)
            status = order["status"]
            if status == "paid":
                self.assertGreaterEqual(received, order["amount_nano"])
                self.assertIsNotNone(order["paid_at"])
            elif status == "underpaid":
                self.assertTrue(0 < received < order["amount_nano"])
            elif status == "pending":
                self.assertEqual(received, 0)
            else:
                self.assertLess(received, order["amount_nano"])  # never closed while fully paid
            engine_view = self.engine.get_order(code)
            if engine_view is not None:
                self.assertEqual(engine_view["received_nano"], str(received))
        if payments:
            self.assertIsNotNone(checkpoint["tx_lt"])
            self.assertGreaterEqual(int(checkpoint["tx_lt"]), max(int(p["tx_lt"]) for p in payments))


class SeededLifecycleTests(ReliabilityCase):
    """Deterministic random walk over the engine API with restarts and replays."""

    def run_walk(self, seed: int, steps: int = 120):
        rng = random.Random(seed)
        codes: list[str] = []
        history: list[PaymentObservation] = []
        drafts = 0
        for _ in range(steps):
            action = rng.choice(["order", "order", "pay", "pay", "pay", "batch", "cancel", "advance",
                                 "restart", "replay", "bad_batch", "notify"])
            if action == "order":
                drafts += 1
                customer, name = rng.choice([(1001, "alex"), (1002, "bea")])
                order = self.engine.create_order(1, customer, name, rng.choice([5, 10, 25, 10**9]),
                                                 f"draft-{drafts}", ttl_seconds=rng.choice([30, 120, 600]))
                codes.append(order["code"])
            elif action in ("pay", "batch") and codes:
                batch = []
                for _ in range(1 if action == "pay" else rng.randint(2, 4)):
                    target = rng.choice(codes)
                    comment = rng.choice([target, f"pay {target.lower()} thanks", None, "TILL-XXXXXXXXXXXX",
                                          f"{target} {target}", "TILL-23456789ABCD"])
                    early = START.strftime(FMT) if rng.random() < 0.15 else None  # predates later orders
                    batch.append(self.obs(rng.choice([1, 3, 5, 10, 10**9]), comment, chain_time=early))
                self.commit(batch)
                history.extend(batch)
            elif action == "cancel" and codes:
                self.engine.cancel_order(1, rng.choice(codes))
            elif action == "advance":
                self.clock.advance(rng.choice([1, 15, 45, 200]))
                self.engine.expire_orders()
            elif action == "restart":
                self.restart()
            elif action == "replay" and history:
                before = self.engine.list_payments(1)
                # Identical re-observation of recorded ledger rows at the unchanged boundary
                # (payment-only API, no advancement) and a replayed committed window: no-ops.
                sample = sorted(rng.sample(before, min(len(before), 3)), key=lambda p: int(p["tx_lt"]))
                self.engine.process_batch(1, [PaymentObservation(RECEIVER, p["tx_hash"], p["tx_lt"], p["chain_time"],
                                                                 int(p["amount_nano"]), p["comment"])
                                              for p in sample], self.engine.get_checkpoint(1))
                self.assertEqual(self.chain.commit(self.engine)["status"], "noop")
                self.assertEqual(self.engine.list_payments(1), before)
            elif action == "bad_batch" and codes:
                good = self.obs(5, rng.choice(codes))
                # Unique fabricated hash per occurrence: re-reporting one hash at a new LT is a
                # genuine identity collision, which the M6B journal latches as an integrity fault.
                bad = PaymentObservation("0:" + "cd" * 32, f"bad{self.lt + 50}", str(self.lt + 50),
                                         good.chain_time, 5, None)
                before = (self.engine.list_payments(1), self.engine.get_checkpoint(1))
                with self.assertRaises(DomainError):
                    self.commit([good, bad])
                with self.assertRaises(DomainError):  # payment-only advancement is refused
                    self.engine.process_batch(1, [good], Checkpoint("bad", str(self.lt + 50)))
                self.assertEqual((self.engine.list_payments(1), self.engine.get_checkpoint(1)), before)
                self.lt += 60  # the rejected LTs were never recorded; move past them
            elif action == "notify":
                for pending in self.engine.pending_notifications(1)[:2]:
                    self.engine.ack_notification(pending["code"], pending["customer_id"], 7,
                                                 pending["status"], pending["received_nano"])
            self.assert_consistent()
        return codes

    def test_random_walks_preserve_ledger_invariants(self):
        for seed in range(6):
            with self.subTest(seed=seed):
                self.tearDown()
                self.setUp()
                self.run_walk(seed)
                self.restart()
                self.assert_consistent()


class RestartRecoveryTests(ReliabilityCase):
    def test_underpaid_order_settles_after_restart_and_resyncs(self):
        order = self.engine.create_order(1, 1001, "alex", 10, "d1")
        first = self.obs(4, order["code"])
        self.commit([first])
        self.engine.ack_notification(order["code"], 1001, 1, "underpaid", "4")
        self.restart()
        self.assertEqual(self.engine.get_order(order["code"])["status"], "underpaid")
        self.assertEqual(self.engine.pending_notifications(1), [])
        second = self.obs(7, f"for {order['code']}")
        self.commit([second])
        self.restart()
        paid = self.engine.get_order(order["code"])
        self.assertEqual((paid["status"], paid["received_nano"], paid["extra_nano"]), ("paid", "11", "1"))
        self.assertEqual([p["code"] for p in self.engine.pending_notifications(1)], [order["code"]])
        self.assertEqual(self.engine.today(1)["count"], 1)
        self.assert_consistent()

    def test_expiry_across_downtime_uses_verified_chain_time_within_grace(self):
        # M6D-R2 (docs/42 §5) deliberately replaces the processing-time-only rule: a verified
        # payment sent on chain before expiry and processed within 24 h of expiry settles the
        # expired order, recorded as a delayed confirmation.
        order = self.engine.create_order(1, 1001, "alex", 10, "d1", ttl_seconds=60)
        self.restart()
        self.clock.advance(120)  # service was down past expiry
        paid_on_chain = self.obs(10, order["code"], chain_time=(START.replace(second=30)).strftime(FMT))
        [row] = self.commit([paid_on_chain])
        self.assertEqual(row["classification"], "allocated")
        current = self.engine.get_order(order["code"])
        self.assertEqual((current["status"], current["received_nano"]), ("paid", "10"))
        self.assertGreater(current["paid_at"], current["expires_at"])  # confirmed after expiry
        [delayed] = self.engine.delayed_confirmations(1)
        self.assertEqual((delayed["order_code"], delayed["outcome"]), (order["code"], "paid"))
        self.assertEqual(self.engine.snapshot(1)["problems"], [])
        self.assert_consistent()

    def test_expiry_across_downtime_beyond_grace_is_conservative(self):
        order = self.engine.create_order(1, 1001, "alex", 10, "d1", ttl_seconds=60)
        self.restart()
        self.clock.advance(60 + 86_400 + 1)  # processed after the 24 h reconciliation grace
        late = self.obs(10, order["code"], chain_time=(START.replace(second=30)).strftime(FMT))
        [row] = self.commit([late])
        self.assertEqual(row["classification"], "late")  # beyond the grace processing time decides
        self.assertEqual(self.engine.get_order(order["code"])["status"], "expired")
        problems = self.engine.snapshot(1)["problems"]
        self.assertEqual([p["kind"] for p in problems], ["late"])
        self.assertEqual(self.engine.delayed_confirmations(1), [])
        self.assert_consistent()

    def test_rejected_batch_leaves_checkpoint_and_ledger_after_restart(self):
        order = self.engine.create_order(1, 1001, "alex", 10, "d1")
        ok = self.obs(3, order["code"])
        self.commit([ok])
        boundary = self.head()
        stale = self.obs(1, order["code"], lt=int(ok.tx_lt) - 1)  # unrecorded and behind checkpoint
        newer = self.obs(2, order["code"])
        with self.assertRaises(DomainError):
            self.commit([stale, newer])
        with self.assertRaises(DomainError):  # payment-only path cannot advance either
            self.engine.process_batch(1, [stale, newer], Checkpoint(newer.tx_hash, newer.tx_lt))
        self.restart()
        self.assertEqual(self.engine.get_checkpoint(1), boundary)
        self.assertEqual(self.engine.get_order(order["code"])["received_nano"], "3")
        with self.assertRaises(DomainError):  # checkpoint can never move backwards or reset
            self.engine.process_batch(1, [], Checkpoint(None, None))
        with self.assertRaises(DomainError):
            self.engine.process_batch(1, [], Checkpoint("other", boundary.tx_lt))
        self.assert_consistent()

    def test_receiver_and_checkpoint_survive_restart_immutably(self):
        self.restart()
        with self.assertRaises(DomainError):
            self.engine.provision_seller("Reliability seller", "0:" + "cd" * 32)
        with self.assertRaises(DomainError):
            self.engine.initialize_checkpoint(1, Checkpoint("h1", "1"))
        self.engine.initialize_checkpoint(1, Checkpoint(None, None))  # identical re-provisioning is idempotent
        self.assertEqual(self.engine.get_seller(1)["wallet_address"], RECEIVER)

    def test_cancel_then_payment_and_draft_replay_after_restart(self):
        order = self.engine.create_order(1, 1001, "alex", 10, "d1")
        part = self.obs(4, order["code"])
        self.commit([part])
        self.engine.cancel_order(1, order["code"])
        self.restart()
        self.assertEqual(self.engine.create_order(1, 1001, "alex", 10, "d1")["code"], order["code"])
        with self.assertRaises(DomainError):
            self.engine.create_order(1, 1001, "alex", 11, "d1")
        after = self.obs(6, order["code"])
        [row] = self.commit([after])
        self.assertEqual(row["classification"], "late")
        kinds = sorted(p["kind"] for p in self.engine.snapshot(1)["problems"])
        self.assertEqual(kinds, ["late", "partial_closed"])
        self.assertEqual(self.engine.get_order(order["code"])["status"], "cancelled")
        self.assert_consistent()

    def test_interrupted_write_is_rolled_back_on_reopen(self):
        """A crash inside an engine transaction must not persist partial state."""
        order = self.engine.create_order(1, 1001, "alex", 10, "d1")
        payment = self.obs(10, order["code"])

        class Crash(BaseException):
            pass

        original = self.engine._record

        def crash_after_insert(*args, **kwargs):
            original(*args, **kwargs)
            raise Crash()

        self.engine._record = crash_after_insert  # type: ignore[method-assign]
        self.chain.from_observation(payment)
        with self.assertRaises(Crash):
            self.chain.commit(self.engine)
        self.restart()
        self.assertEqual(self.engine.list_payments(1), [])
        self.assertEqual(self.engine.get_checkpoint(1), Checkpoint(None, None))
        self.assertEqual(self.engine.get_order(order["code"])["status"], "pending")
        [row] = self.chain.commit(self.engine)["payments"]
        self.assertEqual(row["classification"], "allocated")
        self.assert_consistent()


if __name__ == "__main__":
    unittest.main()
