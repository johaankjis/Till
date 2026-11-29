from datetime import datetime, timezone
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.auth import Auth, PairingRateLimit, digest
from app.contracts import DomainError, PaymentObservation
from app.orders import ManualClock, OrderEngine, SYNTHETIC_RECEIVER
from app.provision import provision_mock


class AuthAndCompositionTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.clock = ManualClock(datetime(2026, 11, 23, 8, tzinfo=timezone.utc))
        self.engine = OrderEngine(Path(self.temp.name) / "test.db", clock=self.clock)
        provision_mock(self.engine)
        self.auth = Auth(self.engine)

    def tearDown(self):
        self.engine.close()
        self.temp.cleanup()

    def test_one_use_hash_only_and_revocation(self):
        code = self.auth.issue_pairing_code()
        result = self.auth.pair(code)
        token = result["session_token"]
        self.assertEqual(self.auth.authenticate(token), 1)
        with self.engine.transaction() as conn:
            self.assertEqual(conn.execute("SELECT code_hash FROM pairing_codes").fetchone()[0], digest(code))
            self.assertEqual(conn.execute("SELECT token_hash FROM sessions").fetchone()[0], digest(token))
            self.assertNotIn(token, "\n".join(conn.iterdump()))
        with self.assertRaises(DomainError):
            self.auth.pair(code)
        self.auth.revoke_all()
        with self.assertRaises(DomainError):
            self.auth.authenticate(token)

    def test_expiration_boundaries(self):
        code = self.auth.issue_pairing_code()
        self.clock.advance(seconds=300)
        with self.assertRaises(DomainError):
            self.auth.pair(code)
        code = self.auth.issue_pairing_code()
        token = self.auth.pair(code)["session_token"]
        self.clock.advance(hours=24)
        with self.assertRaises(DomainError):
            self.auth.authenticate(token)

    def test_failed_attempts_commit_and_global_rate_limit(self):
        code = self.auth.issue_pairing_code()
        wrong = "000000" if code != "000000" else "111111"
        for _ in range(5):
            with self.assertRaises(DomainError):
                self.auth.pair(wrong)
        with self.engine.transaction() as conn:
            row = conn.execute("SELECT * FROM pairing_codes").fetchone()
            self.assertEqual(row["failed_attempts"], 5)
            self.assertIsNotNone(row["consumed_at"])
        with self.assertRaises(PairingRateLimit):
            self.auth.pair(code)
        self.clock.advance(seconds=60)
        with self.assertRaises(DomainError):
            self.auth.pair(code)

    def test_concurrent_pairing_has_one_winner(self):
        code = self.auth.issue_pairing_code()
        def pair():
            try:
                return self.auth.pair(code)
            except DomainError:
                return None
        with ThreadPoolExecutor(max_workers=4) as pool:
            winners = [r for r in pool.map(lambda _: pair(), range(4)) if r]
        self.assertEqual(len(winners), 1)
        self.assertEqual(self.auth.authenticate(winners[0]["session_token"]), 1)

    def test_notification_ack_handles_exact_overpayment_sum_above_int64(self):
        order = self.engine.create_order(1, 1001, "alex", 500_000_000, "overpay-draft")
        payments = [PaymentObservation(SYNTHETIC_RECEIVER, "first", "1", "2026-11-23T08:00:00Z", 1, order["code"]),
                    PaymentObservation(SYNTHETIC_RECEIVER, "second", "2", "2026-11-23T08:00:00Z", 2**63 - 1, order["code"])]
        self.engine.process_batch(1, payments)
        order = self.engine.get_order(order["code"])
        self.assertEqual(order["received_nano"], str(2**63))
        self.engine.ack_notification(order["code"], 1001, 1, "paid", order["received_nano"])
        self.assertFalse(self.engine.get_order(order["code"])["telegram_sync_pending"])
