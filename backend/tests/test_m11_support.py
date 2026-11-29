"""M11 test support (no tests): several SYNTHETIC testnet receivers served offline (no network, no keys).

Merchant A (seller 1) uses the four GENUINE 2026-11-25 fixture rows (``boundary_support``). Every other
account is a SYNTHETIC chain that starts at the zero predecessor; nothing here is chain evidence.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from app import boundary, history, payments, provision
from app.watcher import ToncenterClient, WatcherNetworkError
from boundary_support import RECEIVER, genuine_rows, live_config_for, synthetic_payment_after

START = datetime(2026, 11, 27, 21, 0, tzinfo=timezone.utc)  # 01:00 Dubai 28 Nov, 21:00 London 27 Nov
CHAIN_NOW = int(START.timestamp())
WALLET_A = RECEIVER
WALLET_B = "0:" + "b" * 64
WALLET_C = "0:" + "c" * 64
ZERO_B64 = base64.b64encode(bytes(32)).decode("ascii")
WEBHOOK_SECRET = "fixture-webhook-secret-not-a-live-value-1234"


def clock():
    return START


class MultiChain:
    """Offline stand-in for the fixed testnet endpoint over one oldest-first chain per account."""

    history_provider = ToncenterClient.history_provider
    history_endpoint = ToncenterClient.history_endpoint

    def __init__(self) -> None:
        self.chains: dict[str, list[dict]] = {WALLET_A: genuine_rows()}
        self.calls: list[tuple[str, str]] = []
        self.failing: set[str] = set()  # accounts whose reads raise a transient provider error

    def chain(self, account: str) -> list[dict]:
        return self.chains.setdefault(payments.canonical_address(account), [])

    def _read(self, account: str, kind: str) -> list[dict]:
        account = payments.canonical_address(account)
        self.calls.append((account, kind))
        if account in self.failing:
            raise WatcherNetworkError("synthetic provider outage", category="unavailable", status=503)
        return list(self.chains.get(account, []))

    def fetch_page(self, account, limit=20, end_lt=None):
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit must be 1..20")
        rows = self._read(account, "page")
        if end_lt is not None:
            rows = [r for r in rows if int(r["lt"]) <= int(end_lt)]
        rows.sort(key=lambda r: int(r["lt"]), reverse=True)
        return copy.deepcopy(rows[:limit])

    def fetch_page_ascending(self, account, start_lt, end_lt, limit=20):
        rows = [r for r in self._read(account, "asc") if int(start_lt) <= int(r["lt"]) <= int(end_lt)]
        rows.sort(key=lambda r: int(r["lt"]))
        return copy.deepcopy(rows[:limit])

    def fetch_account_state(self, account):
        rows = self._read(account, "state")
        if not rows:
            return None
        return history.row_identity(max(rows, key=lambda r: int(r["lt"])))

    def pay(self, account: str, amount_nano: int, comment: str | None, *, seconds: int = 5) -> dict:
        """Append a SYNTHETIC incoming transfer to ``account``."""
        chain = self.chain(account)
        previous = chain[-1] if chain else {"account": account, "hash": ZERO_B64, "lt": "0"}
        lt = int(previous["lt"]) + 1000 if chain else 113_000_000_000_001
        row = synthetic_payment_after(previous, lt=lt, amount_nano=amount_nano, comment=comment,
                                      now=CHAIN_NOW + seconds)
        chain.append(row)
        return row

    def accounts_read(self) -> set[str]:
        return {account for account, _ in self.calls}


def bootstrap(tmp_path, chain: MultiChain):
    """The existing M6D bootstrap: merchant A on a NEW database (genuine boundary)."""
    config = live_config_for(tmp_path)
    confirm = boundary.capture_boundary(chain, WALLET_A, clock=clock).confirmation
    provision.provision_testnet_database(config, chain, confirm, clock=clock)
    return config


def add_merchant(config, chain, name, wallet, zone, *, key_file=None, **kwargs):
    plan = provision.plan_merchant(config, chain, name, wallet, zone, clock=clock)
    return plan, provision.provision_merchant(config, chain, name, wallet, zone, plan["confirmation"], clock=clock,
                                              key_file=key_file, **kwargs)


def dump(path) -> dict:
    """Every row of every table plus the schema objects (read-only)."""
    conn = sqlite3.connect(f"{Path(path).resolve().as_uri()}?mode=ro", uri=True)
    try:
        tables = [r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table' "
                                             "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        result = {t: conn.execute(f"SELECT * FROM {t} ORDER BY rowid").fetchall() for t in tables}
        result["__schema__"] = conn.execute("SELECT type, name, sql FROM sqlite_master ORDER BY type, name").fetchall()
        return result
    finally:
        conn.close()


def sha(path) -> str:
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def raw(path, sql, params=()):
    conn = sqlite3.connect(path)
    try:
        return [tuple(r) for r in conn.execute(sql, params).fetchall()]
    finally:
        conn.close()


import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    """Every M11 test is offline: any non-loopback socket connection fails the test."""
    import socket
    real_connect = socket.socket.connect

    def guarded(self, address):
        host = address[0] if isinstance(address, tuple) else None
        if host is not None and host not in ("127.0.0.1", "::1", "localhost"):
            raise AssertionError(f"M11 tests must not reach the network ({host})")
        return real_connect(self, address)
    monkeypatch.setattr(socket.socket, "connect", guarded)
    monkeypatch.setattr(socket, "create_connection",
                        lambda *a, **k: (_ for _ in ()).throw(AssertionError("M11 tests must not reach the network")))
