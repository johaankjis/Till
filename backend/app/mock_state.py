"""Durable local MOCK service state. Never used for real Telegram or chain data."""
import json
import os
from pathlib import Path
import tempfile
import threading

from .telegram import MockTelegramTransport
from .watcher import MockChainClient


def _load(path):
    if path.stat().st_size > 32_000_000:
        raise ValueError("Mock state exceeds the demo bound; preserve it for inspection")
    value = json.loads(path.read_text())
    if not isinstance(value, dict) or value.get("simulation") is not True or value.get("version") != 1:
        raise ValueError("Invalid mock state; do not reset the receiving database/checkpoint")
    return value


def _save(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", prefix=".till-mock-", suffix=".tmp", dir=path.parent, delete=False) as stream:
            temporary = Path(stream.name)
            json.dump({"simulation": True, "version": 1, **value}, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class PersistentMockChain:
    """Multi-account persisted mock chain (M9, docs/72 §7): one fabricated history per receiving account.

    File format (version 1, backward compatible both ways): ``account``/``rows`` keep the PRIMARY
    account's history exactly as the single-account format always did (so an existing file loads as
    that account's history, and an older binary still reads its own receiver); ``accounts`` maps every
    OTHER receiving account to its rows. Only explicitly registered accounts (``add_account``) accept
    payments.

    M12 (docs/88 §3.B): several merchants' watchers may now poll concurrently, each on its own thread, while
    ``/demo/transactions`` enqueues payments from the event loop. One re-entrant lock guards every read,
    every write and the sidecar persistence, so a reader never sees a half-appended or half-restored
    history and two appends never interleave their logical times or file writes.
    """

    simulated = True
    history_provider = "till-mock-chain"
    history_endpoint = "mock:till-persistent-mock-chain"

    def __init__(self, path, account, accounts=()):
        self._lock = threading.RLock()
        self.path = Path(path)
        self.account = account
        self.accounts = [account]
        self._client = MockChainClient()
        state = _load(self.path) if self.path.exists() else None
        if state is not None and state.get("account") != account:
            raise ValueError("Mock history belongs to a different receiver")
        others = {} if state is None else state.get("accounts", {})
        if not isinstance(others, dict) or len(others) > 1000 or account in others:
            raise ValueError("Invalid mock account histories")
        self._stored = {account: [] if state is None else state.get("rows")}
        self._stored.update(others)
        for extra in accounts:
            self.add_account(extra)
        self._restore_all()

    def add_account(self, account):
        """Watch another receiving account (a merchant registered in simulation)."""
        with self._lock:
            if account not in self.accounts:
                self.accounts.append(account)
                self._stored.setdefault(account, [])
                self._restore_one(account, self._stored[account])

    def _restore_all(self):
        self._client = MockChainClient()
        for account in self.accounts:
            self._restore_one(account, self._stored.get(account, []))

    def _restore_one(self, account, rows):
        if not isinstance(rows, list) or len(rows) > 10000:
            raise ValueError("Invalid or excessive mock history")
        if self._client.history(account):
            raise ValueError("Mock history restored twice")
        for row in rows:
            if not isinstance(row, dict) or row.get("mock") is not True or row.get("account") != account:
                raise ValueError("Invalid mock transaction provenance")
            reproduced = self._client.append_payment(account, int(row["in_msg"]["value"]),
                row["in_msg"]["message_content"]["decoded"].get("comment"), chain_time=row["now"])
            if reproduced != row:
                raise ValueError("Mock history identity/contents changed; checkpoint recovery blocked")

    def _restore(self, rows):
        """Single-account compatibility: restore the primary account's history."""
        with self._lock:
            self._stored[self.account] = rows
            self._restore_all()

    def fetch_page(self, account, limit=20, end_lt=None):
        with self._lock:
            return self._client.fetch_page(account, limit, end_lt)

    def fetch_page_ascending(self, account, start_lt, end_lt, limit=20):
        with self._lock:
            return self._client.fetch_page_ascending(account, start_lt, end_lt, limit)

    def fetch_account_state(self, account):
        with self._lock:
            return self._client.fetch_account_state(account)

    def history(self, account):
        with self._lock:
            return self._client.history(account)

    def _state(self):
        state = {"account": self.account, "rows": self.history(self.account)}
        # Histories of accounts not watched in this process (e.g. a suspended merchant) are kept as loaded.
        others = {a: (self.history(a) if a in self.accounts else rows)
                  for a, rows in sorted(self._stored.items()) if a != self.account}
        others.update({a: self.history(a) for a in self.accounts if a != self.account})
        if others:
            state["accounts"] = others
        return state

    def append_payment(self, account, amount_nano, comment, chain_time=None):
        with self._lock:
            if account not in self.accounts:
                raise ValueError("Wrong synthetic receiver")
            previous = {a: self.history(a) for a in self.accounts}
            if len(previous[account]) >= 10000:
                raise ValueError("Mock demo history bound reached")
            row = self._client.append_payment(account, amount_nano, comment, chain_time)
            try:
                # Persist raw history BEFORE the watcher can commit its SQLite checkpoint.
                _save(self.path, self._state())
            except Exception:
                self._stored.update(previous)
                self._restore_all()
                raise
            self._stored[account] = self.history(account)
            return row


class PersistentMockTelegram(MockTelegramTransport):
    def __init__(self, path):
        super().__init__()
        self.path = Path(path)
        if self.path.exists():
            state = _load(self.path)
            rows = state.get("messages")
            events = state.get("events")
            if not isinstance(rows, dict) or not isinstance(events, list):
                raise ValueError("Invalid mock Telegram state")
            for key, row in rows.items():
                if not key.isdigit() or not isinstance(row, dict) or row.get("mock") is not True or row.get("message_id") != int(key):
                    raise ValueError("Invalid mock message identity")
            self.messages = {int(key): value for key, value in rows.items()}
            self.events = events
            self._next_id = max(self.messages, default=999) + 1

    async def send_message(self, chat_id, text, reply_markup=None):
        try:
            return await super().send_message(chat_id, text, reply_markup)
        finally:
            _save(self.path, {"messages": self.messages, "events": self.events})

    async def edit_message(self, chat_id, message_id, text, reply_markup=None):
        try:
            return await super().edit_message(chat_id, message_id, text, reply_markup)
        finally:
            _save(self.path, {"messages": self.messages, "events": self.events})
