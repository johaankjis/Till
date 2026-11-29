"""Operator-only, after approval: create private Telegram files without echo/argv secrets."""
import argparse
import getpass
import os
from pathlib import Path
import re
import secrets
import stat
import sys


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--directory", required=True)
    args = parser.parse_args()
    directory = Path(args.directory)
    if os.geteuid() != 0 or not sys.stdin.isatty():
        raise SystemExit("Run interactively in the approved ZimaOS administrator terminal; no pipes.")
    if directory.is_symlink() or not directory.is_dir() or stat.S_IMODE(directory.stat().st_mode) != 0o700:
        raise SystemExit("Use the dedicated mode-700 secret directory.")
    paths = [directory / "telegram.token", directory / "telegram-webhook.secret"]
    if any(os.path.lexists(path) for path in paths):
        raise SystemExit("Refusing to replace existing secret files. Reuse them without displaying them.")
    token = getpass.getpass("TillPaymentsDemoBot token (hidden): ")
    if not re.fullmatch(r"[0-9]{5,20}:[A-Za-z0-9_-]{20,100}", token):
        raise SystemExit("Token format rejected; no files written.")
    for path, value in zip(paths, (token, secrets.token_urlsafe(32))):
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
            os.fchown(handle.fileno(), 10001, 10001)
            handle.write(value + "\n")
            handle.flush()
            os.fsync(handle.fileno())
    print("Private files created for runtime UID 10001. No values printed.")


if __name__ == "__main__":
    main()
