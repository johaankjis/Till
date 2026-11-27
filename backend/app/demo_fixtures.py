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

from .provision import add_demo_customers, add_two_merchants


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--database", default=os.environ.get("DATABASE_PATH", "./till.db"))
    parser.add_argument("--two-merchants", action="store_true",
                        help="M9: also add merchant 2 (Noor Bakery, SIMULATION) with its synthetic roster")
    parser.add_argument("--key-file", help="--two-merchants: write merchant 2's new key here (mode 0600) "
                                           "instead of printing it")
    args = parser.parse_args(argv)
    if args.key_file and not args.two_merchants:
        raise SystemExit("--key-file applies only to --two-merchants")
    try:
        if args.two_merchants:
            return _two_merchants(args)
        roster = add_demo_customers(args.database)
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    print("SIMULATION only. Demo customers registered to the mock seller (synthetic ids; no orders created):")
    for customer in roster:
        print(f"  {customer['customer_id']} @{customer['username']}")


def _two_merchants(args):
    from .merchants import onboarding_payload, wallet_short
    result = add_two_merchants(args.database, key_file=args.key_file)
    merchant = result["merchant"]
    print("SIMULATION only. Synthetic receivers are not Till-owned wallets. Do not send funds.")
    print(f"Merchant {merchant['id']}: {merchant['display_name']} · {wallet_short(merchant['wallet_address'])} · "
          f"{merchant['timezone']} · onboarding {onboarding_payload(merchant['onboarding_slug'])}")
    if result["key_file"]:
        print(f"Merchant key written once to {result['key_file']} (mode 0600). It is not stored by Till.")
    elif result["merchant_key"]:
        print("Merchant key (shown ONCE; Till stores only its hash):", result["merchant_key"])
    else:
        print("Merchant 2 already existed; no key shown. Rotate with: python -m app.cli merchant-key "
              f"--merchant {merchant['id']}")
    for seller, roster in sorted(result["rosters"].items()):
        print(f"  merchant {seller}: " + ", ".join("@" + c["username"] for c in roster))


if __name__ == "__main__":
    main()
