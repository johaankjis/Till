"""Mock-only demo roster (M7C, docs/52): ``python -m app.demo_fixtures --database <path>``.

Registers the synthetic demo customers (``provision.DEMO_CUSTOMERS``) to the mock seller,
idempotently. Refuses, before any write, unless the database is the provisioned mock
seller (synthetic unowned receiver + its checkpoint); a testnet-demo database is always
refused. Creates no order, payment, session or other record and calls no service.

Kept separate from ``app.cli`` on purpose: the operator CLI's command list is pinned by
the audit-guard tests (no record/profile/approve/skip/reset commands).
"""
import argparse
import os

from .provision import add_demo_customers


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", default=os.environ.get("DATABASE_PATH", "./till.db"))
    args = parser.parse_args(argv)
    try:
        roster = add_demo_customers(args.database)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    print("SIMULATION only. Demo customers registered to the mock seller (synthetic ids; no orders created):")
    for customer in roster:
        print(f"  {customer['customer_id']} @{customer['username']}")


if __name__ == "__main__":
    main()
