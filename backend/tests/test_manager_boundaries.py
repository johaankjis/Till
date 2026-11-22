from copy import deepcopy
import json
from pathlib import Path

from app import payments
from app.watcher import _lt


def fixture():
    return json.loads((Path(__file__).resolve().parents[2] / "probes/ton/fixtures/synthetic-till-code.json").read_text())


def test_logical_time_is_uint64_independent_of_signed_money():
    value = fixture()
    value["transaction"]["lt"] = str(2**64 - 1)
    normalized = payments.normalize_transaction(value["transaction"], value["account"])
    assert normalized.disposition == "accepted"
    assert normalized.payment.tx_lt == str(2**64 - 1)
    assert _lt(str(2**64 - 1)) == 2**64 - 1


def test_unrepresentable_chain_time_is_unsupported_not_an_exception():
    value = fixture()
    for timestamp in [2**80, -(2**80)]:
        row = deepcopy(value["transaction"])
        row["now"] = timestamp
        assert payments.normalize_transaction(row, value["account"]).disposition == "unsupported"
