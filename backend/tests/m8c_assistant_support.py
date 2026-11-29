"""M8C assistant fixtures: a mock ledger with known orders (synthetic; no chain, no Telegram)."""
import hashlib
from datetime import datetime, timedelta, timezone

from app.contracts import PaymentObservation
from app.orders import SYNTHETIC_RECEIVER, ManualClock, OrderEngine
from app.provision import provision_mock

NOW = datetime(2026, 11, 27, 8, 0, 0, tzinfo=timezone.utc)  # 12:00 Dubai, business day 2026-11-27
ROSTER = [(1002, "maria_coffee_roasters"), (1003, "bob"), (1004, "merchant_vip_customer_dubai_2026"),
          (1005, "johaan_jis"), (1006, "maria_santos")]
_ALPHABET = "23456789ABCDEFGHJKMNPQRSTUVWXYZ"
CODES = ["TILL-AAAAAAAAAA" + a + b for a in _ALPHABET for b in _ALPHABET]


def ledger(tmp_path):
    """Returns ``(engine, clock, orders)``; ``orders`` maps a label to its order dict.

    alex:   A_PAID 3 GRAM paid today; A_OPEN 0.25 GRAM pending (latest)
    bob:    B_YDAY 2 GRAM paid yesterday (Dubai); B_UNDER 1.5 GRAM underpaid (0.5 received)
    maria_santos: M_DUE 20 GRAM still 'pending' in the DB but past expires_at (shown expired)
    johaan_jis:   J_CANCEL 0.000000001 GRAM cancelled
    """
    tmp_path.mkdir(parents=True, exist_ok=True)
    clock = ManualClock(NOW - timedelta(days=1))
    codes = iter(CODES)
    engine = OrderEngine(tmp_path / "assistant.db", clock=clock, code_factory=lambda: next(codes))
    provision_mock(engine)
    for cid, name in ROSTER:
        engine.upsert_customer(1, cid, cid, name)
    lt = iter(range(5000, 6000))

    def pay(order, amount):
        n = next(lt)
        obs = PaymentObservation(SYNTHETIC_RECEIVER, hashlib.sha256(str(n).encode()).hexdigest()[:64], str(n),
                                 clock().strftime("%Y-%m-%dT%H:%M:%SZ"), amount, order["code"], "testnet")
        engine.process_batch(1, [obs], None)

    orders = {}
    orders["B_YDAY"] = engine.create_order(1, 1003, "bob", 2_000_000_000, "d-b-yday")
    pay(orders["B_YDAY"], 2_000_000_000)
    clock.set(NOW - timedelta(hours=2))
    orders["M_DUE"] = engine.create_order(1, 1006, "maria_santos", 20_000_000_000, "d-m-due", ttl_seconds=600)
    orders["J_CANCEL"] = engine.create_order(1, 1005, "johaan_jis", 1, "d-j-cancel")
    engine.cancel_order(1, orders["J_CANCEL"]["code"])
    clock.set(NOW - timedelta(minutes=30))
    orders["A_PAID"] = engine.create_order(1, 1001, "alex", 3_000_000_000, "d-a-paid")
    pay(orders["A_PAID"], 3_000_000_000)
    clock.set(NOW - timedelta(minutes=5))
    orders["B_UNDER"] = engine.create_order(1, 1003, "bob", 1_500_000_000, "d-b-under")
    pay(orders["B_UNDER"], 500_000_000)
    clock.set(NOW - timedelta(minutes=1))
    orders["A_OPEN"] = engine.create_order(1, 1001, "alex", 250_000_000, "d-a-open")
    clock.set(NOW)
    return engine, clock, orders


def digest(engine) -> str:
    """Every row of every table, hashed: proves a read wrote nothing."""
    h = hashlib.sha256()
    with engine.transaction() as conn:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table' ORDER BY name")]
        for table in tables:
            for row in conn.execute(f"SELECT * FROM {table} ORDER BY rowid"):
                h.update(repr(tuple(row)).encode())
    return h.hexdigest()


def roster(engine):
    return sorted(engine.customer_roster(1), key=lambda c: c["customer_id"])
