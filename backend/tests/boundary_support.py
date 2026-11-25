"""M6D test support: the four GENUINE testnet fixtures served through a fake client (no network).

The fixtures under docs/references/f1-testnet-records-2026-11-25/ are genuine
read-only provider rows encoded as ``till-cjson.v1`` plus a final newline
(docs/38). :class:`FixtureClient` serves them exactly like the fixed Toncenter
v3 endpoint (descending, ``end_lt`` inclusive, bounded ``limit``) with no I/O.
Rows appended after the head by tests are SYNTHETIC and marked as such.
"""
from __future__ import annotations

import base64
import copy
import hashlib
import json
from pathlib import Path

from app import history, payments
from app.config import AppConfig
from app.payments import _encode_test_only
from app.watcher import ToncenterClient

REPO = Path(__file__).resolve().parents[2]
FIXTURE_DIR = REPO / "docs" / "references" / "f1-testnet-records-2026-11-25"
MANIFEST = json.loads((FIXTURE_DIR / "manifest.json").read_text(encoding="utf-8"))
RECEIVER = MANIFEST["capture"]["receiver"]
FIXTURE_FILES = sorted((f["file"] for f in MANIFEST["fixtures"]), key=lambda n: int(n[3:-5]))  # oldest first
HEAD_LT = "112006266000003"
HEAD_HASH = base64.b64decode("iyiJDd+Pk7BXuk6yom8hnaiJgi4rwxCXBjcOXNSJ7qY=").hex()
POSITIVE_ROWS = 3
POSITIVE_NANO = "2101000000"
ACTIVATION_LT = "112003666000001"


def fixture_bytes(name: str) -> bytes:
    return (FIXTURE_DIR / name).read_bytes()


def genuine_rows() -> list[dict]:
    """The four genuine rows, oldest first, parsed strictly (exact numbers, no floats)."""
    return [history.strict_json_loads(fixture_bytes(name)) for name in FIXTURE_FILES]


def b64(label: str) -> str:
    return base64.b64encode(hashlib.sha256(label.encode()).digest()).decode("ascii")


def synthetic_payment_after(previous: dict, *, lt: int, amount_nano: int, comment: str | None, now: int,
                            mutate=None) -> dict:
    """A SYNTHETIC post-boundary receiving record chained to ``previous`` (not chain evidence)."""
    account = payments.canonical_address(previous["account"])
    row = {
        "synthetic": True,
        "provenance": "SYNTHETIC post-boundary test row (tests/boundary_support.py); not chain evidence",
        "account": account,
        "hash": b64(f"m6d-synthetic:{account}:{lt}"),
        "lt": str(lt),
        "now": now,
        "prev_trans_hash": previous["hash"],
        "prev_trans_lt": previous["lt"],
        "description": {
            "type": "ord", "aborted": False, "destroyed": False, "credit_first": False,
            "credit_ph": {"credit": str(amount_nano)},
            "compute_ph": {"skipped": False, "success": True},
            "action": {"success": True, "valid": True, "no_funds": False},
        },
        "in_msg": {
            "hash": b64(f"m6d-synthetic-msg:{account}:{lt}"),
            "source": "0:" + hashlib.sha256(b"m6d-synthetic-customer").hexdigest(),
            "destination": account, "value": str(amount_nano), "value_extra_currencies": {},
            "fwd_fee": "44446", "ihr_fee": "0", "created_lt": str(lt - 1), "created_at": now,
            "opcode": "0x00000000" if comment is not None else None,
            "decoded_opcode": "text_comment" if comment is not None else None,
            "bounce": True, "bounced": False, "import_fee": None,
            "message_content": {"hash": b64(f"m6d-synthetic-body:{lt}"),
                                "decoded": ({"@type": "text_comment", "comment": comment, "type": "text_comment"}
                                            if comment is not None else {"@type": "empty_cell"})},
            "init_state": None,
        },
        "out_msgs": [],
        "finality": "finalized",
        "emulated": False,
    }
    if mutate is not None:
        mutate(row)
    return row


class FixtureClient:
    """Offline stand-in for the fixed testnet endpoint over a fixed oldest-first chain."""

    history_provider = ToncenterClient.history_provider
    history_endpoint = ToncenterClient.history_endpoint

    def __init__(self, rows: list[dict] | None = None) -> None:
        self.rows = copy.deepcopy(genuine_rows() if rows is None else rows)  # oldest first
        self.calls: list[tuple[int, str | None]] = []
        self.on_fetch = None  # optional hook(client, call_index) run before answering

    def append(self, row: dict) -> None:
        self.rows.append(copy.deepcopy(row))

    def fetch_page(self, account: str, limit: int = 20, end_lt=None) -> list[dict]:
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit must be 1..20")
        if self.on_fetch is not None:
            self.on_fetch(self, len(self.calls))
        self.calls.append((limit, None if end_lt is None else str(end_lt)))
        payments.canonical_address(account)
        rows = list(self.rows)  # served as stored: a wrong-account row must reach the verifier
        if end_lt is not None:
            rows = [r for r in rows if int(r["lt"]) <= int(end_lt)]
        rows.sort(key=lambda r: int(r["lt"]), reverse=True)
        return copy.deepcopy(rows[:limit])

    def fetch_page_ascending(self, account: str, start_lt, end_lt, limit: int = 20) -> list[dict]:
        """M6D-R2: oldest-first page with inclusive bounds (offline, like the fixed endpoint)."""
        if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 20:
            raise ValueError("limit must be 1..20")
        self.calls.append((limit, f"asc:{start_lt}:{end_lt}"))
        payments.canonical_address(account)
        rows = [r for r in self.rows if int(start_lt) <= int(r["lt"]) <= int(end_lt)]
        rows.sort(key=lambda r: int(r["lt"]))
        return copy.deepcopy(rows[:limit])

    def fetch_account_state(self, account: str):
        """M6D-R2: the account head of the served chain, ``(hash_hex, lt)`` or None."""
        payments.canonical_address(account)
        if not self.rows:
            return None
        newest = max(self.rows, key=lambda r: int(r["lt"]))
        return history.row_identity(newest)


def live_config_for(tmp_path, name: str = "live.db", receiver: str = RECEIVER) -> AppConfig:
    return AppConfig(mode="testnet-demo", database_path=str(Path(tmp_path) / name),
                     public_base_url="https://checkout.example.org", allowed_origins=("https://app.example.org",),
                     receiver_address=_encode_test_only(receiver), receiver_owned=True, poll_interval=3600)
