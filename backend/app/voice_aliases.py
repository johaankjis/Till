"""M8C merchant-defined customer aliases (docs/67 §4, docs/68 §5).

A seller says "Lexi" for ``alex``: an alias is a pronunciation the seller adds for one of their own
customers. Aliases live in ONE file, ``aliases.json`` (mode 0600, the kit state folder
``~/.till/`` by default), keyed by seller id then customer id. They are outside the ledger database:
no schema change, and nothing here can create, change or pay an order.

File shape (version 1)::

    {"version": 1, "sellers": {"1": {"1001": ["lexi", "big al"]}}}

Rules (:func:`validate_alias`): ASCII letters and single spaces, 1-32 characters, stored lowercase;
unique within the seller; never another customer's username or first name; and no word of it may
be a navigation-table word, an action word or a number word (so an alias can neither steer
navigation nor smuggle an amount or command into a charge).

Used in resolution (:mod:`app.assistant`), in STT keyterms (when on) and in the model's roster data.

CLI (mock databases only, like the kit)::

    python -m app.voice_aliases list   --database <mock.db> [--customer <username>]
    python -m app.voice_aliases add    --database <mock.db> --customer <username> --alias "<text>"
    python -m app.voice_aliases remove --database <mock.db> --customer <username> --alias "<text>"

``--aliases-file`` overrides the default path. The database is opened read-only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import sqlite3
import stat
import sys
import tempfile
from pathlib import Path

DEFAULT_ALIASES_PATH = Path.home() / ".till" / "aliases.json"
MAX_ALIAS_CHARS = 32
MAX_ALIASES_PER_CUSTOMER = 5
MAX_FILE_BYTES = 262_144
ALIAS_RE = re.compile(r"[a-z]+(?: [a-z]+)*")


class AliasError(ValueError):
    """A fixed, operator-safe alias refusal."""


def _reserved_words() -> frozenset[str]:
    from .voice_intent import ACTION_WORDS, NUMBER_WORDS, _nav_words
    return frozenset(ACTION_WORDS | NUMBER_WORDS | _nav_words() | {"gram", "grams"})


def normalize_alias(text) -> str:
    if type(text) is not str:
        raise AliasError("Alias must be text")
    return " ".join(text.strip().lower().split())


def first_name(username: str) -> str:
    return username.split("_")[0]


def validate_alias(text, customer_id: int, roster: list[dict], existing: dict[int, list[str]]) -> str:
    """Return the normalized alias or raise :class:`AliasError` (docs/67 §4 rules)."""
    alias = normalize_alias(text)
    if not 0 < len(alias) <= MAX_ALIAS_CHARS or not ALIAS_RE.fullmatch(alias):
        raise AliasError("Alias must be 1-32 ASCII letters and spaces")
    if not any(c["customer_id"] == customer_id for c in roster):
        raise AliasError("Customer is not one of this seller's customers")
    reserved = _reserved_words()
    if any(word in reserved for word in alias.split()):
        raise AliasError("Alias must not contain a navigation, action or number word")
    for c in roster:
        if c["customer_id"] == customer_id:
            continue
        spoken = c["username"].replace("_", " ")
        if alias in (c["username"], spoken, first_name(c["username"])):
            raise AliasError("Alias is another customer's username or first name")
    for cid, names in existing.items():
        if alias in names and cid != customer_id:
            raise AliasError("Alias is already used for another customer")
    if alias in existing.get(customer_id, []):
        raise AliasError("Alias already exists for this customer")
    if len(existing.get(customer_id, [])) >= MAX_ALIASES_PER_CUSTOMER:
        raise AliasError("At most 5 aliases per customer")
    return alias


class AliasStore:
    """Reads and writes ``aliases.json``. Reads are cheap (re-read when the file changes)."""

    def __init__(self, path=None):
        self.path = Path(path) if path is not None else DEFAULT_ALIASES_PATH
        self._cache: tuple | None = None

    def __repr__(self) -> str:
        return "AliasStore()"

    def _load(self) -> dict:
        try:
            info = os.lstat(self.path)
        except FileNotFoundError:
            return {"version": 1, "sellers": {}}
        if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode) or info.st_size > MAX_FILE_BYTES:
            raise AliasError("Alias file refused: it must be a regular file")
        key = (info.st_mtime_ns, info.st_size, info.st_ino)
        if self._cache is not None and self._cache[0] == key:
            return self._cache[1]
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise AliasError("Alias file is unreadable") from None
        if type(data) is not dict or data.get("version") != 1 or type(data.get("sellers")) is not dict:
            raise AliasError("Alias file has an unknown format")
        self._cache = (key, data)
        return data

    def for_seller(self, seller_id: int, roster: list[dict] | None = None) -> dict[int, list[str]]:
        """``{customer_id: [alias, ...]}``. With ``roster``, entries for customers no longer on it, and
        aliases that no longer pass the rules (e.g. a new customer took that first name), are dropped."""
        try:
            raw = self._load()["sellers"].get(str(seller_id), {})
        except AliasError:
            return {}
        out: dict[int, list[str]] = {}
        if type(raw) is not dict:
            return out
        for key, names in raw.items():
            if not str(key).isdigit() or type(names) is not list:
                continue
            cid = int(key)
            kept = [n for n in names if type(n) is str and ALIAS_RE.fullmatch(n) and len(n) <= MAX_ALIAS_CHARS]
            if kept:
                out[cid] = kept[:MAX_ALIASES_PER_CUSTOMER]
        if roster is not None:
            ids = {c["customer_id"] for c in roster}
            checked: dict[int, list[str]] = {}
            for cid, names in out.items():
                if cid not in ids:
                    continue
                for name in names:
                    try:
                        checked.setdefault(cid, []).append(validate_alias(name, cid, roster, checked))
                    except AliasError:
                        continue
            out = checked
        return out

    def _write(self, data: dict) -> None:
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix=".aliases-", dir=self.path.parent)
        try:
            os.fchmod(fd, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                json.dump(data, handle, indent=1, sort_keys=True)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp, self.path)
        except BaseException:
            try:
                os.unlink(tmp)
            except OSError:
                pass
            raise
        self._cache = None

    def add(self, seller_id: int, customer_id: int, alias, roster: list[dict]) -> str:
        data = self._load()
        existing = self.for_seller(seller_id, roster)
        value = validate_alias(alias, customer_id, roster, existing)
        sellers = data.setdefault("sellers", {})
        seller = sellers.setdefault(str(seller_id), {})
        seller.setdefault(str(customer_id), []).append(value)
        self._write(data)
        return value

    def remove(self, seller_id: int, customer_id: int, alias) -> bool:
        data = self._load()
        value = normalize_alias(alias)
        seller = data.get("sellers", {}).get(str(seller_id), {})
        names = seller.get(str(customer_id), [])
        if value not in names:
            return False
        names.remove(value)
        if not names:
            del seller[str(customer_id)]
        self._write(data)
        return True


def alias_pseudo_usernames(aliases: dict[int, list[str]]) -> list[str]:
    """Aliases as underscore-joined pseudo usernames, for the navigation guard and keyterms."""
    return sorted({a.replace(" ", "_") for names in aliases.values() for a in names})


# --------------------------------------------------------------------------- CLI

def _roster(database: str, seller_id: int) -> list[dict]:
    """Read-only roster (``mode=ro``): the CLI never writes the ledger database."""
    from .provision import _readonly_mock_precheck
    _readonly_mock_precheck(database)
    uri = "file:" + Path(database).resolve().as_posix() + "?mode=ro"
    conn = sqlite3.connect(uri, uri=True)
    try:
        conn.execute("PRAGMA query_only = ON")
        rows = conn.execute(
            "SELECT c.telegram_id, c.username FROM seller_customers sc JOIN customers c ON c.telegram_id = "
            "sc.customer_id WHERE sc.seller_id = ? AND c.username IS NOT NULL ORDER BY c.username", (seller_id,))
        return [{"customer_id": r[0], "username": r[1]} for r in rows]
    finally:
        conn.close()


def main(argv=None, *, out=None) -> int:
    out = out or sys.stdout
    parser = argparse.ArgumentParser(prog="python -m app.voice_aliases", description=__doc__.splitlines()[0])
    parser.add_argument("command", choices=("list", "add", "remove"))
    parser.add_argument("--database", required=True, help="Existing provisioned MOCK database (read-only)")
    parser.add_argument("--customer", help="Customer username")
    parser.add_argument("--alias", help="Alias text (ASCII letters and spaces)")
    parser.add_argument("--aliases-file", help=f"Default {DEFAULT_ALIASES_PATH}")
    parser.add_argument("--seller", type=int, default=1)
    args = parser.parse_args(argv)
    try:
        if os.environ.get("TILL_MODE") not in (None, "", "mock"):
            raise AliasError("Aliases are managed for mock databases only; unset TILL_MODE")
        try:
            roster = _roster(args.database, args.seller)
        except (RuntimeError, sqlite3.Error):
            raise AliasError("Database refused: it must be an existing provisioned mock database") from None
        store = AliasStore(args.aliases_file)
        by_name = {c["username"]: c for c in roster}
        if args.command == "list":
            aliases = store.for_seller(args.seller, roster)
            for c in roster:
                if args.customer and c["username"] != args.customer:
                    continue
                names = aliases.get(c["customer_id"], [])
                print(f"{c['username']}: {', '.join(names) if names else '-'}", file=out)
            return 0
        if not args.customer or args.alias is None:
            raise AliasError("add and remove need --customer and --alias")
        customer = by_name.get(args.customer)
        if customer is None:
            raise AliasError("Customer is not one of this seller's customers")
        if args.command == "add":
            value = store.add(args.seller, customer["customer_id"], args.alias, roster)
            print(f"Added alias '{value}' for {customer['username']}", file=out)
        else:
            if not store.remove(args.seller, customer["customer_id"], args.alias):
                raise AliasError("No such alias for this customer")
            print(f"Removed alias for {customer['username']}", file=out)
        return 0
    except AliasError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
