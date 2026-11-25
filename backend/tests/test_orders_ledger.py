"""Payment ledger, classification, checkpoint atomicity and DB immutability tests.

SYNTHETIC/OFFLINE only: fabricated observations replace the watcher/normalizer. They
prove engine allocation rules, not any real testnet transfer or wallet behaviour.
"""
from __future__ import annotations

import sqlite3
import unittest

from app.contracts import Checkpoint, DomainError, PaymentObservation
from app.history import HistoryIntegrityError
from test_orders_support import HALF, WALLET, WALLET_2, EngineCase


class ClassificationTests(EngineCase):
    def test_partial_topups_then_paid_with_settling_overpayment(self):
        o = self.order()
        self.clock.advance(10)
        [p1] = self.pay(self.obs(200_000_000, f"pay {o['code']}"))
        self.assertEqual((p1["classification"], p1["order_code"]), ("allocated", o["code"]))
        cur = self.engine.get_order(o["code"])
        self.assertEqual((cur["status"], cur["received_nano"], cur["remaining_nano"]),
                         ("underpaid", "200000000", "300000000"))
        self.clock.advance(10)
        self.pay(self.obs(100_000_000, o["code"]))
        self.assertEqual(self.engine.get_order(o["code"])["remaining_nano"], "200000000")
        self.clock.advance(10)
        self.pay(self.obs(250_000_000, o["code"].lower()))  # settles with 50M extra
        paid = self.engine.get_order(o["code"])
        self.assertEqual((paid["status"], paid["paid_at"], paid["received_nano"], paid["remaining_nano"],
                          paid["extra_nano"], paid["expires_at"]),
                         ("paid", "2026-11-23T08:00:30Z", "550000000", "0", "50000000",
                          "2026-11-23T08:10:00Z"))  # top-ups never extend the deadline
        self.clock.advance(10)
        [after] = self.pay(self.obs(HALF, o["code"]))
        self.assertEqual((after["classification"], after["order_code"], after["referenced_code"]),
                         ("after_paid", None, o["code"]))
        final = self.engine.get_order(o["code"])
        self.assertEqual((final["received_nano"], final["paid_at"]), ("550000000", "2026-11-23T08:00:30Z"))
        self.assertEqual(self.engine.today(1)["total_nano"], str(HALF))

    def test_conservative_late_after_expiry_even_if_chain_time_timely(self):
        o = self.order()
        self.pay(self.obs(100, o["code"]))
        self.clock.advance(600)  # processing exactly at deadline
        timely_chain = "2026-11-23T08:05:00Z"
        [late] = self.pay(self.obs(HALF, o["code"], chain_time=timely_chain))
        self.assertEqual(late["classification"], "late")
        cur = self.engine.get_order(o["code"])
        self.assertEqual((cur["status"], cur["received_nano"]), ("expired", "100"))  # partial retained
        self.assertEqual(self.engine.snapshot(1)["problems"][0]["kind"], "late")

    def test_late_after_cancel_and_predates_order(self):
        o = self.order()
        [early] = self.pay(self.obs(HALF, o["code"], chain_time="2026-11-23T07:59:59Z"))
        self.assertEqual(early["classification"], "predates_order")
        self.engine.cancel_order(1, o["code"])
        [late] = self.pay(self.obs(HALF, o["code"]))
        self.assertEqual(late["classification"], "late")
        self.assertEqual(self.engine.get_order(o["code"])["received_nano"], "0")

    def test_invalid_unknown_and_foreign_codes(self):
        o = self.order()
        self.engine.provision_seller("Other", WALLET_2, seller_id=2)
        self.engine.upsert_customer(2, 1001, 1001, "alex")
        foreign = self.order("f", seller=2)
        rows = self.pay(self.obs(1, None), self.obs(2, ""), self.obs(3, f"{o['code']} {o['code']}"),
                        self.obs(4, f"{o['code']} TILL-ABC"), self.obs(5, "TILL-AAAAAAAAAAAA"),
                        self.obs(6, foreign["code"]), self.obs(7, f"X{o['code']}"))
        self.assertEqual([(r["classification"], r["referenced_code"]) for r in rows], [
            ("invalid_comment", None), ("invalid_comment", None), ("invalid_comment", None),
            ("invalid_comment", None), ("unknown_code", "TILL-AAAAAAAAAAAA"),
            ("unknown_code", foreign["code"]), ("invalid_comment", None)])
        self.assertEqual(self.engine.get_order(o["code"])["status"], "pending")
        self.assertEqual(self.engine.get_order(foreign["code"])["received_nano"], "0")
        self.assertEqual(self.engine.list_payments(2), [])

    def test_max_int64_amount_and_exact_received_beyond_int64(self):
        big = 2**63 - 1
        o = self.order(amount=big)
        self.pay(self.obs(big - 1, o["code"]))
        self.assertEqual(self.engine.get_order(o["code"])["status"], "underpaid")
        self.pay(self.obs(big, o["code"]))  # settling sum 2^64-3 exceeds SQLite int64
        cur = self.engine.get_order(o["code"])
        self.assertEqual((cur["status"], cur["received_nano"], cur["extra_nano"]),
                         ("paid", str(2 * big - 1), str(big - 1)))
        snap = self.engine.snapshot(1)
        self.assertEqual(snap["recent_terminal_orders"][0]["received_nano"], str(2 * big - 1))


class DuplicateAndValidationTests(EngineCase):
    def test_duplicate_identity_is_noop(self):
        o = self.order()
        p = self.obs(100, o["code"], tx_hash="aa", lt=5)
        first = self.pay(p)
        self.clock.advance(5)
        again = self.pay(p, p)  # repeated across and within batches
        self.assertEqual([r["id"] for r in again], [first[0]["id"]] * 2)
        self.assertEqual(again[0]["observed_at"], first[0]["observed_at"])
        self.assertEqual(self.engine.get_order(o["code"])["received_nano"], "100")
        self.assertEqual(len(self.engine.list_payments(1)), 1)

    def test_conflicting_identity_rejected_and_rolled_back(self):
        o = self.order()
        self.pay(self.obs(100, o["code"], tx_hash="aa", lt=5))
        before = self.engine.list_payments(1)
        for conflicting in [self.obs(101, o["code"], tx_hash="aa", lt=5),  # same hash, other amount
                            self.obs(100, "x", tx_hash="aa", lt=5),
                            self.obs(100, o["code"], tx_hash="bb", lt=5)]:  # same LT, other hash
            with self.assertRaises(DomainError):
                self.pay(self.obs(50, o["code"], lt=4 if conflicting.tx_lt == "5" else 3), conflicting)
        self.assertEqual(self.engine.list_payments(1), before)
        self.assertEqual(self.engine.get_order(o["code"])["received_nano"], "100")

    def test_observation_validation_rolls_back_whole_batch(self):
        o = self.order()
        good = self.obs(HALF, o["code"], lt=1)
        bad_cases = [
            self.obs(1, "x", lt=2, account=WALLET_2),             # other receiver
            self.obs(1, "x", lt=2, network="mainnet"),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00Z", True, None),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00Z", 1.0, None),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00Z", 0, None),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00Z", -1, None),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00Z", 2**63, None),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00", 1, None),   # naive time
            PaymentObservation(WALLET, "h", "2", "yesterday", 1, None),
            PaymentObservation(WALLET, "h", "02", "2026-11-23T08:00:00Z", 1, None),  # non-canonical LT
            PaymentObservation(WALLET, "h", "-2", "2026-11-23T08:00:00Z", 1, None),
            PaymentObservation(WALLET, "h", str(2**64), "2026-11-23T08:00:00Z", 1, None),
            PaymentObservation(WALLET, "", "2", "2026-11-23T08:00:00Z", 1, None),
            PaymentObservation(WALLET, "h h", "2", "2026-11-23T08:00:00Z", 1, None),
            PaymentObservation(WALLET, "h", 2, "2026-11-23T08:00:00Z", 1, None),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00Z", 1, b"bytes"),
            PaymentObservation(WALLET, "h", "2", "2026-11-23T08:00:00Z", 1, None, observed_at="soon"),
            PaymentObservation("EQ" + "A" * 46, "h", "2", "2026-11-23T08:00:00Z", 1, None),
            {"tx_hash": "dict"},
        ]
        for bad in bad_cases:
            with self.assertRaises(DomainError, msg=repr(bad)):
                self.pay(good, bad, checkpoint=Checkpoint("h", "2"))
        with self.assertRaises(DomainError):
            self.engine.process_batch(1, "not a list")
        with self.assertRaises(DomainError):
            self.engine.process_batch(99, [])
        self.assertEqual(self.engine.list_payments(1), [])
        self.assertEqual(self.engine.get_order(o["code"])["status"], "pending")
        self.assertEqual(self.engine.get_checkpoint(1), Checkpoint(None, None))

    def test_accepts_uppercase_raw_account_and_offset_times(self):
        o = self.order()
        [row] = self.pay(self.obs(HALF, o["code"], account=WALLET.upper(),
                                  chain_time="2026-11-23T12:00:30+04:00",
                                  observed_at="2026-11-23T08:00:31.5Z"))
        self.assertEqual((row["receiving_account"], row["chain_time"], row["observed_at"]),
                         (WALLET, "2026-11-23T08:00:30Z", "2026-11-23T08:00:00Z"))


class CheckpointTests(EngineCase):
    def test_initialize_explicit_never_replaced(self):
        self.assertEqual(self.engine.get_checkpoint(1), Checkpoint(None, None))
        self.engine.initialize_checkpoint(1, Checkpoint(None, None))  # identical: idempotent
        with self.assertRaises(DomainError):
            self.engine.initialize_checkpoint(1, Checkpoint("h", "9"))
        self.engine.provision_seller("Other", WALLET_2, seller_id=2)
        self.assertIsNone(self.engine.get_checkpoint(2))
        with self.assertRaises(DomainError):
            self.pay(seller=2, checkpoint=Checkpoint("h", "1"))  # unprovisioned boundary
        for bad in [Checkpoint("h", None), Checkpoint(None, "1"), Checkpoint("h", "x"), ("h", "1")]:
            with self.assertRaises(DomainError):
                self.engine.initialize_checkpoint(2, bad)
        # M6D: a non-empty initial checkpoint exists only through audited provisioning with
        # complete pre-boundary evidence; the evidence-free engine API refuses it.
        with self.assertRaises(DomainError):
            self.engine.initialize_checkpoint(2, Checkpoint("head", "500"))
        self.assertIsNone(self.engine.get_checkpoint(2))
        self.engine.initialize_checkpoint(2, Checkpoint(None, None))
        self.assertEqual(self.engine.get_checkpoint(2), Checkpoint(None, None))
        self.assertEqual(self.engine.boundary_summary(2)["kind"], "simulation_empty")
        with self.assertRaises(DomainError):
            self.engine.initialize_checkpoint(99, Checkpoint(None, None))

    def test_atomic_batch_and_checkpoint_advance(self):
        o = self.order()
        rows = self.commit(self.obs(100, o["code"], lt=10), self.obs(1, "x", lt=11))
        self.assertEqual(len(rows), 2)
        head = self.chain.head()
        self.assertEqual(self.engine.get_checkpoint(1), head)
        # Invalid last member: payment, allocation, transition and checkpoint all roll back.
        with self.assertRaises(DomainError):
            self.commit(self.obs(HALF, o["code"], lt=13), self.obs(1, "y", lt=14, account=WALLET_2))
        self.assertEqual(self.engine.get_checkpoint(1), head)
        self.assertEqual(self.engine.get_order(o["code"])["status"], "underpaid")
        self.assertEqual(len(self.engine.list_payments(1)), 2)
        # Expiry by processing time inside a failed batch also rolls back.
        self.clock.advance(600)
        with self.assertRaises(DomainError):
            self.pay(self.obs(1, "z", lt=16), checkpoint=Checkpoint("head-12", "12"))
        with self.engine.transaction() as conn:
            self.assertEqual(conn.execute("SELECT status FROM orders").fetchone()[0], "underpaid")
        # M6B (docs/34 §6): the payment-only API may expire at the unchanged boundary, but can
        # never advance the checkpoint; advancement requires a complete audited history batch.
        with self.assertRaises(DomainError):
            self.pay(checkpoint=Checkpoint("head-20", "20"))
        self.assertEqual(self.engine.get_checkpoint(1), head)
        self.pay(checkpoint=head)  # empty batch at the unchanged boundary: expire only
        self.assertEqual(self.engine.get_order(o["code"])["status"], "expired")
        self.assertEqual(self.engine.get_checkpoint(1), head)

    def test_checkpoint_bounds_and_ordering(self):
        [first] = self.commit(self.obs(1, "a", lt=10))
        boundary = self.chain.head()
        cases = [
            ((), Checkpoint("h9", "9")),                              # backwards
            ((), Checkpoint("other", "10")),                          # same LT, other hash
            ((), Checkpoint(None, None)),                             # reset to empty
            ((self.obs(1, "b", lt=12),), Checkpoint("h11", "11")),    # beyond captured head
            ((self.obs(1, "c", lt=9),), Checkpoint("h12", "12")),     # unrecorded, before boundary
            ((self.obs(1, "d", lt=14), self.obs(1, "e", lt=13)), Checkpoint("h15", "15")),  # newest first
            ((self.obs(1, "f", lt=13), self.obs(1, "g", lt=13)), Checkpoint("h15", "15")),  # equal LT
            ((self.obs(1, "h", lt=13),), Checkpoint("h15", "15")),    # valid-looking payment-only advance
        ]
        for observations, cp in cases:
            with self.assertRaises(DomainError, msg=repr(cp)):
                self.pay(*observations, checkpoint=cp)
        self.assertEqual(self.engine.get_checkpoint(1), boundary)
        self.assertEqual(len(self.engine.list_payments(1)), 1)
        self.pay(checkpoint=boundary)  # unchanged head is accepted
        # Re-observing an already-recorded transaction below the boundary is a no-op.
        self.pay(PaymentObservation(WALLET, first["tx_hash"], first["tx_lt"], first["chain_time"], 1, "a"),
                 checkpoint=boundary)
        self.assertEqual(len(self.engine.list_payments(1)), 1)
        # The journal path: an already committed record presented again as "new" history is
        # an identity conflict (latched, non-transient), never re-applied.
        with self.assertRaises(HistoryIntegrityError):
            self.engine.commit_verified_history_batch(self.chain.window(boundary, rows=[self.chain.rows[0]]))
        self.assertEqual(self.engine.get_checkpoint(1), boundary)
        self.assertEqual(len(self.engine.list_payments(1)), 1)

    def test_empty_history_boundary(self):
        with self.assertRaises(DomainError):
            self.pay(self.obs(1, "x", lt=1), checkpoint=Checkpoint(None, None))
        self.pay(checkpoint=Checkpoint(None, None))
        with self.assertRaises(DomainError):  # payment-only advancement from empty is refused
            self.pay(self.obs(1, "x", lt=1), checkpoint=Checkpoint("h1", "1"))
        self.assertEqual(self.engine.get_checkpoint(1), Checkpoint(None, None))
        self.commit(self.obs(1, "x", lt=1))
        self.assertEqual(self.engine.get_checkpoint(1), self.chain.head())
        self.assertEqual(self.engine.get_checkpoint(1).tx_lt, "1")

    def test_uint64_lt_compared_numerically(self):
        top = 2**64 - 1
        self.commit(self.obs(1, "x", lt=9))
        self.commit(self.obs(1, "y", lt=100))  # "100" < "9" as text
        self.commit(self.obs(1, "z", lt=top))
        self.assertEqual(self.engine.get_checkpoint(1).tx_lt, str(top))


class ImmutabilityTests(EngineCase):
    """Constraints/triggers protect the ledger even from manager SQL via transaction()."""

    def setUp(self):
        super().setUp()
        self.o = self.order()
        self.commit(self.obs(HALF, self.o["code"], lt=10))

    def assertRejected(self, sql, params=()):
        with self.assertRaises(sqlite3.IntegrityError, msg=sql):
            self.raw(sql, params)

    def test_payment_ledger_immutable(self):
        self.assertRejected("UPDATE payments SET amount_nano = 1")
        self.assertRejected("UPDATE payments SET classification = 'late', order_code = NULL")
        self.assertRejected("DELETE FROM payments")
        self.assertEqual(len(self.engine.list_payments(1)), 1)

    def test_order_registry_and_lifecycle_triggers(self):
        code = self.o["code"]
        self.assertRejected("DELETE FROM orders")
        self.assertRejected("UPDATE orders SET amount_nano = 1")
        self.assertRejected("UPDATE orders SET code = 'TILL-AAAAAAAAAAAA'")
        self.assertRejected("UPDATE orders SET status = 'pending', paid_at = NULL")  # never reopen
        self.assertRejected("UPDATE orders SET paid_at = '2026-01-01T00:00:00Z'")
        self.assertRejected("UPDATE orders SET telegram_sync_pending = 2")
        # Telegram columns remain mutable on terminal orders.
        self.raw("UPDATE orders SET telegram_message_id = 5 WHERE code = ?", (code,))
        o2 = self.order("d2")
        self.assertRejected("UPDATE orders SET status = 'paid', paid_at = '2026-11-23T08:00:00Z' WHERE code = ?",
                            (o2["code"],))  # no ledger evidence
        self.assertRejected("UPDATE orders SET status = 'underpaid' WHERE code = ?", (o2["code"],))
        self.assertRejected("UPDATE orders SET status = 'cancelled' WHERE code = ?", (o2["code"],))  # no ts
        self.assertRejected("INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, "
                            "amount_nano, status, created_at, expires_at) VALUES ('TILL-0OOOOOOOOOOO', 'z', 1, "
                            "1001, 'alex', 1, 'pending', '2026-11-23T08:00:00Z', '2026-11-23T08:10:00Z')")
        self.assertRejected("INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, "
                            "amount_nano, status, created_at, expires_at) VALUES ('TILL-AAAAAAAAAAAA', 'z', 1, "
                            "1001, 'alex', 1.5, 'pending', '2026-11-23T08:00:00Z', '2026-11-23T08:10:00Z')")
        self.assertRejected("INSERT INTO orders (code, draft_id, seller_id, customer_id, customer_username, "
                            "amount_nano, status, created_at, expires_at) VALUES ('TILL-AAAAAAAAAAAA', 'z', 1, "
                            "4242, 'x', 1, 'pending', '2026-11-23T08:00:00Z', '2026-11-23T08:10:00Z')")

    def test_allocation_eligibility_trigger(self):
        o2 = self.order("d2")
        self.engine.cancel_order(1, o2["code"])
        insert = ("INSERT INTO payments (network, seller_id, receiving_account, tx_hash, tx_lt, chain_time, "
                  "observed_at, amount_nano, comment, order_code, referenced_code, classification) VALUES "
                  "('testnet', 1, ?, ?, ?, '2026-11-23T08:00:00Z', '2026-11-23T08:00:00Z', ?, NULL, ?, ?, ?)")
        self.assertRejected(insert, (WALLET, "x1", "11", 1, o2["code"], o2["code"], "allocated"))  # cancelled
        self.assertRejected(insert, (WALLET_2, "x2", "12", 1, None, None, "invalid_comment"))  # wrong receiver
        self.assertRejected(insert, (WALLET, "x3", "13", 1, None, o2["code"], "invalid_comment"))
        # INTEGER affinity coerces integral 1.0 losslessly; fractional/text values stay rejected.
        self.assertRejected(insert, (WALLET, "x4", "14", 1.5, None, None, "invalid_comment"))
        self.assertRejected(insert, (WALLET, "x6", "16", "ten", None, None, "invalid_comment"))
        self.assertRejected(insert, (WALLET, "x5", "abc", 1, None, None, "invalid_comment"))

    def test_seller_customer_and_checkpoint_permanent(self):
        self.assertRejected("UPDATE sellers SET wallet_address = ?", (WALLET_2,))
        self.assertRejected("DELETE FROM sellers")
        self.assertRejected("DELETE FROM customers")
        self.assertRejected("DELETE FROM seller_customers")
        self.assertRejected("DELETE FROM watcher_checkpoints")
        self.assertRejected("UPDATE watcher_checkpoints SET tx_hash = NULL, tx_lt = NULL")
        self.assertRejected("UPDATE watcher_checkpoints SET tx_hash = NULL")
        self.raw("UPDATE sellers SET display_name = 'Renamed'")  # display name may change

    def test_manager_transaction_rolls_back_on_error(self):
        with self.assertRaises(RuntimeError):
            with self.engine.transaction() as conn:
                conn.execute("INSERT INTO pairing_codes (code_hash, seller_id, expires_at) "
                             "VALUES ('h', 1, '2026-11-23T08:05:00Z')")
                raise RuntimeError("boom")
        self.assertEqual(self.raw("SELECT count(*) FROM pairing_codes")[0][0], 0)
        with self.engine.transaction() as conn:
            conn.execute("INSERT INTO sessions (token_hash, seller_id, expires_at) "
                         "VALUES ('t', 1, '2026-11-24T08:00:00Z')")
        self.assertEqual(self.raw("SELECT count(*) FROM sessions")[0][0], 1)
        self.assertRejected("INSERT INTO sessions (token_hash, seller_id, expires_at) VALUES ('u', 9, 'x')")


if __name__ == "__main__":
    unittest.main()
