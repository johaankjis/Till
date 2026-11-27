"""M8B spend: the existing ledger format loads unchanged and the US$5.00 cap holds across runs. No network."""
import json
import os

import pytest

from app import voice_bench as vb
from app.voice_contracts import VoiceError
from app.voice_spend import MSG_SPEND_REACHED, MSG_SPEND_UNAVAILABLE, SpendGuard

#: Verbatim M8 shape (docs/57 §5): version 1, Claude entries with token usage.
OLD_LEDGER = {"version": 1, "cap_nano_usd": 5_000_000_000, "spent_nano_usd": 4_901_000_000, "requests": [
    {"model": "claude-opus-5-5", "reserved_nano_usd": 4_900_000_000, "status": "settled",
     "at": "2026-11-26T10:00:00Z", "cost_nano_usd": 4_900_000_000, "usage": {"input_tokens": 1, "output_tokens": 2}},
    {"model": "claude-haiku-5-5", "reserved_nano_usd": 1_000_000, "status": "charged_worst_case",
     "at": "2026-11-26T10:01:00Z"}]}


def write_old(tmp_path, data=OLD_LEDGER):
    path = tmp_path / "ledger.json"
    path.write_text(json.dumps(data, indent=1))
    os.chmod(path, 0o600)
    return path


def test_old_ledger_loads_unchanged_and_new_entries_are_additive(tmp_path):
    path = write_old(tmp_path)
    before = path.read_text()
    ledger = vb.SpendLedger(path)
    assert ledger.data == OLD_LEDGER and ledger.remaining == 99_000_000
    ledger.close()
    assert path.read_text() == before  # loading never rewrites
    guard = SpendGuard(path)
    token = guard.reserve("deepgram/nova-3", 71_667, provider="openrouter", kind="stt", audio_ms=1000)
    assert guard.settle(token, 50_000, {"seconds": 1.0}, cost_source="usage.cost") == 50_000
    data = json.loads(path.read_text())
    assert data["version"] == 1 and data["requests"][:2] == OLD_LEDGER["requests"]
    assert data["spent_nano_usd"] == OLD_LEDGER["spent_nano_usd"] + 50_000
    new = data["requests"][2]
    assert new["provider"] == "openrouter" and new["kind"] == "stt" and new["audio_ms"] == 1000
    assert new["status"] == "settled" and new["cost_nano_usd"] == 50_000 and new["cost_source"] == "usage.cost"
    # M8 code still reads an M8B ledger.
    again = vb.SpendLedger(path)
    assert again.spent == data["spent_nano_usd"]
    again.close()


def test_cap_holds_across_runs_and_guards(tmp_path):
    path = write_old(tmp_path)
    for _ in range(3):  # separate "runs": new guards over the same file
        guard = SpendGuard(path)
        token = guard.reserve("anthropic/claude-haiku-5.5", 30_000_000)
        guard.settle(token, None)  # no usage.cost: stays at the worst case
    assert json.loads(path.read_text())["spent_nano_usd"] == 4_991_000_000
    with pytest.raises(VoiceError) as caught:
        SpendGuard(path).reserve("anthropic/claude-haiku-5.5", 30_000_000)
    assert str(caught.value) == MSG_SPEND_REACHED
    assert json.loads(path.read_text())["spent_nano_usd"] == 4_991_000_000  # nothing reserved when refused
    with pytest.raises(ValueError):
        SpendGuard(path, cap_usd=5.01)  # the cumulative cap can never be raised


def test_run_budget_is_enforced_with_the_ledger(tmp_path):
    guard = SpendGuard(tmp_path / "ledger.json", run_budget_nano=100_000)
    token = guard.reserve("m", 60_000)
    assert guard.settle(token, 10_000) == 10_000 and guard.run_charged_nano == 10_000
    guard.reserve("m", 90_000)
    with pytest.raises(VoiceError):
        guard.reserve("m", 1)
    assert guard.remaining_nano() == 0


@pytest.mark.parametrize("problem", ["corrupt", "wrong_version", "locked", "unwritable_dir"])
def test_ledger_io_errors_refuse(tmp_path, problem):
    path = tmp_path / "ledger.json"
    holder = None
    if problem == "corrupt":
        path.write_text("{")
    elif problem == "wrong_version":
        path.write_text(json.dumps({**OLD_LEDGER, "version": 2}))
    elif problem == "locked":
        holder = vb.SpendLedger(path)
    else:
        path = tmp_path / "ro" / "ledger.json"
        path.parent.mkdir()
        os.chmod(path.parent, 0o500)
    try:
        with pytest.raises(VoiceError) as caught:
            SpendGuard(path).reserve("m", 1000)
        assert str(caught.value) == MSG_SPEND_UNAVAILABLE
    finally:
        if holder is not None:
            holder.close()
        if problem == "unwritable_dir":
            os.chmod(path.parent, 0o700)


def test_settle_failure_keeps_the_persisted_worst_case(tmp_path):
    path = tmp_path / "ledger.json"
    guard = SpendGuard(path)
    token = guard.reserve("m", 5000)
    holder = vb.SpendLedger(path)  # settle cannot take the lock
    try:
        assert guard.settle(token, 10) == 5000
    finally:
        holder.close()
    entry = json.loads(path.read_text())["requests"][0]
    assert entry["status"] == "reserved" and json.loads(path.read_text())["spent_nano_usd"] == 5000
