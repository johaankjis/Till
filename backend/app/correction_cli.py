"""Offline audited allocation correction of an existing late payment (docs/43).

Separate from ``app.cli`` on purpose: these are offline operator commands for a stopped
backend, never runtime routes. ``plan`` is strictly read-only (a ``mode=ro`` connection;
it also works on a v3/v4 backup copy, so the digest can be compared before and after the
migration). ``approval`` writes only the approval document (no database access).
``apply`` needs a verified schema v5 file, the acknowledged plan and approval digests and
``--backup-verified``; it applies in one transaction or verifies the exact replay.

    python -m app.correction_cli plan --database DB --payment-id N [--output plan.json]
    python -m app.correction_cli approval --plan plan.json --operator ID --reason TEXT \
        --approved-at T --deadline T [--output approval.json]
    python -m app.correction_cli apply --database DB --approval approval.json \
        --plan-digest HEX --approval-digest HEX --backup-verified
"""
import argparse
import json
import os
import sqlite3
import sys
from pathlib import Path

from . import allocation_correction, db, history
from .orders import OrderEngine


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["plan", "approval", "apply"])
    parser.add_argument("--database", default=os.environ.get("DATABASE_PATH", "./till.db"))
    parser.add_argument("--backup-verified", action="store_true",
                        help="apply: confirm Till is stopped and a whole-database backup was taken and verified")
    parser.add_argument("--payment-id", type=int, help="plan: the late payment's ledger id")
    parser.add_argument("--plan", help="approval: the plan JSON written by plan")
    parser.add_argument("--output", help="plan/approval: write the JSON document here (never overwrites)")
    parser.add_argument("--operator", help="approval: accountable operator identity")
    parser.add_argument("--reason", help="approval: explicit reason")
    parser.add_argument("--approved-at", help="approval: owner approval time (UTC, YYYY-MM-DDTHH:MM:SSZ)")
    parser.add_argument("--deadline", help="approval: explicitly approved UTC execution deadline (no default)")
    parser.add_argument("--approval", help="apply: the approval JSON document")
    parser.add_argument("--plan-digest", help="apply: the acknowledged plan digest")
    parser.add_argument("--approval-digest", help="apply: the acknowledged approval digest")
    args = parser.parse_args(argv)
    if args.command == "plan":
        return correction_plan(args.database, args.payment_id, args.output)
    if args.command == "approval":
        return correction_approval(args.plan, args.operator, args.reason, args.approved_at, args.deadline,
                                   args.output)
    return correction_apply(args.database, args.approval, args.plan_digest, args.approval_digest,
                            args.backup_verified)


def _read_only(database):
    """A strictly read-only connection (``mode=ro``): planning can never write."""
    path = Path(database)
    if not path.is_file():
        raise SystemExit("Refusing: database file not found.")
    conn = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _verify_schema_read_only(conn):
    version = conn.execute("PRAGMA user_version").fetchone()[0]
    try:
        if version == db.SCHEMA_VERSION:
            db.verify_current(conn)
        elif version == db.RECONCILIATION_SCHEMA_VERSION:
            db._verify_v4(conn)
        elif version == db.BOUNDARY_SCHEMA_VERSION:
            db._verify_v3(conn)
        else:
            raise SystemExit(f"Refusing: schema version {version} is not supported for correction planning.")
    except db.SchemaError as exc:
        raise SystemExit(f"Refusing: {exc}") from None
    if conn.execute("PRAGMA integrity_check").fetchone()[0] != "ok" \
            or conn.execute("PRAGMA foreign_key_check").fetchall():
        raise SystemExit("Refusing: SQLite integrity or foreign key check failed.")
    return version


def _write_json(document, output):
    text = history.canonical_text(document) + "\n"
    if output:
        target = Path(output)
        if target.exists():
            raise SystemExit("Refusing to overwrite an existing output file.")
        target.write_text(text, encoding="utf-8")
    else:
        sys.stdout.write(text)


def correction_plan(database, payment_id, output=None):
    """Read-only docs/43 plan for one late payment (works on a v3/v4 backup copy or the v5 file).

    Prints the canonical plan and its digest. Writes nothing to the database.
    """
    if payment_id is None:
        raise SystemExit("Refusing: --payment-id is required.")
    conn = _read_only(database)
    try:
        version = _verify_schema_read_only(conn)
        try:
            plan = allocation_correction.build_plan(conn, payment_id)
        except allocation_correction.CorrectionRefused as exc:
            raise SystemExit(f"NOT ELIGIBLE: {exc}") from None
    finally:
        conn.close()
    _write_json(plan, output)
    print(f"Schema v{version}; plan {allocation_correction.PLAN_VERSION} for payment {payment_id} -> "
          f"order {plan['order']['code']} ({plan['payment']['amount_nano']} nano).", file=sys.stderr)
    print(f"Scope: {plan['scope']}", file=sys.stderr)
    print(f"PLAN DIGEST {allocation_correction.plan_digest(plan)}", file=sys.stderr)
    return plan


def correction_approval(plan_path, operator, reason, approved_at, deadline, output=None):
    """Write the approval document for an owner decision (no database access).

    The deadline is mandatory and explicit; there is no default or extension.
    """
    if not plan_path or not operator or not reason or not approved_at or not deadline:
        raise SystemExit("Refusing: --plan, --operator, --reason, --approved-at and --deadline are all required.")
    plan = history.strict_json_loads(Path(plan_path).read_bytes())
    try:
        record = allocation_correction.approval_record(plan, operator=operator, reason=reason,
                                                       approved_at=approved_at, deadline_at=deadline)
    except allocation_correction.CorrectionRefused as exc:
        raise SystemExit(str(exc)) from None
    _write_json(record, output)
    print(f"PLAN DIGEST {record['plan_digest']}", file=sys.stderr)
    print(f"APPROVAL DIGEST {allocation_correction.approval_digest(record)}", file=sys.stderr)
    return record


def correction_apply(database, approval_path, plan_digest, approval_digest, backup_verified):
    """Apply one approved correction offline, in one transaction, or verify its exact replay."""
    if not backup_verified:
        raise SystemExit("Refusing to apply: stop Till, back up the whole database (and verify the restore), "
                         "then rerun with --backup-verified.")
    if not approval_path or not plan_digest or not approval_digest:
        raise SystemExit("Refusing: --approval, --plan-digest and --approval-digest are all required.")
    path = Path(database)
    if not path.is_file():
        raise SystemExit("Refusing to apply: database file not found.")
    for suffix in ("-wal", "-journal"):
        sidecar = Path(str(path) + suffix)
        if sidecar.exists() and sidecar.stat().st_size > 0:
            raise SystemExit(f"Refusing to apply: non-empty {sidecar.name} (is Till still running?).")
    approval = history.strict_json_loads(Path(approval_path).read_bytes())
    with OrderEngine(database) as engine:  # refuses anything but a verified v5 file; never migrates
        try:
            result = engine.apply_allocation_correction(approval, plan_digest=plan_digest,
                                                        approval_digest=approval_digest)
        except allocation_correction.CorrectionRefused as exc:
            raise SystemExit(f"NOT APPLIED (nothing changed): {exc}") from None
    print(json.dumps(result, sort_keys=True))
    if result["status"] == "replay":
        print("Already applied under this exact approval; verified, nothing written.", file=sys.stderr)
    else:
        print(f"Applied: order {result['order_code']} paid at {result['corrected_at']} by correction "
              f"{result['correction_id']}; customer receipt edit queued in the existing outbox.", file=sys.stderr)
    return result


if __name__ == "__main__":
    main()
