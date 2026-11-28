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
    parser.add_argument(
        "command",
        choices=["provision", "pair", "revoke", "migrate", "register-merchant", "merchant-key", "merchants", "telegram-start", "suspend", "activate"])
    parser.add_argument("--database", default=os.environ.get("DATABASE_PATH", "./till.db"))
    parser.add_argument("--backup-verified", action="store_true",
                        help="migrate: confirm Till is stopped and a whole-database backup was taken and verified")
    # M9 (docs/72 §9): merchant commands. register-merchant, merchant-key and telegram-start are mock-only.
    parser.add_argument("--merchant", type=int, default=1, help="pair, revoke, merchant-key, suspend, activate: merchant id (default 1)")
    parser.add_argument("--name", help="register-merchant: display name")
    parser.add_argument("--wallet", help="register-merchant: receiving wallet address (never a seed phrase or key)")
    parser.add_argument("--timezone", help="register-merchant: IANA time zone, e.g. Europe/London")
    parser.add_argument("--key-file", help="register-merchant, merchant-key: write the key here (new file, mode "
                                           "0600) instead of printing it once")
    parser.add_argument("--payload", help="telegram-start: m_<slug> (or the legacy s_1)")
    parser.add_argument("--telegram-id", type=int, help="telegram-start: synthetic numeric Telegram id")
    parser.add_argument("--username", help="telegram-start: synthetic Telegram username")
    args = parser.parse_args()
    if args.command == "migrate":
        return migrate(args.database, args.backup_verified)
    if args.command in ("register-merchant", "merchant-key", "telegram-start", "merchants", "suspend", "activate"):
        return merchant_command(args)
    Path(args.database).resolve().parent.mkdir(parents=True, exist_ok=True)
    with OrderEngine(args.database) as engine:
        auth = Auth(engine)
        if args.command == "provision":
            provision_mock(engine)
        if args.command in ("provision", "pair"):
            seller = 1 if args.command == "provision" else args.merchant
            print("SIMULATION only. Synthetic receiver is not a Till-owned wallet. Do not send funds.")
            print(f"One-use pairing code for merchant {seller} (5 minutes; enter in companion/preview):",
                  auth.issue_pairing_code(seller))
        else:
            auth.revoke_all(args.merchant)
            print(f"Sessions of merchant {args.merchant} revoked.")


def _emit_key(key, key_file):
    """Report the key. A ``key_file`` was already written durably BEFORE the hash was committed."""
    if key_file:
        print(f"Merchant key written once to {key_file} (mode 0600). Till stores only its hash.")
    else:
        print("Merchant key (shown ONCE; Till stores only its hash):", key)


def merchant_command(args):
    """M9 operator commands (docs/72 §9). Keys are printed once or written 0600; never logged."""
    from . import merchants
    from .provision import require_mock_database, telegram_start
    database = args.database
    if args.command != "merchants":
        try:
            require_mock_database(database)  # read-only; refuses before any write
        except RuntimeError as exc:
            raise SystemExit(str(exc).replace("Refusing fixtures", f"Refusing {args.command}")) from None
    elif not Path(database).is_file():
        raise SystemExit("Refusing merchants: database file not found")
    if args.key_file and os.path.lexists(args.key_file):
        raise SystemExit("Refusing: the key file already exists; choose a new path")
    with OrderEngine(database) as engine:
        try:
            if args.command == "register-merchant":
                from .provision import commit_with_key_file
                key = merchants.new_key()
                merchant = commit_with_key_file(args.key_file or None, key, lambda: engine.register_merchant(
                    args.name, args.wallet, args.timezone, key_hash=merchants.key_hash(key)))
                print("SIMULATION only. Registered merchant", merchant["id"], "·", merchant["display_name"], "·",
                      merchants.wallet_short(merchant["wallet_address"]), "·", merchant["timezone"], "·",
                      merchants.onboarding_payload(merchant["onboarding_slug"]))
                _emit_key(key, args.key_file)
            elif args.command == "merchant-key":
                from .provision import commit_with_key_file
                engine.merchant(args.merchant)
                key = merchants.new_key()
                commit_with_key_file(args.key_file or None, key,
                                     lambda: engine.set_merchant_key(args.merchant, merchants.key_hash(key)))
                print(f"Merchant {args.merchant}: a new console key replaces any previous one (the old key "
                      "stops working).")
                _emit_key(key, args.key_file)
            elif args.command in ("suspend", "activate"):
                # docs/75 (D-8): mock-only operator switch; a suspended merchant is denied everywhere.
                status = merchants.STATUS_SUSPENDED if args.command == "suspend" else merchants.STATUS_ACTIVE
                merchant = engine.set_merchant_status(args.merchant, status)
                print(f"Merchant {merchant['id']}: {merchant['status']}")
            elif args.command == "merchants":
                for m in engine.merchants():
                    print(f"{m['id']}\t{m['display_name']}\t{merchants.wallet_short(m['wallet_address'])}\t"
                          f"{m['timezone']}\t{m['status']}\t{merchants.onboarding_payload(m['onboarding_slug'])}")
            else:  # telegram-start
                if not isinstance(args.telegram_id, int) or not 0 < args.telegram_id < 2**63:
                    raise SystemExit("telegram-start needs a positive --telegram-id")
                result = telegram_start(engine, args.payload or "", args.telegram_id, args.username)
                if result["action"] != "upserted":
                    raise SystemExit("telegram-start: payload ignored (unknown, inactive or not a start payload)")
                print(f"SIMULATION: Telegram {result['telegram_id']} (@{result['username']}) joined merchant "
                      f"{result['seller_id']}.")
        except merchants.MerchantError as exc:
            raise SystemExit(f"Refused ({exc.code}): {exc.message}") from None
        except db.SchemaError:
            raise
        except Exception as exc:  # DomainError and friends: fixed, value-free text
            from .contracts import DomainError
            if isinstance(exc, DomainError):
                raise SystemExit(f"Refused: {exc}") from None
            raise


def migrate(database, backup_verified):
    """Offline additive schema v1/v2/v3/v4/v5/v6 -> v7 (audited history journal, docs/34 §7, the
    provisioning-boundary layer, docs/39 §3.2, the M6D-R2 chain-time reconciliation layer,
    docs/42 §6, the audited allocation-correction layer, docs/43, the multi-merchant layer,
    docs/72 §3, and the persistent provisioning audit layer, docs/88 §3.A).

    Atomic: an interruption leaves the valid previous schema. Existing payments, orders,
    receiver, journal and checkpoint are preserved; a v1 source also gets the immutable
    legacy journal boundary. Every pre-v3 checkpoint is disclosed as an immutable
    ``legacy_unattested_boundary``; no provisioning boundary and no historical evidence
    is fabricated. Every existing seller gets a merchant profile (Asia/Dubai, active) and no
    credential. The migration settles nothing. Rollback = restore the backup.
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
            merchant = conn.execute("SELECT origin, profiles_created, ledger_digest FROM merchant_schema_origin"
                                    ).fetchone()
            audit = conn.execute("SELECT origin, ledger_digest FROM provisioning_audit_schema_origin").fetchone()
            audit_rows = conn.execute("SELECT count(*) FROM provisioning_audit").fetchone()[0]
            current = [conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                       for table in ("payments", "orders", "watcher_checkpoints", "allocation_corrections")]
            _, ledger, _ = db._ledger_digest(conn)
            merchant_ledger = db.merchant_ledger_digest(conn)
    print(f"Schema v{db.SCHEMA_VERSION} ready (journal {row['origin']} at {row['migrated_at']}; "
          f"boundary layer {layer['origin']}; reconciliation layer {reconciliation['origin']}; "
          f"correction layer {correction['origin']}; merchant layer {merchant['origin']}; "
          f"provisioning audit layer {audit['origin']}); "
          f"{row['payment_count']} existing payment(s) preserved; legacy ledger digest {row['ledger_digest']}.")
    print(f"Now: {current[0]} payment(s), {current[1]} order(s) and {current[2]} checkpoint(s), all preserved "
          "unchanged (the migration adds tables and guards only; it rewrites no row); "
          f"current ledger digest {ledger}; {current[3]} allocation correction(s).")
    print(f"{layer['unattested_count']} existing checkpoint(s) disclosed as legacy_unattested_boundary; "
          "no provisioning boundary was fabricated.")
    print("Audited history coverage starts after the existing checkpoint; no evidence was backfilled.")
    print(f"Merchant layer: {merchant['profiles_created']} merchant profile(s) created (Asia/Dubai, active, no "
          f"console key); merchant ledger digest {merchant['ledger_digest']} recorded before the layer, "
          f"{merchant_ledger} now"
          f"{' (identical)' if merchant_ledger == merchant['ledger_digest'] else ' (the ledger changed after the migration was recorded)'}.")
    print(f"Provisioning audit layer (v7): {audit_rows} audit record(s); merchant ledger digest {audit['ledger_digest']} "
          f"recorded before the layer, {merchant_ledger} now"
          f"{' (identical)' if merchant_ledger == audit['ledger_digest'] else ' (the ledger changed after the layer was recorded)'}.")


if __name__ == "__main__":
    main()
