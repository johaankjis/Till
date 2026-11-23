"""Local administration. Run from backend/ or with PYTHONPATH=backend."""
import argparse
import os
from pathlib import Path

from .auth import Auth
from .orders import OrderEngine
from .provision import provision_mock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["provision", "pair", "revoke", "migrate"])
    parser.add_argument("--database", default=os.environ.get("DATABASE_PATH", "./till.db"))
    parser.add_argument("--backup-verified", action="store_true",
                        help="migrate: confirm Till is stopped and a whole-database backup was taken and verified")
    args = parser.parse_args()
    if args.command == "migrate":
        return migrate(args.database, args.backup_verified)
    Path(args.database).resolve().parent.mkdir(parents=True, exist_ok=True)
    with OrderEngine(args.database) as engine:
        auth = Auth(engine)
        if args.command == "provision":
            provision_mock(engine)
        if args.command in ("provision", "pair"):
            print("SIMULATION only. Synthetic receiver is not a Till-owned wallet. Do not send funds.")
            print("One-use pairing code (5 minutes; enter in companion/preview):", auth.issue_pairing_code())
        else:
            auth.revoke_all()
            print("Seller sessions revoked.")


def migrate(database, backup_verified):
    """Offline additive schema v1 -> v2 (audited history journal; docs/34 §7).

    Atomic: an interruption leaves the valid v1 schema. Existing payments, orders,
    receiver and checkpoint are preserved and an immutable legacy audit boundary is
    recorded. No historical evidence is fabricated. Rollback = restore the backup.
    """
    if not backup_verified:
        raise SystemExit("Refusing to migrate: stop Till, back up the whole database (and verify the "
                         "restore), then rerun with --backup-verified.")
    if not Path(database).is_file():
        raise SystemExit("Refusing to migrate: database file not found (migration never creates one).")
    with OrderEngine(database, migrate_legacy=True) as engine:
        with engine.transaction() as conn:
            row = conn.execute("SELECT origin, migrated_at, payment_count, ledger_digest "
                               "FROM legacy_audit_boundary").fetchone()
    print(f"Schema v2 ready ({row['origin']} at {row['migrated_at']}); {row['payment_count']} existing "
          f"payment(s) preserved; legacy ledger digest {row['ledger_digest']}.")
    print("Audited history coverage starts after the existing checkpoint; no evidence was backfilled.")


if __name__ == "__main__":
    main()
