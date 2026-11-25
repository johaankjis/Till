"""Regenerate ``stage2_v3.sql`` with the DEPLOYED d196617 (schema v3) code, offline.

Not a test and never imported by the test suite. It documents and reproduces how
the durable docs/43 fixture was made: the exact deployed release
``d196617cadfa7be5e9b7a0238a2fcd4950093461`` records the second live payment of
``TILL-T6VY9DN42UHQ`` as ``late`` when its stale provider listing finally catches
up at the observation time reported by the operator's Stage 2 report.

Usage (from a clean checkout; no network, no credentials, no operator database)::

    mkdir /tmp/d196617 && git archive d196617 backend docs/references | tar -x -C /tmp/d196617
    python -I backend/tests/fixtures/m43_late_allocation/generate_stage2_v3.py /tmp/d196617 OUTDIR

Inputs (all GENUINE, read-only provider bodies already committed in this repository):

* the four pre-boundary rows of docs/references/f1-testnet-records-2026-11-25/
  (served by the d196617 ``tests/boundary_support.FixtureClient``), provisioned with
  the d196617 two-phase audited provisioning (boundary head LT 112006266000003);
* the payment row ``VL9Y50Cj…`` LT 112136878000001 exactly as committed in
  backend/tests/fixtures/m6d_r2_toncenter/seller_asc_after_checkpoint.json.

SYNTHETIC (stated, not chain evidence): the provisioning wall time, the customer
username/IDs, the Telegram message identities (MockTelegramTransport) and the
order draft id. Times taken from the Stage 2 report: order created
2026-11-25T20:03:10Z, expired 20:13:10Z, chain time 20:04:16Z, payment observed
(first committed by the old watcher) 2026-11-25T22:15:38Z.
"""
from __future__ import annotations

import asyncio
import sqlite3
import sys
import tempfile
from datetime import datetime, timezone
from pathlib import Path

CURRENT = Path(__file__).resolve()
R2_FIXTURES = CURRENT.parents[1] / "m6d_r2_toncenter"

ORDER_CODE = "TILL-T6VY9DN42UHQ"
AMOUNT = 500_000_000
PROVISION_TIME = datetime(2026, 11, 25, 16, 0, 0, tzinfo=timezone.utc)   # SYNTHETIC
CREATED = datetime(2026, 11, 25, 20, 3, 10, tzinfo=timezone.utc)
EXPIRED = datetime(2026, 11, 25, 20, 13, 10, tzinfo=timezone.utc)
OBSERVED = datetime(2026, 11, 25, 22, 15, 38, tzinfo=timezone.utc)


def build(source_root: Path, out_dir: Path) -> Path:
    sys.path[:0] = [str(source_root / "backend"), str(source_root / "backend" / "tests")]
    from app import boundary, db, history, provision  # noqa: E402  (d196617 code)
    from app.orders import ManualClock, OrderEngine
    from app.telegram import BotAdapter, MockTelegramTransport
    from app.watcher import Watcher
    from boundary_support import FixtureClient, RECEIVER, live_config_for

    assert db.SCHEMA_VERSION == 3 and db.SOURCE_VERSION == "till-backend m6d provisioning-boundary v3"
    payment_row = history.strict_json_loads(
        (R2_FIXTURES / "seller_asc_after_checkpoint.json").read_bytes())["transactions"][0]

    with tempfile.TemporaryDirectory() as tmp:
        config = live_config_for(tmp, name="stage2.db")
        confirm = boundary.capture_boundary(FixtureClient(), RECEIVER, clock=lambda: PROVISION_TIME).confirmation
        provision.provision_testnet_database(config, FixtureClient(), confirm, clock=lambda: PROVISION_TIME)
        clock = ManualClock(CREATED)
        transport = MockTelegramTransport()
        bot = BotAdapter(transport, config.public_base_url)
        with OrderEngine(config.database_path, clock=clock, code_factory=lambda: ORDER_CODE) as engine:
            engine.upsert_customer(1, 1001, 1001, "alex")
            order = engine.create_order(1, 1001, "alex", AMOUNT, "stage2-incident-draft")
            assert (order["created_at"], order["expires_at"]) == ("2026-11-25T20:03:10Z", "2026-11-25T20:13:10Z")
            asyncio.run(bot.sync_pending(engine))          # request message sent
            clock.set(EXPIRED)
            engine.expire_orders(1)
            asyncio.run(bot.sync_pending(engine))          # EXPIRED edit delivered
            clock.set(OBSERVED)
            chain = FixtureClient()
            chain.append(payment_row)                      # the provider listing has caught up
            summary = Watcher(engine, chain, clock=engine.now).poll_once()
            assert summary["status"] == "healthy" and summary["applied"] == 1, summary
            payment = engine.list_payments(1)[0]
            assert (payment["id"], payment["classification"], payment["order_code"]) == (1, "late", None)
            assert engine.get_order(ORDER_CODE)["status"] == "expired"
        conn = sqlite3.connect(config.database_path)
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 3
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        lines = list(conn.iterdump())
        conn.close()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / "stage2_v3.sql"
    target.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return target


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit(__doc__)
    print(build(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve()))
