"""Durable local MOCK service state. Never used for real Telegram or chain data."""
import json
import os
from pathlib import Path
import tempfile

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
    simulated = True
    history_provider = "till-mock-chain"
    history_endpoint = "mock:till-persistent-mock-chain"

    def __init__(self, path, account):
        self.path = Path(path)
        self.account = account
        self._client = MockChainClient()
        if self.path.exists():
            state = _load(self.path)
            if state.get("account") != account:
                raise ValueError("Mock history belongs to a different receiver")
            self._restore(state.get("rows"))

    def _restore(self, rows):
        if not isinstance(rows, list) or len(rows) > 10000:
            raise ValueError("Invalid or excessive mock history")
        self._client = MockChainClient()
        for row in rows:
            if not isinstance(row, dict) or row.get("mock") is not True or row.get("account") != self.account:
                raise ValueError("Invalid mock transaction provenance")
            reproduced = self._client.append_payment(self.account, int(row["in_msg"]["value"]),
                row["in_msg"]["message_content"]["decoded"].get("comment"), chain_time=row["now"])
            if reproduced != row:
                raise ValueError("Mock history identity/contents changed; checkpoint recovery blocked")

    def fetch_page(self, account, limit=20, end_lt=None):
        return self._client.fetch_page(account, limit, end_lt)

    def fetch_page_ascending(self, account, start_lt, end_lt, limit=20):
        return self._client.fetch_page_ascending(account, start_lt, end_lt, limit)

    def fetch_account_state(self, account):
        return self._client.fetch_account_state(account)

    def history(self, account):
        return self._client.history(account)

    def append_payment(self, account, amount_nano, comment, chain_time=None):
        if account != self.account:
            raise ValueError("Wrong synthetic receiver")
        previous = self.history(account)
        if len(previous) >= 10000:
            raise ValueError("Mock demo history bound reached")
        row = self._client.append_payment(account, amount_nano, comment, chain_time)
        try:
            # Persist raw history BEFORE the watcher can commit its SQLite checkpoint.
            _save(self.path, {"account": account, "rows": self.history(account)})
        except Exception:
            self._restore(previous)
            raise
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
