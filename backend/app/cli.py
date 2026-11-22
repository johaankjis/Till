"""Local administration. Run from backend/ or with PYTHONPATH=backend."""
import argparse
import os
from pathlib import Path

from .auth import Auth
from .orders import OrderEngine
from .provision import provision_mock


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=["provision", "pair", "revoke"])
    parser.add_argument("--database", default=os.environ.get("DATABASE_PATH", "./till.db"))
    args = parser.parse_args()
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


if __name__ == "__main__":
    main()
