"""Local administration. Run from backend/ or with PYTHONPATH=backend."""
import argparse
import os
from pathlib import Path

from . import db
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
    """Offline additive schema v1/v2/v3/v4 -> v5 (audited history journal, docs/34 §7, the
    provisioning-boundary layer, docs/39 §3.2, the M6D-R2 chain-time reconciliation layer,
    docs/42 §6, and the audited allocation-correction layer, docs/43).

    Atomic: an interruption leaves the valid previous schema. Existing payments, orders,
    receiver, journal and checkpoint are preserved; a v1 source also gets the immutable
    legacy journal boundary. Every pre-v3 checkpoint is disclosed as an immutable
    ``legacy_unattested_boundary``; no provisioning boundary and no historical evidence
    is fabricated. The migration settles nothing. Rollback = restore the backup.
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
            layer = conn.execute("SELECT origin, unattested_count FROM boundary_schema_origin").fetchone()
            reconciliation = conn.execute("SELECT origin FROM reconciliation_schema_origin").fetchone()
            correction = conn.execute("SELECT origin FROM allocation_correction_schema_origin").fetchone()
            current = [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                       for table in ("payments", "orders", "watcher_checkpoints", "allocation_corrections")]
            _, ledger, _ = db._ledger_digest(conn)
    print(f"Schema v{db.SCHEMA_VERSION} ready (journal {row['origin']} at {row['migrated_at']}; "
          f"boundary layer {layer['origin']}; reconciliation layer {reconciliation['origin']}; "
          f"correction layer {correction['origin']}); "
          f"{row['payment_count']} existing payment(s) preserved; legacy ledger digest {row['ledger_digest']}.")
    print(f"Now: {current[0]} payment(s), {current[1]} order(s) and {current[2]} checkpoint(s), all preserved "
          "unchanged (the migration adds tables and guards only; it rewrites no row); "
          f"current ledger digest {ledger}; {current[3]} allocation correction(s).")
    print(f"{layer['unattested_count']} existing checkpoint(s) disclosed as legacy_unattested_boundary; "
          "no provisioning boundary was fabricated.")
    print("Audited history coverage starts after the existing checkpoint; no evidence was backfilled.")


if __name__ == "__main__":
    main()
