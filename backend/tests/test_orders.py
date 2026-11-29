"""OrderEngine lifecycle, scoping, views and notification tests (synthetic/offline)."""
from __future__ import annotations

import unittest
from datetime import datetime, timezone

from app.contracts import DomainError
from app.orders import (CODE_RE, display_refs, extract_code, generate_code, redact_error)
from test_orders_support import HALF, START, WALLET, WALLET_2, EngineCase, codes


class PureHelperTests(unittest.TestCase):
    def test_generate_code_shape_and_alphabet(self):
        seen = {generate_code() for _ in range(500)}
        self.assertEqual(len(seen), 500)
        for code in seen:
            self.assertRegex(code, CODE_RE)
            self.assertFalse(set(code[5:]) & set("01ILO"))

    def test_extract_code_boundaries(self):
        c = "TILL-7F3K9Q2M6R8X"
        self.assertEqual(extract_code(c), c)
        self.assertEqual(extract_code("  pay  till-7f3k9q2m6r8x  thanks "), c)
        self.assertEqual(extract_code(f"coffee ({c})."), c)
        for bad in [None, "", "hello", f"{c} {c}", f"{c} TILL-23456789ABCD", f"X{c}",
                    f"{c}A", f"{c}-2", f"{c}_", "TILL-7F3K9Q2M6R8", "TILL-7F3K9Q2M6R8O",
                    f"TILL- {c[5:]}", f"TILL-ABC {c}", f"{c} till-"]:
            self.assertIsNone(extract_code(bad), bad)
        # Only left-bounded TILL- counts as a candidate ("STILL-" is prose).
        self.assertEqual(extract_code(f"still-life {c}"), c)

    def test_display_refs_extend_until_distinct(self):
        a, b, c = "TILL-AAAAA2M6R8X9", "TILL-BBBBB2M6R8X9", "TILL-CCCCCCCCCCCC"
        refs = display_refs([a, b, c, a])
        self.assertEqual(refs[c], "…CCCCCC")
        self.assertNotEqual(refs[a], refs[b])
        self.assertEqual(refs[a], "…A2M6R8X9")
        self.assertEqual(refs[b], "…B2M6R8X9")
        x, y = "TILL-ABCDEFGHJKMN", "TILL-ZBCDEFGHJKMN"
        self.assertEqual(display_refs([x, y]), {x: "…ABCDEFGHJKMN", y: "…ZBCDEFGHJKMN"})

    def test_redact_error(self):
        msg = redact_error("POST https://api.telegram.org/bot123456:ABCDEFGHIJKLMNOPQRSTUVWX/send failed\x00\n"
                           "token 123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA")
        self.assertNotIn("telegram.org", msg)
        self.assertNotIn("AAAAAAAA", msg)
        self.assertNotIn("\x00", msg)
        self.assertLessEqual(len(redact_error("x" * 5 + " y" * 500)), 200)
        self.assertEqual(redact_error(""), "Telegram delivery failed")


class SellerCustomerTests(EngineCase):
    def test_provision_repeat_and_immutable_receiver(self):
        again = self.engine.provision_seller("Sam's Café", WALLET.upper().replace("0X", "0x"))
        self.assertEqual(again["wallet_address"], WALLET)
        self.assertEqual(again["display_name"], "Sam's Café")
        with self.assertRaises(DomainError):
            self.engine.provision_seller("Sam", WALLET_2)
        with self.assertRaises(DomainError):
            self.engine.provision_seller("Other", WALLET, seller_id=2)  # receiver already owned
        self.assertEqual(self.engine.get_seller(1)["wallet_address"], WALLET)

    def test_provision_rejects_non_canonical_or_bad_input(self):
        for addr in ["EQD__________________________________________0vo", "1:" + "a" * 64,
                     "0:" + "a" * 63, "0:" + "g" * 64, None]:
            with self.assertRaises(DomainError):
                self.engine.provision_seller("X", addr, seller_id=3)
        upper = self.engine.provision_seller("Up", "0:" + "AB" * 32, seller_id=4)
        self.assertEqual(upper["wallet_address"], "0:" + "ab" * 32)
        for bad_id in [True, 0, -1, 2**63, 1.0]:
            with self.assertRaises(DomainError):
                self.engine.provision_seller("X", WALLET_2, seller_id=bad_id)
        with self.assertRaises(DomainError):
            self.engine.get_seller(99)

    def test_upsert_customer_normalizes_and_numeric_id_authoritative(self):
        c = self.engine.upsert_customer(1, 1001, 5001, "@Alex")
        self.assertEqual((c["username"], c["chat_id"]), ("alex", 5001))
        # Username moves to a different verified numeric ID; stale holder released.
        self.engine.upsert_customer(1, 2002, 2002, "alex")
        rows = dict(self.raw("SELECT telegram_id, username FROM customers"))
        self.assertEqual(rows, {1001: None, 2002: "alex"})
        with self.assertRaises(DomainError):
            self.order(customer=1001)  # 1001 no longer has a current username
        for bad in ["bad name", "a" * 33, "über"]:
            with self.assertRaises(DomainError):
                self.engine.upsert_customer(1, 3003, 3003, bad)
        for tid in [True, 0, -5, 1.5]:
            with self.assertRaises(DomainError):
                self.engine.upsert_customer(1, tid, 1, "zed")
        with self.assertRaises(DomainError):
            self.engine.upsert_customer(9, 3003, 3003, "zed")


class CreateOrderTests(EngineCase):
    def test_create_order_fields(self):
        o = self.order()
        self.assertRegex(o["code"], CODE_RE)
        self.assertEqual(o["display_ref"], "…" + o["code"][-6:])
        self.assertEqual(
            {k: o[k] for k in ("seller_id", "customer_id", "customer", "amount_nano", "received_nano",
                                "remaining_nano", "extra_nano", "status", "created_at", "expires_at",
                                "paid_at", "cancelled_at", "terminal_at", "telegram_chat_id",
                                "telegram_message_id", "telegram_sync_pending", "telegram_error")},
            {"seller_id": 1, "customer_id": 1001, "customer": "alex", "amount_nano": "500000000",
             "received_nano": "0", "remaining_nano": "500000000", "extra_nano": "0", "status": "pending",
             "created_at": "2026-11-23T08:00:00Z", "expires_at": "2026-11-23T08:10:00Z", "paid_at": None,
             "cancelled_at": None, "terminal_at": None, "telegram_chat_id": 1001,
             "telegram_message_id": None, "telegram_sync_pending": True, "telegram_error": None})

    def test_exact_integer_amounts(self):
        self.assertEqual(self.order("s", amount="500000000")["amount_nano"], "500000000")
        self.assertEqual(self.order("max", amount=2**63 - 1)["amount_nano"], str(2**63 - 1))
        for i, bad in enumerate([True, False, 0.5, 5e8, 0, -1, 2**63, "0", "-5", "05", "5.0", "1e9",
                                 " 5", "", None, "9223372036854775808"]):
            with self.assertRaises(DomainError, msg=repr(bad)):
                self.order(f"bad{i}", amount=bad)
        self.assertEqual(self.raw("SELECT count(*) FROM orders")[0][0], 2)

    def test_membership_and_current_username_required(self):
        with self.assertRaises(DomainError):
            self.order(customer=4242)
        self.engine.provision_seller("Other", WALLET_2, seller_id=2)
        with self.assertRaises(DomainError):
            self.order(seller=2)  # alex is not a member of seller 2
        with self.assertRaises(DomainError):
            self.order(username="bob")
        self.assertEqual(self.order(username="@ALEX")["customer"], "alex")

    def test_idempotent_draft_and_mismatch_rejection(self):
        first = self.order("draft-1")
        self.clock.advance(5)
        again = self.order("draft-1")
        self.assertEqual(again["code"], first["code"])
        self.assertEqual(again["created_at"], first["created_at"])
        self.engine.upsert_customer(1, 2002, 2002, "bob")
        for kwargs in [dict(amount=HALF + 1), dict(customer=2002, username="bob"), dict(ttl_seconds=300)]:
            with self.assertRaises(DomainError):
                self.order("draft-1", **kwargs)
        self.engine.provision_seller("Other", WALLET_2, seller_id=2)
        self.engine.upsert_customer(2, 1001, 1001, "alex")
        with self.assertRaises(DomainError) as ctx:
            self.order("draft-1", seller=2)
        self.assertNotIn(first["code"], str(ctx.exception))
        self.assertEqual(self.raw("SELECT count(*) FROM orders")[0][0], 1)
        # A repeat after expiry returns the current (expired) state; never a new order.
        self.clock.advance(600)
        self.assertEqual(self.order("draft-1")["status"], "expired")

    def test_draft_and_ttl_validation(self):
        for i, draft in enumerate(["", "x" * 129, "has space", None, 5]):
            with self.assertRaises(DomainError):
                self.order(draft)
        for ttl in [0, -1, True, 600.0, 86401]:
            with self.assertRaises(DomainError):
                self.order("t", ttl_seconds=ttl)
        self.assertEqual(self.order("t", ttl_seconds=60)["expires_at"], "2026-11-23T08:01:00Z")

    def test_code_collision_retry_and_bad_factory(self):
        self.engine.close()
        self.engine = self.make_engine(code_factory=codes("TILL-AAAAAAAAAAAA", "TILL-AAAAAAAAAAAA",
                                                          "TILL-BBBBBBBBBBBB"))
        self.assertEqual(self.order("a")["code"], "TILL-AAAAAAAAAAAA")
        self.assertEqual(self.order("b")["code"], "TILL-BBBBBBBBBBBB")  # collision regenerated
        self.engine.close()
        self.engine = self.make_engine(code_factory=lambda: "TILL-AAAAAAAAAAAA")
        with self.assertRaises(RuntimeError):
            self.order("c")
        self.engine.close()
        self.engine = self.make_engine(code_factory=lambda: "TILL-0000000000OI")
        with self.assertRaises(RuntimeError):
            self.order("d")
        self.assertEqual(self.raw("SELECT count(*) FROM orders")[0][0], 2)


class ScopingAndCancelTests(EngineCase):
    def setUp(self):
        super().setUp()
        self.engine.provision_seller("Other", WALLET_2, seller_id=2)
        self.engine.upsert_customer(2, 1001, 1001, "alex")
        self.mine = self.order("mine")
        self.theirs = self.order("theirs", seller=2)

    def test_get_order_cross_seller(self):
        self.assertEqual(self.engine.get_order(self.mine["code"], 1)["code"], self.mine["code"])
        self.assertIsNone(self.engine.get_order(self.theirs["code"], 1))
        self.assertIsNotNone(self.engine.get_order(self.theirs["code"]))
        self.assertIsNone(self.engine.get_order("TILL-AAAAAAAAAAAA"))
        self.assertIsNone(self.engine.get_order(self.mine["code"].lower()))
        self.assertIsNone(self.engine.get_order(None))

    def test_cancel_scoped_and_terminal_never_reopens(self):
        with self.assertRaises(DomainError):
            self.engine.cancel_order(1, self.theirs["code"])
        with self.assertRaises(DomainError):
            self.engine.cancel_order(1, "…" + self.mine["code"][-6:])  # never by display ref
        self.assertEqual(self.engine.get_order(self.theirs["code"])["status"], "pending")
        self.clock.advance(30)
        c = self.engine.cancel_order(1, self.mine["code"])
        self.assertEqual((c["status"], c["cancelled_at"], c["terminal_at"]),
                         ("cancelled", "2026-11-23T08:00:30Z", "2026-11-23T08:00:30Z"))
        self.clock.advance(30)
        again = self.engine.cancel_order(1, self.mine["code"])
        self.assertEqual(again["cancelled_at"], "2026-11-23T08:00:30Z")
        self.clock.advance(600)
        self.assertEqual(self.engine.expire_orders(), 1)  # only seller 2's order
        self.assertEqual(self.engine.get_order(self.mine["code"])["status"], "cancelled")

    def test_cancel_of_due_order_reports_expired(self):
        self.clock.advance(600)
        self.assertEqual(self.engine.cancel_order(1, self.mine["code"])["status"], "expired")


class ExpiryTests(EngineCase):
    def test_deadline_boundary_and_scoping(self):
        o = self.order()
        self.clock.set(datetime(2026, 11, 23, 8, 9, 59, 999999, tzinfo=timezone.utc))
        self.assertEqual(self.engine.expire_orders(1), 0)
        self.assertEqual(self.engine.get_order(o["code"])["status"], "pending")
        self.clock.set(datetime(2026, 11, 23, 8, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(self.engine.get_order(o["code"])["status"], "expired")  # read expires first
        self.assertEqual(self.engine.expire_orders(), 0)
        ex = self.engine.get_order(o["code"])
        self.assertEqual(ex["terminal_at"], ex["expires_at"])

    def test_expire_orders_counts(self):
        self.order("a")
        self.order("b")
        self.clock.advance(60)
        self.order("c")
        self.clock.advance(540)
        self.assertEqual(self.engine.expire_orders(1), 2)
        self.assertEqual(self.engine.expire_orders(1), 0)

    def test_naive_clock_rejected(self):
        self.engine.close()
        self.engine = self.make_engine(clock=lambda: datetime(2026, 1, 1))
        with self.assertRaises(ValueError):
            self.engine.now()


class ViewTests(EngineCase):
    def test_today_dubai_paid_at_day_requested_amounts(self):
        # 2026-11-23 Dubai day = [2026-11-22T20:00Z, 2026-11-23T20:00Z)
        self.clock.set(datetime(2026, 11, 23, 19, 59, 0, tzinfo=timezone.utc))
        a = self.order("a")
        self.clock.advance(59)  # 19:59:59Z, still the 23rd in Dubai
        self.pay(self.obs(HALF + 7, a["code"]))  # overpaid; only requested counts
        b = self.order("b", amount=HALF * 2)
        self.pay(self.obs(1, b["code"]))  # partial: excluded
        t = self.engine.today(1)
        self.assertEqual(t, {"business_date": "2026-11-23", "timezone": "Asia/Dubai", "count": 1,
                             "total_nano": "500000000"})
        self.clock.advance(1)  # 20:00:00Z = 2026-11-24 00:00 Dubai
        c = self.order("c")
        self.pay(self.obs(HALF, c["code"]))
        t2 = self.engine.today(1)
        self.assertEqual((t2["business_date"], t2["count"], t2["total_nano"]), ("2026-11-24", 1, "500000000"))
        snap = self.engine.snapshot(1)
        self.assertEqual(snap["today"], {"count": 1, "total_nano": "500000000"})
        self.assertEqual([o["code"] for o in snap["recent_terminal_orders"]], [c["code"]])

    def test_today_sums_beyond_int64_exactly(self):
        big = 2**63 - 1
        a, b = self.order("a", amount=big), self.order("b", amount=big)
        self.pay(self.obs(big, a["code"]), self.obs(big, b["code"]))
        self.assertEqual(self.engine.today(1)["total_nano"], str(2 * big))

    def test_snapshot_shape_order_collisions_and_problems(self):
        self.engine.close()
        self.engine = self.make_engine(code_factory=codes(
            "TILL-AAAAAA2M6R8X", "TILL-BBBBBB2M6R8X", "TILL-CCCCCCCCCCCC", "TILL-DDDDDDDDDDDD"))
        a = self.order("a")
        self.clock.advance(1)
        b = self.order("b")
        c = self.order("c")
        d = self.order("d")
        self.pay(self.obs(100, a["code"]),  # partial on a
                 self.obs(HALF, d["code"]),  # d paid
                 self.obs(5, "no code here"), self.obs(6, "TILL-ZZZZZZ2M6R8X"))
        self.engine.cancel_order(1, a["code"])  # partial_closed
        self.engine.fail_notification(b["code"], "network down")
        snap = self.engine.snapshot(1)
        self.assertEqual(set(snap), {"type", "server_time", "business_date", "timezone", "today", "open_orders",
                                     "recent_terminal_orders", "problems", "simulation"})
        self.assertEqual(snap["type"], "snapshot")
        self.assertTrue(snap["simulation"])
        self.assertEqual(snap["timezone"], "Asia/Dubai")
        # newest first, full-code ascending tie-break
        self.assertEqual([o["code"] for o in snap["open_orders"]], [b["code"], c["code"]])
        self.assertEqual({o["code"] for o in snap["recent_terminal_orders"]}, {a["code"], d["code"]})
        refs = {o["code"]: o["display_ref"] for o in snap["open_orders"] + snap["recent_terminal_orders"]}
        self.assertEqual(refs[a["code"]], "…A2M6R8X")
        self.assertEqual(refs[b["code"]], "…B2M6R8X")
        self.assertEqual(refs[c["code"]], "…CCCCCC")
        kinds = [(p["kind"], p.get("code") or p.get("referenced_code")) for p in snap["problems"]]
        self.assertIn(("invalid_comment", None), kinds)
        self.assertIn(("unknown_code", "TILL-ZZZZZZ2M6R8X"), kinds)
        self.assertIn(("partial_closed", a["code"]), kinds)
        self.assertIn(("delivery_error", b["code"]), kinds)
        unknown = next(p for p in snap["problems"] if p["kind"] == "unknown_code")
        self.assertEqual(unknown["display_ref"], "…Z2M6R8X")  # collides with a/b suffixes
        invalid = next(p for p in snap["problems"] if p["kind"] == "invalid_comment")
        self.assertIsNone(invalid["display_ref"])
        partial = next(p for p in snap["problems"] if p["kind"] == "partial_closed")
        self.assertEqual((partial["received_nano"], partial["status"]), ("100", "cancelled"))

    def test_snapshot_history_bounded_except_delivery_errors(self):
        a = self.order("a")
        self.pay(self.obs(3, "junk"))
        self.engine.fail_notification(a["code"], "blocked by user")
        self.engine.cancel_order(1, a["code"])
        self.clock.advance(days=1)
        snap = self.engine.snapshot(1)
        self.assertEqual(snap["recent_terminal_orders"], [])
        self.assertEqual([p["kind"] for p in snap["problems"]], ["delivery_error"])
        self.assertEqual(len(self.engine.list_payments(1)), 1)  # evidence retained in ledger

    def test_snapshot_expires_due_orders_and_non_simulation_flag(self):
        self.order("a")
        self.clock.advance(600)
        snap = self.engine.snapshot(1)
        self.assertEqual(snap["open_orders"], [])
        self.assertEqual(snap["recent_terminal_orders"][0]["status"], "expired")
        self.engine.provision_seller("Real", "0:" + "ab" * 32, seller_id=7)
        self.assertFalse(self.engine.snapshot(7)["simulation"])
        with self.assertRaises(DomainError):
            self.engine.snapshot(99)


class NotificationTests(EngineCase):
    def test_ack_fingerprint_and_retry(self):
        o = self.order()
        pending = self.engine.pending_notifications(1)
        self.assertEqual([p["code"] for p in pending], [o["code"]])
        self.assertEqual(pending[0]["telegram_chat_id"], 1001)
        self.engine.ack_notification(o["code"], 1001, 77, "pending", "0")
        self.assertEqual(self.engine.pending_notifications(1), [])
        # Payment arrives while an edit is in flight: stale ack keeps it pending.
        self.pay(self.obs(100, o["code"]))
        self.engine.ack_notification(o["code"], 1001, 77, "pending", "0")
        after = self.engine.get_order(o["code"])
        self.assertTrue(after["telegram_sync_pending"])
        self.assertEqual(after["telegram_message_id"], 77)
        self.engine.fail_notification(o["code"], "edit failed https://api.telegram.org/bot1:secret")
        failed = self.engine.get_order(o["code"])
        self.assertTrue(failed["telegram_sync_pending"])
        self.assertNotIn("telegram.org", failed["telegram_error"])
        # Same amount but wrong status is still stale.
        self.engine.ack_notification(o["code"], 1001, 77, "pending", "100")
        self.assertIsNotNone(self.engine.get_order(o["code"])["telegram_error"])
        self.engine.ack_notification(o["code"], 1001, 78, "underpaid", "100")
        done = self.engine.get_order(o["code"])
        self.assertEqual((done["telegram_sync_pending"], done["telegram_error"], done["telegram_message_id"]),
                         (False, None, 78))

    def test_pending_notifications_reflect_expiry_and_cancel(self):
        o = self.order()
        self.engine.ack_notification(o["code"], 1001, 1, "pending", "0")
        self.clock.advance(600)
        pending = self.engine.pending_notifications(1)
        self.assertEqual([(p["code"], p["status"]) for p in pending], [(o["code"], "expired")])

    def test_ack_validation(self):
        o = self.order()
        for args in [("TILL-AAAAAAAAAAAA", 1, 1, "pending", "0"), (o["code"], True, 1, "pending", "0"),
                     (o["code"], 1, 0, "pending", "0"), (o["code"], 1, 1, "bogus", "0"),
                     (o["code"], 1, 1, "pending", "-1"), (o["code"], 1, 1, "pending", 0.0)]:
            with self.assertRaises(DomainError, msg=repr(args)):
                self.engine.ack_notification(*args)
        with self.assertRaises(DomainError):
            self.engine.fail_notification("TILL-AAAAAAAAAAAA", "x")


if __name__ == "__main__":
    unittest.main()
