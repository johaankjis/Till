"""Thread-safety, restart persistence and schema bootstrap tests (synthetic/offline)."""
from __future__ import annotations

import sqlite3
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor

from app import db
from app.contracts import Checkpoint, PaymentObservation, DomainError
from app.orders import OrderEngine
from test_orders_support import HALF, WALLET, EngineCase, codes


def run_parallel(n, fn):
    barrier = threading.Barrier(n)

    def task(i):
        barrier.wait()
        return fn(i)

    with ThreadPoolExecutor(max_workers=n) as pool:
        futures = [pool.submit(task, i) for i in range(n)]
        return [f.exception() or f.result() for f in futures]


class ConcurrencyTests(EngineCase):
    def test_concurrent_confirmations_of_one_draft_create_one_order(self):
        results = run_parallel(16, lambda i: self.order("same-draft"))
        self.assertEqual(len({r["code"] for r in results}), 1)
        self.assertEqual(self.raw("SELECT count(*) FROM orders")[0][0], 1)

    def test_concurrent_mismatched_confirmations(self):
        results = run_parallel(12, lambda i: self.order("d", amount=HALF + (i % 2)))
        orders = [r for r in results if isinstance(r, dict)]
        errors = [r for r in results if isinstance(r, Exception)]
        self.assertEqual(len(orders) + len(errors), 12)
        self.assertTrue(all(isinstance(e, DomainError) for e in errors))
        self.assertEqual(len({(o["code"], o["amount_nano"]) for o in orders}), 1)
        self.assertEqual(self.raw("SELECT count(*) FROM orders")[0][0], 1)

    def test_concurrent_distinct_drafts_get_distinct_codes(self):
        results = run_parallel(24, lambda i: self.order(f"draft-{i}"))
        self.assertEqual(len({r["code"] for r in results}), 24)

    def test_concurrent_duplicate_payment_batches_count_once(self):
        o = self.order()
        p = self.obs(100, o["code"], tx_hash="dup", lt=50)
        results = run_parallel(16, lambda i: self.pay(p))
        self.assertEqual({r[0]["id"] for r in results}, {results[0][0]["id"]})
        self.assertEqual(self.engine.get_order(o["code"])["received_nano"], "100")

    def test_concurrent_payments_cancel_and_snapshots_stay_consistent(self):
        o = self.order(amount=10 * 16)

        def work(i):
            if i == 7:
                return self.engine.cancel_order(1, o["code"])
            if i % 3 == 0:
                return self.engine.snapshot(1)
            return self.pay(self.obs(10, o["code"], tx_hash=f"p{i}", lt=100 + i))

        results = run_parallel(16, work)
        self.assertFalse([r for r in results if isinstance(r, Exception)])
        final = self.engine.get_order(o["code"])
        allocated = sum(int(p["amount_nano"]) for p in self.engine.list_payments(1)
                        if p["classification"] == "allocated")
        self.assertEqual(int(final["received_nano"]), allocated)
        self.assertEqual(final["status"], "cancelled")  # 9 payers x 10 < 160 requested
        late = [p for p in self.engine.list_payments(1) if p["classification"] == "late"]
        self.assertEqual(len(late) + allocated // 10, 9)  # each transfer either allocated or late

    def test_nested_transaction_savepoint(self):
        with self.engine.transaction() as conn:
            conn.execute("INSERT INTO sessions (token_hash, seller_id, expires_at) VALUES ('a', 1, 'x')")
            with self.assertRaises(ValueError):
                with self.engine.transaction() as inner:
                    inner.execute("INSERT INTO sessions (token_hash, seller_id, expires_at) VALUES ('b', 1, 'x')")
                    raise ValueError("inner")
            self.engine.get_seller(1)  # public methods reuse the same lock/transaction
        self.assertEqual([r[0] for r in self.raw("SELECT token_hash FROM sessions")], ["a"])


class RestartTests(EngineCase):
    def test_state_survives_restart_and_codes_never_reused(self):
        self.engine.close()
        self.engine = self.make_engine(code_factory=codes("TILL-AAAAAAAAAAAA"))
        o = self.order("a")
        [first] = self.commit(self.obs(100, o["code"], lt=10))  # M6B: audited history batch
        head = self.chain.head()
        self.engine.cancel_order(1, o["code"])
        self.engine.close()
        with self.assertRaises(RuntimeError):
            self.engine.get_seller(1)

        self.engine = self.make_engine(code_factory=codes("TILL-AAAAAAAAAAAA", "TILL-BBBBBBBBBBBB"))
        self.assertEqual(self.engine.get_checkpoint(1), head)
        restored = self.engine.get_order(o["code"])
        self.assertEqual((restored["status"], restored["received_nano"]), ("cancelled", "100"))
        self.assertEqual(self.order("a")["code"], o["code"])  # durable draft dedupe across restart
        self.assertEqual(self.order("b")["code"], "TILL-BBBBBBBBBBBB")  # terminal code not reissued
        self.assertEqual([p["code"] for p in self.engine.pending_notifications(1)],
                         [o["code"], "TILL-BBBBBBBBBBBB"])  # sync work resumes after restart
        self.pay(PaymentObservation(WALLET, first["tx_hash"], first["tx_lt"], first["chain_time"], 100,
                                    o["code"]))  # replay after restart: no-op
        self.assertEqual(self.chain.commit(self.engine)["status"], "noop")  # journal replay: no-op
        self.assertEqual(len(self.engine.list_payments(1)), 1)

    def test_schema_version_and_foreign_db_refused(self):
        with sqlite3.connect(self.path) as conn:
            self.assertEqual(conn.execute("PRAGMA user_version").fetchone()[0], db.SCHEMA_VERSION)
        other = self.tmp / "foreign.db"
        with sqlite3.connect(other) as conn:
            conn.execute("CREATE TABLE stuff (x)")
        with self.assertRaises(db.SchemaError):
            OrderEngine(other)
        future = self.tmp / "future.db"
        with sqlite3.connect(future) as conn:
            conn.execute("PRAGMA user_version = 99")
        with self.assertRaises(db.SchemaError):
            OrderEngine(future)


if __name__ == "__main__":
    unittest.main()
